use super::*;
use crate::automation;
use glam::Vec3;

#[derive(clap::Args, Serialize)]
pub(crate) struct Sync {
    /// Project-relative handoff.json from a scored delivery.
    manifest: PathBuf,
    /// New directory for sync.json. Omit for a read-only check.
    #[arg(long, value_name = "DIR")]
    out: Option<PathBuf>,
    /// Verify and preview without writing.
    #[arg(long, alias = "dry-run")]
    plan: bool,
    /// Compare IDs and output digests with an earlier manifest.
    #[arg(long)]
    against: Option<PathBuf>,
    /// Match the scale of the existing Studio templates.
    #[arg(long, default_value_t = 1.0)]
    studs_per_meter: f64,
}

pub(super) fn changes(old: &Path, current: &Path) -> Result<Value> {
    local(old)?;
    project::check_path(old)?;
    ensure!(old.is_file(), "expected previous manifest");
    automation::handoff::changes(old, current)
}

fn bounds(check: &Value, scale: f64) -> Result<([f64; 3], [f64; 3])> {
    let b = &check["bounds"];
    ensure!(
        b["space"] == "glb" && (1..=512).contains(&check["mesh_parts"].as_u64().unwrap_or(0)),
        "expected GLB bounds and 1..512 mesh parts"
    );
    let scaled = |key: &str| -> Result<_> {
        let v: [f64; 3] = serde_json::from_value(b[key].clone())?;
        let coords = v.map(|n| n * scale);
        let point = Vec3::from_array(coords.map(|n| n as f32));
        ensure!(
            point.length().is_finite(),
            "bounds exceed Studio Vector3 range"
        );
        Ok((coords, point))
    };
    let (min, lo) = scaled("min")?;
    let (max, hi) = scaled("max")?;
    let span = (hi - lo).length();
    ensure!(
        lo.cmple(hi).all() && span > 0. && span.is_finite(),
        "invalid scaled Studio bounds"
    );
    Ok((min, max))
}

pub(super) struct Index {
    pub data: Value,
    pub summary: Value,
}

pub(super) fn prepare(manifest: &Path, scale: f64) -> Result<Index> {
    ensure!(
        scale.is_finite() && scale > 0.,
        "studs per meter must be finite and positive"
    );
    let rows = read_json(manifest)?;
    let rows = rows.as_object().context("expected a handoff manifest")?;
    ensure!((1..=512).contains(&rows.len()), "expected 1..512 entries");
    automation::handoff::validate_skus(rows.keys())?;
    let dir = manifest
        .canonicalize()?
        .parent()
        .context("missing manifest directory")?
        .to_owned();
    let mut index = vec![json!("brc-sync-1")];
    let mut modules = vec![];
    let mut templates = BTreeSet::new();
    let mut verified = BTreeMap::new();
    for (id, entry) in rows {
        ensure!(
            valid_id(id) && entry.as_object().is_some_and(|o| o.len() == 2),
            "invalid handoff entry {id}"
        );
        let raw = entry["path"].as_str().context("missing path")?;
        let sha = entry["sha256"].as_str().context("missing sha256")?;
        let path = Path::new(raw);
        local(path)?;
        ensure!(
            !raw.contains('\\') && hex(sha, 64),
            "invalid handoff path or digest for {id}"
        );
        project::check_path(path)?;
        ensure!(
            path.is_file() && path.canonicalize()?.parent() == Some(&dir),
            "expected file beside manifest for {id}"
        );
        let glb = path.extension().is_some_and(|ext| ext == "glb");
        ensure!(
            glb || path.extension().is_some_and(|ext| ext == "rbxmx"),
            "unsupported file for {id}"
        );
        // Check every distinct path, even if another file already matched this digest.
        let check = match verified.entry(raw) {
            std::collections::btree_map::Entry::Occupied(e) => e.into_mut(),
            std::collections::btree_map::Entry::Vacant(e) => e.insert(
                automation::run(&json!({"op":"verify","input":raw,"sha256":sha}), None)
                    .with_context(|| format!("verify {id}"))?,
            ),
        };
        let key = if glb { "glb_sha256" } else { "module_sha256" };
        ensure!(
            check["gate_passed"] == true && check[key] == sha,
            "digest mismatch for {id}"
        );
        if !glb {
            modules.push(id);
            continue;
        }
        let ([x, y, z], [u, v, w]) = bounds(check, scale)?;
        index.push(json!([id, sha, check["mesh_parts"], x, y, z, u, v, w]));
        templates.insert(format!("BRC_{sha}"));
    }
    let summary = json!({"manifest":manifest,"studs_per_meter":scale,"templates":templates,
        "glbs":index.len()-1,"skipped_modules":modules,
        "next":"Check matching existing templates, then preview and explicitly apply in BRC Sync."});
    Ok(Index {
        data: Value::Array(index),
        summary,
    })
}

impl Sync {
    pub(crate) fn run(self) -> Result<Value> {
        if let Some(out) = &self.out {
            destination(out)?;
            ensure!(
                out.symlink_metadata()
                    .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound),
                "choose a new output directory"
            );
        }
        let Index { data, mut summary } = prepare(&self.manifest, self.studs_per_meter)?;
        ensure!(summary["glbs"] != 0, "no static GLB in this delivery");
        if let Some(old) = &self.against {
            summary["changes"] = changes(old, &self.manifest)?;
        }
        if let Some(out) = self.out.filter(|_| !self.plan) {
            fs::create_dir(&out)?;
            let index = out.join("sync.json");
            write_json(&index, &data)?;
            summary["index"] = json!(index);
            summary["status"] = json!("ready");
        } else {
            summary["status"] = json!("planned");
        }
        summary["rows"] = data;
        Ok(summary)
    }
}
