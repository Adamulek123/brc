//! Validate the last completed revision before using it as a comparison base.
use super::*;

pub(super) struct History {
    pub next: PathBuf,
    pub last: Option<PathBuf>,
    predecessor: Option<PathBuf>,
}

pub(super) fn history(root: &Path) -> Result<History> {
    let mut highest = 0;
    let mut complete = BTreeSet::new();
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
            match dir.join("complete").symlink_metadata() {
                Ok(_) => {
                    let marker = project::regular(&dir.join("complete"))?;
                    ensure!(
                        marker.is_file() && marker.len() == 0,
                        "invalid revision marker"
                    );
                    complete.insert(dir);
                }
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                    ensure!(
                        !dir.join("revision.sha256").try_exists()?,
                        "sealed revision missing completion marker"
                    );
                }
                Err(e) => return Err(e.into()),
            }
        }
    }
    ensure!(highest < 10000, "start a new history after 10000 revisions");
    Ok(History {
        next: root.join(format!("r{:06}", highest + 1)),
        last: complete.pop_last(),
        predecessor: complete.pop_last(),
    })
}

pub(super) fn digest(path: &Path, max_mib: u64) -> Result<String> {
    project::check_path(path)?;
    let meta = project::regular(path)?;
    ensure!(
        meta.is_file() && meta.len() <= max_mib << 20,
        "invalid evidence {}",
        path.display()
    );
    scene::digest_file(path)
}

// Reuse the scored cache verifier even for uncached builds. Bind the report
// to the actual selected output, all candidate manifests and the control.
pub(super) fn proof(report: &Value, manifest: &Path) -> Result<String> {
    ensure!(
        report["status"] == "ready"
            && report["gate_passed"] == true
            && report["resource_passed"] == true
            && report["delivery"]["items"] == read_json(manifest)?,
        "delivery evidence mismatch"
    );
    let rows = report["assets"].as_array().context("missing assets")?;
    ensure!(
        report["delivery"]["items"]
            .as_object()
            .is_some_and(|o| o.len() == rows.len()),
        "manifest size mismatch"
    );
    let mut evidence = vec![];
    for row in rows {
        let path = row["path"].as_str().context("missing source path")?;
        let id = delivery::sku(path);
        ensure!(
            report["delivery"]["sources"][path] == id,
            "delivery ID mismatch"
        );
        let entry = &report["delivery"]["items"][&id];
        let mut fit = row["fit"].clone();
        let selected = &mut fit["selected"];
        let glb = selected["glb"].is_string();
        if !glb && selected["module_sha256"].is_null() {
            selected["module_sha256"] = entry["sha256"].clone();
        }
        let field = if glb { "glb_sha256" } else { "module_sha256" };
        ensure!(selected[field] == entry["sha256"], "delivery hash mismatch");
        evidence.push(project::cache::verify(
            &fit,
            row,
            serde_json::from_value(row["limits"].clone())?,
        )?);
    }
    Ok(hash(&serde_json::to_vec(&evidence)?))
}

impl History {
    pub(super) fn previous(&self, scale: f64) -> Result<Option<(Value, Value)>> {
        let Some(dir) = &self.last else {
            return Ok(None);
        };
        let marker = project::regular(&dir.join("complete"))?;
        ensure!(
            marker.is_file() && marker.len() == 0,
            "invalid comparison base marker"
        );
        let path = dir.join("revision.json");
        let receipt = read_json(&path)?;
        let manifest = dir.join("handoff.json");
        let report = dir.join("report.json");
        ensure!(
            receipt["schema"] == "brc.revision.v1"
                && receipt["revision"] == json!(dir)
                && receipt["previous"] == json!(self.predecessor)
                && receipt["report"] == json!(report)
                && receipt["sync"]["manifest"] == json!(manifest)
                && ["fingerprint", "compiler_sha256"]
                    .iter()
                    .all(|k| receipt[k].as_str().is_some_and(|s| hex(s, 64)))
                && receipt["manifest_sha256"] == digest(&manifest, 1)?
                && receipt["report_sha256"] == digest(&report, 8)?,
            "previous revision changed"
        );
        ensure!(
            receipt["scale"].as_str().and_then(|s| s.parse().ok()) == Some(scale),
            "keep studs per meter fixed within a revision history"
        );
        let report = read_json_mib(&report, 8)?;
        let proof = proof(&report, &manifest)?;
        let seal = dir.join("revision.sha256");
        // Pre-review v1 histories do not have a seal. They still need to pass
        // delivery, fit and index verification before the next build.
        if report.get("groups").is_some()
            || receipt.get("proof_sha256").is_some()
            || receipt.get("review").is_some()
            || seal.try_exists()?
        {
            ensure!(
                project::regular(&seal)?.len() == 64
                    && fs::read_to_string(seal)? == digest(&path, 1)?
                    && receipt["proof_sha256"] == proof,
                "revision receipt or fit evidence changed"
            );
        }
        let index = sync::prepare(&manifest, scale)?;
        if index.summary["glbs"] != 0 {
            let file = dir.join("sync.json");
            ensure!(
                receipt["sync"]["index"] == json!(file)
                    && project::regular(&file)?.len() <= 1 << 20
                    && fs::read(file)? == serde_json::to_vec(&index.data)?,
                "previous Sync index changed"
            );
        }
        if let Some(review) = receipt.get("review") {
            review::verify_files(dir, review)?;
            if let Some(proposal) = review.get("proposal") {
                ensure!(
                    proposal["sha256"] == digest(&dir.join("updates.json"), 1)?,
                    "Sync proposal changed"
                );
            }
        }
        Ok(Some((receipt, report)))
    }
}
