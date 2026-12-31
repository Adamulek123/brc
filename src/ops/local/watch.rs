use super::*;
use crate::{hash, ops, scene};
use std::time::{Duration, Instant, SystemTime};

mod history;
mod review;
use history::{History, history};

pub(crate) const RECONCILE_SECONDS: u64 = 3;

#[derive(clap::Args, Serialize)]
pub(crate) struct Watch {
    /// Static GLB input directory.
    #[arg(default_value = "Props")]
    input: PathBuf,
    /// Dedicated local history directory, outside the input tree.
    #[arg(long, default_value = "Revisions")]
    out: PathBuf,
    /// Reuse scored fits and verify their evidence before delivery.
    #[arg(long, value_name = "DIR")]
    cache_dir: Option<PathBuf>,
    /// Compare changed static GLBs to their sources in five views.
    #[arg(long)]
    compare: bool,
    /// Map affected placements from a Studio audit handoff. Implies --compare.
    #[arg(long, value_name = "REPORT.json")]
    audit: Option<PathBuf>,
    /// Check once without writing.
    #[arg(long, alias = "dry-run")]
    plan: bool,
    /// Check for changes once, then exit.
    #[arg(long)]
    once: bool,
    /// Quiet time before a rebuild.
    #[arg(long, default_value_t=500, value_parser=clap::value_parser!(u64).range(50..=60000))]
    debounce_ms: u64,
    #[arg(long)]
    profile: Option<String>,
    #[arg(long, conflicts_with="profile", value_parser=ops::TARGETS)]
    target: Option<String>,
    #[arg(long)]
    combined: Option<PathBuf>,
    /// Apply independent brc.json limits for each child directory.
    #[arg(long, conflicts_with = "combined")]
    groups: bool,
    #[arg(long)]
    multi_angle: bool,
    /// Require one format for the entire folder (default auto).
    #[arg(long)]
    format: Option<crate::fit::Format>,
    #[arg(long, default_value_t = 1.0)]
    studs_per_meter: f64,
}

type Digests = BTreeMap<PathBuf, String>;

fn signature(path: &Path, limit: u64) -> Result<String> {
    project::check_path(path)?;
    if project::regular(path)?.len() > limit {
        return Ok("oversized".into());
    }
    scene::digest_file(path)
}

fn changed(files: &Digests) -> Result<bool> {
    for (path, digest) in files {
        if digest != "oversized" && signature(path, 256 << 20)? != *digest {
            return Ok(true);
        }
    }
    Ok(false)
}

type Stamp = BTreeMap<PathBuf, (u64, SystemTime)>;

fn inputs(report: &Value) -> Result<Vec<(&Value, &Value, &Value)>> {
    Ok(report["assets"]
        .as_array()
        .context("missing project assets")?
        .iter()
        .map(|r| (&r["path"], &r["source_sha256"], &r["external_images"]))
        .collect())
}

// Planning, folder identification and the actual decoder read files separately.
// A file restored before the final metadata check can hide a different fit.
fn check_build(plan: &Value, report: &Value) -> Result<()> {
    let rows = report["assets"]
        .as_array()
        .context("missing built assets")?;
    ensure!(
        plan["policy"] == report["policy"] && inputs(plan)? == inputs(report)?,
        "inputs changed between plan and build"
    );
    for row in rows {
        let dir = row["fit"]["selected"]["evidence"]
            .as_str()
            .context("missing fit evidence")?;
        let proof = read_json_mib(&Path::new(dir).join("manifest.json"), 8)?;
        ensure!(
            proof["source_sha256"].is_string() && proof["source_sha256"] == row["source_sha256"],
            "source changed during fit"
        );
        // The decoder only reads images used by the selected scene.
        if let Some(images) = proof.get("external_images") {
            for image in images.as_array().context("invalid image evidence")? {
                let uri = image["uri"].as_str().context("missing image URI")?;
                ensure!(
                    image["sha256"].is_string() && image["sha256"] == row["external_images"][uri],
                    "image changed during fit: {uri}"
                );
            }
        }
    }
    Ok(())
}

