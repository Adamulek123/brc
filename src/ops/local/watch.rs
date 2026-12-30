use super::*;
use crate::{hash, ops, scene};
use std::time::{Duration, Instant, SystemTime};

#[derive(clap::Args, Serialize)]
pub(crate) struct Watch {
    /// Static GLB input directory.
    #[arg(default_value = "Props")]
    input: PathBuf,
    /// Dedicated local history directory, outside the input tree.
    #[arg(long, default_value = "Revisions")]
    out: PathBuf,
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
    #[arg(long)]
    multi_angle: bool,
    /// Require one format for the entire folder (default auto).
    #[arg(long)]
    format: Option<crate::fit::Format>,
    #[arg(long, default_value_t = 1.0)]
    studs_per_meter: f64,
}

struct History {
    next: PathBuf,
    last: Option<PathBuf>,
}

fn history(root: &Path) -> Result<History> {
    let (mut highest, mut complete) = (0, 0);
    if root.try_exists()? {
        project::check_path(root)?;
        for entry in fs::read_dir(root)? {
            let entry = entry?;
            let name = entry.file_name();
            let number: u32 = name
                .to_str()
                .and_then(|s| s.strip_prefix('r'))
                .and_then(|s| s.parse().ok())
                .context("use a dedicated revision directory")?;
            let dir = entry.path();
            ensure!(
                number > 0
                    && name == format!("r{number:06}").as_str()
                    && project::regular(&dir)?.is_dir(),
                "unexpected revision entry"
            );
            highest = highest.max(number);
            let marker = dir.join("complete");
            if marker.try_exists()? {
                ensure!(
                    project::regular(&marker)?.is_file(),
                    "invalid revision marker"
                );
                complete = complete.max(number);
            }
        }
    }
    ensure!(highest < 10000, "start a new history after 10000 revisions");
    Ok(History {
        next: root.join(format!("r{:06}", highest + 1)),
        last: (complete > 0).then(|| root.join(format!("r{complete:06}"))),
    })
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
        project::scan(&self.input, |path, meta| {
            files.insert(path.to_owned(), (meta.len(), meta.modified()?));
            Ok(())
        })?;
        let policy = Path::new("brc.json");
        for path in self.combined.iter().map(PathBuf::as_path).chain([policy]) {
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
        if let Some(format) = self.format {
            job["format"] = json!(format);
        }
        job
    }

    fn update(&self, before: &Stamp, compiler: &str) -> Result<Value> {
        let History { next, last } = history(&self.out)?;
        let mut job = self.request();
        let plan = ops::run(&job)?;
        if crate::quality_exit(&plan) != 0 {
            return Ok(plan);
        }
        let key = hash(&serde_json::to_vec(&(
            compiler,
            &job,
            &plan["policy"],
            self.studs_per_meter,
            inputs(&plan)?,
        ))?);
        let mut old = None;
        if let Some(dir) = &last {
            let receipt = read_json(&dir.join("revision.json"))?;
            let manifest = dir.join("handoff.json");
            ensure!(
                receipt["schema"] == "brc.revision.v1"
                    && receipt["fingerprint"].as_str().is_some_and(|s| hex(s, 64))
                    && project::regular(&manifest)?.is_file()
                    && manifest.metadata()?.len() <= 1 << 20
                    && receipt["manifest_sha256"] == scene::digest_file(&manifest)?,
                "previous revision manifest changed"
            );
            ensure!(
                receipt["scale"]
                    .as_str()
                    .and_then(|s| s.parse::<f64>().ok())
                    == Some(self.studs_per_meter),
                "keep studs per meter fixed within a revision history"
            );
            if receipt["fingerprint"] == key {
                let mut index = sync::prepare(&manifest, self.studs_per_meter)?;
                if index.summary["glbs"] != 0 {
                    let path = dir.join("sync.json");
                    ensure!(
                        project::regular(&path)?.is_file()
                            && path.metadata()?.len() <= 1 << 20
                            && fs::read(&path)? == serde_json::to_vec(&index.data)?,
                        "previous Sync index changed"
                    );
                    index.summary["index"] = json!(path);
                } else {
                    index.summary["next"] = json!("Module delivery only. No Sync templates.");
                }
                let report = dir.join("report.json");
                let meta = project::regular(&report)?;
                ensure!(
                    meta.is_file()
                        && meta.len() <= 8 << 20
                        && receipt["report_sha256"] == scene::digest_file(&report)?,
                    "previous delivery report changed"
                );
                ensure!(
                    &self.stamp()? == before,
                    "inputs changed during verification"
                );
                return Ok(
                    json!({"status":"unchanged","revision":dir,"fingerprint":key,
                    "manifest":manifest,"sync":index.summary,"report":report}),
                );
            }
            old = Some(manifest);
        }
        if self.plan {
            return Ok(
                json!({"status":"planned","revision":next,"previous":last,"fingerprint":key,"build":plan}),
            );
        }
        if !self.out.try_exists()? {
            fs::create_dir(&self.out)?;
        }
        job["plan"] = json!(false);
        job["out"] = json!(next);
        job["compact_reply"] = json!(true);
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
        check_build(&plan, &read_json_mib(&next.join("report.json"), 8)?)?;
        let manifest = next.join("handoff.json");
        let sync::Index { data, mut summary } = sync::prepare(&manifest, self.studs_per_meter)?;
        let changes = old
            .as_deref()
            .map(|p| sync::changes(p, &manifest))
            .transpose()?;
        ensure!(
            &self.stamp()? == before,
            "inputs changed during build, discard incomplete revision"
        );
        if summary["glbs"] != 0 {
            let path = next.join("sync.json");
            write_json(&path, &data)?;
            summary["index"] = json!(path);
        } else {
            summary["next"] = json!("Module delivery only. No Sync templates.");
        }
        let receipt = json!({"schema":"brc.revision.v1","fingerprint":key,"compiler_sha256":compiler,
            "revision":next,"previous":last,"changes":changes,"manifest_sha256":scene::digest_file(&manifest)?,
            "scale":self.studs_per_meter.to_string(),"sync":summary,"report":build["delivery"]["report"],
            "report_sha256":scene::digest_file(&next.join("report.json"))?});
        write_json(&next.join("revision.json"), &receipt)?;
        // Interrupted directories remain evidence and never become the comparison base.
        fs::File::create_new(next.join("complete"))?;
        let mut result = receipt;
        result["status"] = json!("ready");
        result["build"] = build;
        Ok(result)
    }

    pub(crate) fn run(self) -> Result<Value> {
        local(&self.input)?;
        project::check_path(&self.input)?;
        ensure!(self.input.is_dir(), "watch requires a directory");
        let dest = destination(&self.out)?;
        let input = self.input.canonicalize()?;
        ensure!(
            !dest.starts_with(&input) && !input.starts_with(&dest),
            "keep revision history separate from inputs"
        );
        ensure!(
            self.studs_per_meter.is_finite() && self.studs_per_meter > 0.,
            "invalid studs per meter"
        );
        if let Some(path) = &self.combined {
            local(path)?;
        }
        let compiler = scene::digest_file(&std::env::current_exe()?)?;
        if self.once || self.plan {
            return self.update(&self.stamp()?, &compiler);
        }
        history(&self.out)?;
        let delay = Duration::from_millis(self.debounce_ms);
        let mut pending = None;
        let mut observed = None;
        loop {
            let current = self.stamp().map_err(|e| format!("{e:#}"));
            if observed.as_ref() != Some(&current) {
                pending = Some(Instant::now());
                observed = Some(current);
            } else if pending.is_some_and(|t| t.elapsed() >= delay) {
                let result = match &current {
                    Ok(stamp) => self.update(stamp, &compiler),
                    Err(message) => Err(anyhow::anyhow!("{message}")),
                };
                let mut out = std::io::stdout().lock();
                serde_json::to_writer(&mut out, &crate::envelope(result))?;
                writeln!(out)?;
                out.flush()?;
                pending = None;
            }
            std::thread::sleep(delay.min(Duration::from_millis(250)));
        }
    }
}
