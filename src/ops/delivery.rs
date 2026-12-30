//! Collect only the final, passing fits. A ready report requires a complete handoff manifest.
use super::{Job, project};
use crate::automation::handoff;
use crate::{automation, hash, safe};
use anyhow::{Context, Result, ensure};
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    fs,
    io::{Read, Write},
    path::{Component, Path, PathBuf},
};

type Previous = BTreeMap<String, handoff::Entry>;

pub(super) fn previous(path: &Path) -> Result<Previous> {
    project::check_path(path)?;
    ensure!(path.is_file(), "expected previous manifest");
    handoff::manifest(path)
}

pub(super) fn check(job: &Job, out: &Path) -> Result<()> {
    ensure!(
        job.op == "optimize" && !job.fast,
        "out requires scored optimize. Omit fast for a verified export"
    );
    ensure!(
        out.to_str()
            .is_some_and(|s| !s.contains(':') && !s.ends_with([' ', '.']))
            && out.file_name().is_some()
            && out
                .components()
                .all(|c| matches!(c, Component::Normal(_) | Component::CurDir)),
        "out must be a new relative directory without traversal"
    );
    let root = std::env::current_dir()?.canonicalize()?;
    let parent = out.parent().context("missing output parent")?;
    project::check_path(parent)?;
    let parent = root.join(parent);
    ensure!(parent.is_dir(), "expected existing output parent");
    let dest = parent.canonicalize()?.join(out.file_name().unwrap());
    ensure!(dest.starts_with(&root), "out must stay in the project");
    ensure!(
        !job.input.is_dir() || !dest.starts_with(job.input.canonicalize()?),
        "choose out outside the input folder to avoid reimporting outputs"
    );
    ensure!(
        !out.components()
            .find(|c| matches!(c, Component::Normal(_)))
            .is_some_and(|c| c.as_os_str().eq_ignore_ascii_case("runs"))
            && out
                .symlink_metadata()
                .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound),
        "choose a new output directory. Existing files are never replaced"
    );
    Ok(())
}

pub(super) fn sku(name: &str) -> String {
    let stem = Path::new(name)
        .file_stem()
        .unwrap_or_default()
        .to_string_lossy();
    let slug: String = stem
        .chars()
        .take(48)
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' {
                c
            } else {
                '_'
            }
        })
        .collect();
    format!("{slug}_{}", &hash(name.as_bytes())[..12])
}

// Bound the saved report while encoding, even for detailed fits with many issues.
#[derive(Default)]
struct ReportBytes(Vec<u8>);