#[test]
fn watch_checks_planned_identified_and_decoded_inputs() -> Result<()> {
    let dir = crate::output_dir(None)?;
    let manifest = dir.join("manifest.json");
    let plan = json!({"policy":{"sha256":"policy"},"assets":[{
        "path":"prop.glb","source_sha256":"source","external_images":{"a.png":"a","unused.png":"b"}
    }]});
    let mut report = plan.clone();
    report["assets"][0]["fit"] = json!({"selected":{"evidence":dir}});
    let proof = json!({"source_sha256":"source","external_images":[{"uri":"a.png","sha256":"a"}]});
    write_json(&manifest, &proof)?;
    check_build(&plan, &report)?;
    for field in [
        "/policy/sha256",
        "/assets/0/path",
        "/assets/0/source_sha256",
        "/assets/0/external_images/a.png",
    ] {
        let mut changed = plan.clone();
        *changed.pointer_mut(field).unwrap() = json!("changed");
        assert!(check_build(&changed, &report).is_err());
    }
    for field in ["/source_sha256", "/external_images/0/sha256"] {
        let mut changed = proof.clone();
        *changed.pointer_mut(field).unwrap() = json!("changed");
        fs::write(&manifest, serde_json::to_vec(&changed)?)?;
        assert!(check_build(&plan, &report).is_err());
    }
    fs::remove_file(manifest)?;
    fs::remove_dir(dir)?;
    Ok(())
}

impl Watch {
    // Metadata polling keeps idle ticks independent of image and GLB sizes.
    // The full content check below decides whether an edit actually needs a build.
    fn stamp(&self) -> Result<Stamp> {
        let mut files = Stamp::new();
        let visit = |path: &Path, meta: &fs::Metadata| {
            files.insert(path.to_owned(), (meta.len(), meta.modified()?));
            Ok(())
        };
        let policy = Path::new("brc.json");
        if self.groups {
            let config = ops::Policy::parse(&ops::read_policy(policy)?)?;
            project::scan_groups(&self.input, &config.groups, visit)?;
        } else {
            project::scan(&self.input, visit)?;
        }
        for path in self.settings() {
            if path == policy
                && path
                    .symlink_metadata()
                    .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound)
            {
                continue;
            }
            project::check_path(path)?;
            let meta = project::regular(path)?;
            ensure!(meta.is_file(), "expected regular settings file");
            files.insert(path.to_owned(), (meta.len(), meta.modified()?));
        }
        Ok(files)
    }

    fn request(&self) -> Value {
        let mut job = json!({"op":"optimize","input":self.input,"brief":true,"multi_angle":self.multi_angle,"plan":true});
        if let Some(name) = &self.profile {
            job["profile"] = json!(name);
        }
        if let Some(target) = &self.target {
            job["target"] = json!(target);
        }
        if let Some(path) = &self.combined {
            job["combined"] = json!(path);
        }
        if self.groups {
            job["groups"] = json!(true);
        }
        if let Some(format) = self.format {
            job["format"] = json!(format);
        }
        if let Some(dir) = &self.cache_dir {
            job["cache_dir"] = json!(dir);
        }
        job
    }

    fn update(
        &self,
        before: &Stamp,
        compiler: &str,
        snapshot: &mut Option<Digests>,
    ) -> Result<Value> {
        // A failed read can leave metadata unchanged. Retry on the next idle
        // pass instead of comparing against a partial set of digests.
        *snapshot = None;
        let mut tracked = Digests::new();
        for path in self.settings().filter(|p| before.contains_key(*p)) {
            let limit = if self.audit.as_deref() == Some(path) {
                2 << 20
            } else {
                65536
            };
            tracked.insert(path.to_owned(), signature(path, limit)?);
        }
        let history = history(&self.out)?;
        let mut job = self.request();
        let plan = ops::run(&job)?;
        // Reuse hashes the planner already computed. Keep failed sources in
        // the idle check so a same-size repair can recover without a restart.
        for row in plan["assets"].as_array().context("missing assets")? {
            let model = self
                .input
                .join(row["path"].as_str().context("missing model")?);
            let digest = match row["source_sha256"].as_str() {
                Some(sha) => sha.to_owned(),
                None => signature(&model, 256 << 20)?,
            };
            tracked.insert(model.clone(), digest);
            if let Some(images) = row["external_images"].as_object() {
                for (name, sha) in images {
                    tracked.insert(
                        model.parent().unwrap().join(name),
                        sha.as_str().context("missing image digest")?.to_owned(),
                    );
                }
            } else if row["status"] == "failed" && row["source_sha256"].is_string() {
                // Identification hashed the model but failed before finishing
                // its images. Preserve the blocked plan and retry the scan.
                return Ok(plan);
            }
        }
        let tracked = snapshot.insert(tracked);
        if crate::quality_exit(&plan) != 0 {
            return Ok(plan);
        }
        ensure!(
            plan["policy"]["sha256"] == json!(tracked.get(Path::new("brc.json")))
                && plan["policy"]["combined"]["sha256"]
                    == json!(self.combined.as_ref().and_then(|p| tracked.get(p))),
            "configuration changed during planning"
        );
        let hosts = if let Some(path) = &self.audit {
            audit::placements(path, tracked.get(path).context("missing audit input")?)?
        } else {
            BTreeMap::new()
        };
        let audit_sha = self.audit.as_ref().and_then(|path| tracked.get(path));
        let mut options = job.clone();
        options.as_object_mut().unwrap().remove("cache_dir");
        let semantic = (
            &compiler,
            &options,
            &plan["policy"],
            self.studs_per_meter,
            inputs(&plan)?,
        );
        let key = if self.compare || self.audit.is_some() {
            hash(&serde_json::to_vec(&(semantic, "compare", audit_sha))?)
        } else {
            hash(&serde_json::to_vec(&semantic)?)
        };
        let prior = history.previous(self.studs_per_meter)?;
        let History { next, last, .. } = &history;
        if let Some((receipt, _)) = &prior
            && receipt["fingerprint"] == key
        {
            ensure!(
                receipt["compiler_sha256"] == compiler,
                "previous compiler identity changed"
            );
            self.stable(before, tracked)?;
            // The receipt describes a past build. Return stable references
            // without replaying its changes, visual verdict or Sync proposal.
            let mut result = json!({
                "status":"unchanged", "revision":last, "fingerprint":key,
                "manifest":receipt["sync"]["manifest"], "sync":receipt["sync"],
                "report":receipt["report"]
            });
            result["sync"]["next"] = json!("No changes. No update proposed.");
            if let Some(review) = receipt.get("review") {
                for field in ["html", "report", "html_sha256", "report_sha256"] {
                    result["review"][field] = review[field].clone();
                }
            }
            return Ok(result);
        }
        if self.plan {
            return Ok(
                json!({"status":"planned","revision":next,"previous":last,"fingerprint":key,
               "compare":self.compare || self.audit.is_some(),"audit_sha256":audit_sha,"build":plan}),
            );
        }
        if !self.out.try_exists()? {
            fs::create_dir(&self.out)?;
        }
        job["plan"] = json!(false);
        job["out"] = json!(next);
        job["compact_reply"] = json!(true);
        if self.groups
            && let Some(previous) = last
        {
            job["against"] = json!(previous.join("handoff.json"));
        }
        let build = ops::run(&job)?;
        if crate::quality_exit(&build) != 0 {
            return Ok(build);
        }
        ensure!(
            build["status"] == "ready"
                && build["gate_passed"] == true
                && build["resource_passed"] == true,
            "no verified delivery"
        );
        let path = next.join("report.json");
        let report_sha = history::digest(&path, 8)?;
        let report = read_json_mib(&path, 8)?;
        check_build(&plan, &report)?;
        let manifest = next.join("handoff.json");
        let manifest_sha = history::digest(&manifest, 1)?;
        let proof = history::proof(&report, &manifest)?;
        let changes = last
            .as_ref()
            .map(|p| sync::changes(&p.join("handoff.json"), &manifest))
            .transpose()?;
        if self.groups {
            ensure!(
                report.get("manifest_changes") == changes.as_ref(),
                "grouped delivery delta changed"
            );
        }
        let sync::Index { data, mut summary } = sync::prepare(&manifest, self.studs_per_meter)?;
        let mut review = None;
        if self.compare || self.audit.is_some() {
            let result = review::run(next, &report, prior.as_ref().map(|(_, r)| r), &data, hosts)?;
            if result.exit != 0 {
                return Ok(
                    json!({"status":"blocked","project_exit":result.exit,"revision":next,
                    "previous":last,"changes":changes,"review":result.summary,"report":path}),
                );
            }
            review = Some(result);
        }
        // A fit or comparison can take long enough for the previous evidence
        // to be replaced. Confirm the same verified base before publishing.
        if let Some((receipt, _)) = &prior {
            let (verified, _) = history
                .previous(self.studs_per_meter)?
                .context("missing comparison base")?;
            ensure!(*receipt == verified, "comparison base changed");
        }
        if let Some(result) = &review {
            review::verify_files(next, &result.summary)?;
        }
        // Even without comparisons, checking the base can outlast a change
        // to the new delivery. The manifest alone cannot verify those bytes.
        ensure!(
            data == sync::prepare(&manifest, self.studs_per_meter)?.data
                && proof == history::proof(&report, &manifest)?,
            "delivery changed during verification"
        );
        ensure!(
            report_sha == history::digest(&path, 8)?
                && manifest_sha == history::digest(&manifest, 1)?,
            "delivery changed during verification"
        );
        self.stable(before, tracked)?;
        if summary["glbs"] != 0 {
            let path = next.join("sync.json");
            write_json(&path, &data)?;
            summary["index"] = json!(path);
        } else {
            summary["next"] = json!("Module delivery only. No Sync templates.");
        }
        let mut receipt = json!({"schema":"brc.revision.v1","fingerprint":key,"compiler_sha256":compiler,
            "revision":next,"previous":last,"changes":changes,"manifest_sha256":manifest_sha,
            "scale":self.studs_per_meter.to_string(),"sync":summary,"report":path,
            "report_sha256":report_sha,"proof_sha256":proof});
        if let Some(review) = review {
            if let Some(rows) = review.updates {
                write_json(&next.join("updates.json"), &rows)?;
            }
            receipt["review"] = review.summary;
            receipt["audit_sha256"] = json!(audit_sha);
        }
        write_json(&next.join("revision.json"), &receipt)?;
        let seal = hash(&serde_json::to_vec(&receipt)?);
        fs::File::create_new(next.join("revision.sha256"))?.write_all(seal.as_bytes())?;
        fs::File::create_new(next.join("complete"))?;
        receipt["status"] = json!("ready");
        receipt["build"] = build;
        Ok(receipt)
    }

    fn settings(&self) -> impl Iterator<Item = &Path> {
        self.combined
            .iter()
            .chain(&self.audit)
            .map(PathBuf::as_path)
            .chain([Path::new("brc.json")])
    }

    fn stable(&self, before: &Stamp, tracked: &Digests) -> Result<()> {
        ensure!(
            &self.stamp()? == before && !changed(tracked)?,
            "inputs changed during verification, discard incomplete revision"
        );
        Ok(())
    }

    pub(crate) fn run(self) -> Result<Value> {
        local(&self.input)?;
        if self.groups {
            project::grouped_path(&self.out)?;
        }
        project::check_path(&self.input)?;
        ensure!(self.input.is_dir(), "watch requires a directory");
        let dest = destination(&self.out)?;
        let dest = if dest.try_exists()? {
            project::check_path(&self.out)?;
            dest.canonicalize()?
        } else {
            dest
        };
        let input = self.input.canonicalize()?;
        ensure!(
            !dest.starts_with(&input) && !input.starts_with(&dest),
            "keep revision history separate from inputs"
        );
        ensure!(
            self.studs_per_meter.is_finite() && self.studs_per_meter > 0.,
            "invalid studs per meter"
        );
        let cache = self
            .cache_dir
            .as_ref()
            .map(|dir| project::cache::directory(dir, &self.input, Some(&self.out)))
            .transpose()?;
        for path in self.settings() {
            local(path)?;
            if path.try_exists()? {
                project::check_path(path)?;
                let resolved = path.canonicalize()?;
                ensure!(
                    !resolved.starts_with(&dest)
                        && cache.as_ref().is_none_or(|c| !resolved.starts_with(c)),
                    "keep settings and audit files outside history and cache"
                );
            }
        }
        let mut tracked = None;
        let compiler = scene::digest_file(&std::env::current_exe()?)?;
        if self.once || self.plan {
            return self.update(&self.stamp()?, &compiler, &mut tracked);
        }
        history(&self.out)?;
        let delay = Duration::from_millis(self.debounce_ms);
        let mut pending = None;
        let mut observed = None;
        let mut reconciled = Instant::now();
        let mut quiet = false;
        let mut last_scan_error = None;
        loop {
            let current = self.stamp().map_err(|e| format!("{e:#}"));
            if observed.as_ref() != Some(&current) {
                last_scan_error = None;
                pending = Some(Instant::now());
                observed = Some(current);
            } else if pending.is_some_and(|t| t.elapsed() >= delay) {
                let result = match &current {
                    Ok(stamp) => self.update(stamp, &compiler, &mut tracked),
                    Err(message) => Err(anyhow::anyhow!("{message}")),
                };
                // A persistent lock should not emit the same error on every retry.
                let scan_error = match &result {
                    Err(e) if tracked.is_none() => Some(format!("{e:#}")),
                    Ok(plan) if tracked.is_none() => Some(hash(&serde_json::to_vec(plan)?)),
                    _ => None,
                };
                let repeated = scan_error.is_some() && scan_error == last_scan_error;
                last_scan_error = scan_error;
                if !repeated && (!quiet || !matches!(&result,Ok(v) if v["status"]=="unchanged")) {
                    quiet = matches!(&result,Ok(v) if crate::quality_exit(v)==0);
                    let mut out = std::io::stdout().lock();
                    serde_json::to_writer(&mut out, &crate::envelope(result))?;
                    writeln!(out)?;
                    out.flush()?;
                }
                pending = None;
                reconciled = Instant::now();
            } else if pending.is_none()
                && current.is_ok()
                && reconciled.elapsed() >= Duration::from_secs(RECONCILE_SECONDS)
            {
                if tracked
                    .as_ref()
                    .is_none_or(|files| changed(files).unwrap_or(true))
                {
                    pending = Some(Instant::now());
                }
                reconciled = Instant::now();
            }
            std::thread::sleep(delay.min(Duration::from_millis(250)));
        }
    }
}