impl Write for ReportBytes {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        if buf.len() > (8 << 20) - self.0.len() {
            return Err(std::io::Error::other(
                "report exceeds 8 MiB. Rerun with --brief or without --compact-reply",
            ));
        }
        self.0.extend_from_slice(buf);
        Ok(buf.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

pub(super) fn verify(dest: &Path, row: &Value, expected: &str, name: &str) -> Result<Value> {
    let glb = row["glb"].is_string();
    let request = json!({"op":"verify","input":dest,"sha256":expected});
    let check = automation::run(&request, None)?;
    let (triangles, parts) = if glb {
        (&check["triangles"], &check["mesh_parts"])
    } else {
        ensure!(
            check["packet_bytes"] == row["actual"]["packet_bytes"]
                && check["texture_rgba_bytes"] == row["actual"]["texture_rgba_bytes"],
            "module costs changed for {name}"
        );
        (&check["triangles"][0], &check["mesh_parts_by_lod"][0])
    };
    ensure!(
        check["gate_passed"] == true
            && *triangles == row["actual"]["triangles"]
            && *parts == row["actual"]["mesh_parts"],
        "verification failed for {name}"
    );
    Ok(check)
}

struct Delivery<'a> {
    out: &'a Path,
    files: Vec<PathBuf>,
    manifest: BTreeMap<String, Value>,
    sources: BTreeMap<String, String>,
    copies: BTreeMap<PathBuf, Value>,
    outputs: BTreeMap<(&'static str, String), Value>,
}
impl Delivery<'_> {
    fn create(&mut self, path: &Path) -> Result<fs::File> {
        let file = fs::File::create_new(path)?;
        self.files.push(path.to_owned());
        Ok(file)
    }
    fn collect(&mut self, name: &str, fit: &Value) -> Result<()> {
        let row = &fit["selected"];
        ensure!(
            fit["gate_passed"] == true && fit["resource_passed"] == true,
            "missing passing fit for {name}"
        );
        let glb = row["glb"].is_string();
        let (key, ext) = if glb {
            ("glb", "glb")
        } else {
            ("module", "rbxmx")
        };
        let source = PathBuf::from(row[key].as_str().context("missing selected artifact")?);
        let id = sku(name);
        ensure!(
            safe(&id) && !self.manifest.contains_key(&id),
            "duplicate output name for {name}"
        );
        self.sources.insert(name.to_owned(), id.clone());
        if let Some(copy) = self.copies.get(&source) {
            self.manifest.insert(id, copy.clone());
            return Ok(());
        }
        let limit = if glb { 256 << 20 } else { 128 << 20 };
        ensure!(
            source.metadata()?.len() <= limit,
            "artifact exceeds handoff limit"
        );
        let expected = if glb {
            row["glb_sha256"]
                .as_str()
                .context("missing selected GLB digest")?
                .to_owned()
        } else {
            match row["module_sha256"].as_str() {
                Some(digest) => digest.to_owned(),
                None => crate::scene::digest_file(&source)?,
            }
        };
        // Different fits (including different allocations) may produce the
        // same bytes. Verify every new source before sharing a physical copy.
        let identity = (ext, expected.clone());
        if let Some(copy) = self.outputs.get(&identity) {
            verify(&source, row, &expected, name)?;
            self.copies.insert(source, copy.clone());
            self.manifest.insert(id, copy.clone());
            return Ok(());
        }
        let dest = self.out.join(format!("{id}.{ext}"));
        let mut output = self.create(&dest)?;
        let mut input = fs::File::open(&source)?.take(limit + 1);
        let bytes = std::io::copy(&mut input, &mut output)?;
        ensure!(bytes <= limit, "artifact exceeds handoff limit");
        output.flush()?;
        drop(output);
        let check = verify(&dest, row, &expected, name)?;
        let entry = json!({"path":dest.to_str().context("expected UTF-8 output path")?.replace(std::path::MAIN_SEPARATOR,"/"),"sha256":check[format!("{key}_sha256")]});
        self.outputs.insert(identity, entry.clone());
        self.copies.insert(source, entry.clone());
        self.manifest.insert(id, entry);
        Ok(())
    }
    fn finish(
        &mut self,
        input: &Path,
        report: &mut Value,
        compact_reply: bool,
        previous: Option<Previous>,
    ) -> Result<()> {
        if let Some(rows) = report["assets"].as_array() {
            for row in rows {
                self.collect(
                    row["path"].as_str().context("missing asset name")?,
                    &row["fit"],
                )?;
            }
        } else {
            // A single file uses the project as its root. Keep the supplied
            // path for external CLI inputs instead of exposing a resolved path.
            let root = std::env::current_dir()?.canonicalize()?;
            let name = input
                .canonicalize()?
                .strip_prefix(root)
                .unwrap_or(input)
                .to_str()
                .context("expected UTF-8 input path")?
                .replace(std::path::MAIN_SEPARATOR, "/");
            self.collect(&name, report)?;
        }
        let manifest = self.out.join("handoff.json");
        let encoded = serde_json::to_vec_pretty(&self.manifest)?;
        if report.get("groups").is_some() {
            let current = handoff::parse_manifest(&encoded)?;
            if let Some(old) = previous {
                let changes = handoff::compare_manifests(old, &current);
                let review = ["added", "changed"]
                    .into_iter()
                    .flat_map(|key| changes[key].as_array().into_iter().flatten())
                    .filter_map(Value::as_str)
                    .collect::<std::collections::BTreeSet<_>>();
                let mut visuals = Vec::new();
                for row in report["assets"].as_array().context("missing assets")? {
                    let path = row["path"].as_str().context("missing path")?;
                    let id = &self.sources[path];
                    if review.contains(id.as_str()) {
                        let selected = &row["fit"]["selected"];
                        visuals.push(json!({"path":path,"id":id,"sha256":self.manifest[id]["sha256"],
                            "metrics":selected["metrics"],"evidence":selected["evidence"],
                            "advisories":row["decision"]["advisories"],"visual_risks":selected["decisions"]["visual_risks"]}));
                    }
                }
                report["visual_changes"] = Value::Array(visuals);
                report["manifest_changes"] = changes;
            }
        }
        report["delivery"] = json!({"directory":self.out,"manifest":manifest,"files":self.outputs.len(),
            "items":self.manifest,"sources":self.sources});
        let pending = if compact_reply {
            let path = self.out.join("report.json");
            report["delivery"]["report"] = json!(path);
            let mut bytes = ReportBytes::default();
            serde_json::to_writer(&mut bytes, &report)?;
            self.summarize(report)?;
            Some((self.create(&path)?, bytes))
        } else {
            None
        };
        let mut file = self.create(&manifest)?;
        file.write_all(&encoded)?;
        file.flush()?;
        // A locked file can survive cleanup. Keep it empty until the manifest
        // is complete so a failed handoff cannot leave a valid ready report.
        if let Some((mut file, bytes)) = pending {
            file.write_all(&bytes.0)?;
        }
        Ok(())
    }

    // Keep the warning codes on every charged path, including aliases.
    fn summarize(&self, report: &mut Value) -> Result<()> {
        let details = report["delivery"]
            .as_object_mut()
            .context("missing delivery details")?;
        details.remove("items");
        details.remove("sources");
        for row in report["assets"]
            .as_array_mut()
            .context("compact_reply requires folder assets")?
        {
            let path = row["path"].as_str().context("missing asset name")?;
            let id = self.sources.get(path).context("missing delivery ID")?;
            let format = if row["fit"]["selected"]["glb"].is_string() {
                "glb"
            } else {
                "module"
            };
            let mut short = json!({
                "path":row["path"], "id":id, "file":self.manifest[id]["path"],
                "format":format, "advisories":row["decision"]["advisories"]
            });
            if let Some(status) = row.get("cache") {
                short["cache"] = status.clone();
            }
            if let Some(reason) = row["fit"].get("format_reason") {
                short["format_reason"] = reason.clone();
            }
            if let Some(risks) = row["decision"]["visual_risks"]
                .as_array()
                .filter(|v| !v.is_empty())
            {
                short["visual_risks"] =
                    Value::Array(risks.iter().map(|risk| risk["code"].clone()).collect());
            }
            *row = short;
        }
        report["compact_reply"] = true.into();
        Ok(())
    }
}

fn cleanup(out: &Path, files: &[PathBuf], mut failure: anyhow::Error) -> anyhow::Error {
    for path in files {
        if let Err(e) = fs::remove_file(path)
            && e.kind() != std::io::ErrorKind::NotFound
        {
            failure = failure.context(format!("cleanup failed for {}: {e}", path.display()));
        }
    }
    if let Err(e) = fs::remove_dir(out)
        && e.kind() != std::io::ErrorKind::NotFound
    {
        failure = failure.context(format!("cleanup failed for {}: {e}", out.display()));
    }
    failure
}

pub(super) fn publish(job: &Job, report: &mut Value, previous: Option<Previous>) -> Result<()> {
    let Some(out) = &job.out else { return Ok(()) };
    if job.plan
        || report["gate_passed"] != true
        || report["resource_passed"] != true
        || crate::quality_exit(report) != 0
    {
        return Ok(());
    }
    fs::create_dir(out).context("create new export directory")?;
    let mut delivery = Delivery {
        out,
        files: Vec::new(),
        manifest: BTreeMap::new(),
        sources: BTreeMap::new(),
        copies: BTreeMap::new(),
        outputs: BTreeMap::new(),
    };
    if let Err(e) = delivery.finish(&job.input, report, job.compact_reply, previous) {
        return Err(cleanup(out, &delivery.files, e))
            .context("export failed, retain the original run evidence");
    }
    Ok(())
}

#[test]
fn matching_claim_does_not_skip_verifying_another_source() -> Result<()> {
    let dir = crate::reserve_run(&std::env::temp_dir(), line!() as u128)?;
    let source = dir.join("other.glb");
    fs::write(&source, b"wrong bytes")?;
    let digest = hash(b"previous output");
    let mut delivery = Delivery {
        out: &dir,
        files: Vec::new(),
        manifest: BTreeMap::new(),
        sources: BTreeMap::new(),
        copies: BTreeMap::new(),
        outputs: BTreeMap::from([(("glb", digest.clone()), json!({"sha256":digest}))]),
    };
    let fit = json!({"gate_passed":true, "resource_passed":true,
        "selected":{"glb":source,"glb_sha256":digest}});
    assert!(delivery.collect("Harbor/item.glb", &fit).is_err());
    assert!(delivery.manifest.is_empty() && delivery.files.is_empty());
    fs::remove_file(source)?;
    fs::remove_dir(dir)?;
    Ok(())
}

#[test]
fn report_size_limit_is_inclusive() {
    let mut report = ReportBytes(Vec::with_capacity(8 << 20));
    report.0.resize((8 << 20) - 1, 0);
    report.write_all(b"}").unwrap();
    assert!(report.write_all(b"x").is_err());
    assert_eq!(report.0.len(), 8 << 20);
}

#[test]
fn manifest_collision_never_exposes_a_ready_report() -> Result<()> {
    let out = crate::reserve_run(&std::env::temp_dir(), line!() as u128)?;
    let sentinel = out.join("handoff.json");
    fs::write(&sentinel, b"existing")?;
    let mut delivery = Delivery {
        out: &out,
        files: Vec::new(),
        manifest: BTreeMap::new(),
        sources: BTreeMap::new(),
        copies: BTreeMap::new(),
        outputs: BTreeMap::new(),
    };
    let mut report = json!({"status":"ready","assets":[]});
    // Inspect the reserved file before cleanup, even on platforms without locks.
    let err = delivery
        .finish(Path::new("."), &mut report, true, None)
        .unwrap_err();
    assert_eq!(
        err.downcast_ref::<std::io::Error>().unwrap().kind(),
        std::io::ErrorKind::AlreadyExists
    );
    let path = out.join("report.json");
    assert!(fs::read(&path)?.is_empty());
    #[cfg(windows)]
    let lock = {
        use std::os::windows::fs::OpenOptionsExt;
        fs::OpenOptions::new()
            .read(true)
            .share_mode(1)
            .open(&path)?
    };
    let failure = cleanup(&out, &delivery.files, err);
    #[cfg(windows)]
    {
        assert!(
            format!("{failure:#}").contains(&format!("cleanup failed for {}:", path.display()))
        );
        assert!(fs::read(&path)?.is_empty());
        drop(lock);
        fs::remove_file(path)?;
    }
    #[cfg(not(windows))]
    assert!(!path.try_exists()?, "{failure:#}");
    assert_eq!(fs::read(&sentinel)?, b"existing");
    fs::remove_file(sentinel)?;
    fs::remove_dir(out)?;
    Ok(())
}

#[test]
fn cleanup_reports_residual_paths_and_preserves_the_export_error() -> Result<()> {
    let out = crate::reserve_run(&std::env::temp_dir(), line!() as u128)?;
    let blocked = out.join("blocked.glb");
    let removable = out.join("removable.glb");
    // A directory in a file's place makes remove_file fail on every platform.
    fs::create_dir(&blocked)?;
    fs::write(&removable, b"partial")?;
    let err = cleanup(
        &out,
        &[blocked.clone(), removable.clone()],
        anyhow::anyhow!("manifest write failed"),
    );
    let message = format!("{err:#}");
    assert!(message.contains("manifest write failed"));
    for path in [&blocked, &out] {
        assert!(message.contains(&format!("cleanup failed for {}:", path.display())));
    }
    assert!(!removable.try_exists()?);
    fs::remove_dir(blocked)?;
    fs::remove_dir(out)?;
    Ok(())
}
