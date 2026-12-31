//! A project-local index into immutable fit evidence. Never copy from a delivery.
use super::{Budget, Job, check_path, hash, regular, scene};
use crate::ops::delivery;
use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    fs,
    io::{ErrorKind, Read, Write},
    path::{Component, Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

const MAX_INDEX: usize = 8 << 20;

pub(super) struct Cache {
    dir: PathBuf,
    settings: String,
    hits: usize,
    misses: usize,
    invalid: usize,
}

// Resolve existing prefixes before creating anything. In particular a cache
// must never create the requested delivery directory or enter the source tree.
pub(in crate::ops) fn directory(dir: &Path, input: &Path, out: Option<&Path>) -> Result<PathBuf> {
    let root = std::env::current_dir()?.canonicalize()?;
    let input = input.canonicalize()?;
    let mut path = root.clone();
    for part in dir.components() {
        if part == Component::CurDir {
            continue;
        }
        let Component::Normal(name) = part else {
            anyhow::bail!("cache_dir must be project-relative without traversal");
        };
        let name = name.to_str().context("expected UTF-8 cache_dir")?;
        ensure!(
            !name.contains([':', '\\'])
                && !name.ends_with(['.', ' '])
                && !name.eq_ignore_ascii_case(".git")
                && !(path == root
                    && (name.eq_ignore_ascii_case("runs")
                        || name.eq_ignore_ascii_case("brc.json"))),
            "unsafe cache_dir"
        );
        path.push(name);
        match path.symlink_metadata() {
            Ok(_) => {
                ensure!(regular(&path)?.is_dir(), "expected cache directory");
                path = path.canonicalize()?;
                ensure!(path.starts_with(&root), "cache_dir outside project");
            }
            Err(e) if e.kind() == ErrorKind::NotFound => (),
            Err(e) => return Err(e.into()),
        }
    }
    ensure!(
        path != root && !path.starts_with(&input) && !input.starts_with(&path),
        "choose cache_dir separate from input"
    );
    if let Some(out) = out {
        let parent = root
            .join(out.parent().context("missing output parent")?)
            .canonicalize()?;
        let out = parent.join(out.file_name().context("missing output name")?);
        let normalized = |p: &Path| {
            if cfg!(windows) {
                PathBuf::from(p.to_string_lossy().to_lowercase())
            } else {
                p.to_owned()
            }
        };
        let (cache, out) = (normalized(&path), normalized(&out));
        ensure!(
            !cache.starts_with(&out) && !out.starts_with(&cache),
            "choose cache_dir separate from out"
        );
    }
    Ok(path)
}

impl Cache {
    pub(super) fn open(job: &Job, policy: &Value, limits: Budget) -> Result<Option<Self>> {
        let Some(dir) = &job.cache_dir else {
            return Ok(None);
        };
        let dir = directory(dir, &job.input, job.out.as_deref())?;
        if job.plan {
            return Ok(None);
        }
        // Include the executable as well as the release version so two local
        // builds with different compiler or runtime code cannot share a fit.
        let settings = hash(&serde_json::to_vec(&(
            "brc-folder-v1",
            env!("CARGO_PKG_VERSION"),
            scene::digest_file(&std::env::current_exe()?)?,
            policy,
            limits,
            job.format,
            job.multi_angle,
            job.probe_recovery,
            job.brief,
        ))?);
        fs::create_dir_all(&dir)?;
        check_path(&dir)?;
        Ok(Some(Self {
            dir,
            settings,
            hits: 0,
            misses: 0,
            invalid: 0,
        }))
    }

    pub(super) fn summary(&self) -> Value {
        json!({"hits":self.hits,"misses":self.misses,"invalid":self.invalid})
    }

    pub(super) fn fit(
        &mut self,
        source: &str,
        budget: Budget,
        row: &mut Value,
        build: impl FnOnce() -> Result<Value>,
    ) -> Result<Value> {
        let key = hash(&serde_json::to_vec(&(&self.settings, source, budget))?);
        let file = self.dir.join(format!("brc-{key}.idx"));
        match file.symlink_metadata() {
            Ok(_) => {
                ensure!(regular(&file)?.is_file(), "unsafe cache entry");
                match load(&file, &key, row, budget) {
                    Ok(mut fit) => {
                        self.hits += 1;
                        fit["input"] = row["input"].clone();
                        fit["ms"] = Value::Null;
                        row["cache"] = json!("hit");
                        return Ok(fit);
                    }
                    Err(_) => self.invalid += 1,
                }
            }
            Err(e) if e.kind() == ErrorKind::NotFound => (),
            Err(e) => return Err(e.into()),
        }
        self.misses += 1;
        row["cache"] = json!("miss");
        let mut fit = build()?;
        if !fit["selected"].is_null() {
            if let Some(path) = fit["selected"]["module"].as_str() {
                fit["selected"]["module_sha256"] = json!(scene::digest_file(Path::new(path))?);
            }
            let evidence = verify(&fit, row, budget)?;
            let entry = Entry { key, fit, evidence };
            let bytes = serde_json::to_vec(&entry)?;
            if bytes.len() <= MAX_INDEX {
                publish(&file, &bytes)?;
            }
            fit = entry.fit;
        }
        Ok(fit)
    }
}

#[derive(Serialize, Deserialize)]
struct Entry {
    key: String,
    fit: Value,
    evidence: Vec<String>,
}

fn bounded(path: &Path, limit: usize) -> Result<Vec<u8>> {
    let mut bytes = Vec::new();
    fs::File::open(path)?
        .take(limit as u64 + 1)
        .read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= limit, "oversized cache metadata");
    Ok(bytes)
}

fn load(file: &Path, key: &str, row: &Value, budget: Budget) -> Result<Value> {
    let bytes = bounded(file, MAX_INDEX + 64)?;
    let (digest, data) = bytes
        .split_at_checked(64)
        .context("truncated cache entry")?;
    ensure!(hash(data).as_bytes() == digest, "corrupt cache entry");
    let entry: Entry = serde_json::from_slice(data)?;
    ensure!(entry.key == key, "wrong cache key");
    ensure!(
        verify(&entry.fit, row, budget)? == entry.evidence,
        "fit evidence changed"
    );
    Ok(entry.fit)
}

// One closed file, one same-directory rename. A concurrent reader sees a
// complete old or new generation, even while a corrupt entry is repaired.
fn publish(file: &Path, bytes: &[u8]) -> Result<()> {
    let now = SystemTime::now().duration_since(UNIX_EPOCH)?.as_nanos();
    let temp = file.with_extension(format!("{}-{now}.tmp", std::process::id()));
    let mut output = fs::File::create_new(&temp)?;
    let result = (|| -> Result<()> {
        output.write_all(hash(bytes).as_bytes())?;
        output.write_all(bytes)?;
        output.flush()?;
        drop(output);
        fs::rename(&temp, file)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}

fn evidence_dir(value: &Value) -> Result<PathBuf> {
    let dir = Path::new(value.as_str().context("missing fit evidence")?);
    let name = dir
        .file_name()
        .and_then(|s| s.to_str())
        .context("missing run name")?;
    ensure!(
        name.starts_with("fit-") && dir == crate::run_path(name)?,
        "unsafe fit evidence"
    );
    check_path(dir)?;
    Ok(dir.to_owned())
}

pub(in crate::ops) fn verify(fit: &Value, row: &Value, budget: Budget) -> Result<Vec<String>> {
    let selected = &fit["selected"];
    ensure!(
        fit["gate_passed"] == true
            && fit["resource_passed"] == true
            && selected["visual_passed"] == true
            && selected["violations"] == json!([])
            && (fit.get("multi_angle").is_none() || selected["multi_angle"]["passed"] == true),
        "expected a passing scored fit"
    );
    let actual = &selected["actual"];
    for (field, cap) in [
        ("triangles", u64::from(budget.triangles)),
        ("mesh_parts", budget.parts),
        ("texture_rgba_bytes", budget.texture_bytes),
        ("packet_bytes", budget.packet_bytes),
    ] {
        ensure!(
            fit["limits"][field] == cap && actual[field].as_u64().is_some_and(|n| n <= cap),
            "invalid {field} cost"
        );
    }
    let dir = evidence_dir(&selected["evidence"])?;
    let manifest = dir.join("manifest.json");
    ensure!(regular(&manifest)?.is_file(), "missing manifest");
    let bytes = bounded(&manifest, MAX_INDEX)?;
    let proof: Value = serde_json::from_slice(&bytes)?;
    ensure!(
        proof["source_sha256"] == row["source_sha256"]
            && proof["gate_passed"] == true
            && proof["comparison"]["passed"] == true
            && proof["resources"]["passed"] == true
            && proof["resources"]["actual"] == *actual
            && proof["comparison"]["reference"] == fit["control"]["reference"],
        "fit evidence mismatch"
    );
    if let Some(images) = proof["external_images"].as_array() {
        for image in images {
            let uri = image["uri"].as_str().context("missing image URI")?;
            ensure!(
                image["sha256"].is_string() && image["sha256"] == row["external_images"][uri],
                "image changed during fit"
            );
        }
    }
    let control = Path::new(
        fit["control"]["reference"]
            .as_str()
            .context("missing control")?,
    );
    let parent = control.parent().context("missing control directory")?;
    let control_dir = evidence_dir(&json!(parent))?;
    ensure!(
        control == control_dir.join("first-lit.png") && regular(control)?.len() <= 8 << 20,
        "invalid control"
    );
    let mut evidence = vec![hash(&bytes), scene::digest_file(control)?];
    for candidate in fit["candidates"].as_array().context("missing candidates")? {
        if let Some(path) = candidate
            .get("evidence")
            .filter(|p| *p != &selected["evidence"])
        {
            let path = evidence_dir(path)?.join("manifest.json");
            ensure!(
                regular(&path)?.len() <= MAX_INDEX as u64,
                "invalid candidate manifest"
            );
            evidence.push(scene::digest_file(&path)?);
        }
    }
    verify_artifact(&dir, selected, &proof)?;
    Ok(evidence)
}

fn verify_artifact(dir: &Path, selected: &Value, proof: &Value) -> Result<()> {
    let glb = selected["glb"].is_string();
    let (field, name) = if glb {
        ("glb", "Scene.glb")
    } else {
        ("module", "Scene.rbxmx")
    };
    let artifact = dir.join(name);
    ensure!(
        selected[field] == json!(artifact) && regular(&artifact)?.is_file(),
        "invalid fit output"
    );
    let digest = selected[format!("{field}_sha256")]
        .as_str()
        .context("missing artifact digest")?;
    let check = delivery::verify(&artifact, selected, digest, name)?;
    if glb {
        ensure!(proof["glb_sha256"] == digest, "invalid GLB digest");
    } else {
        let packet = check["packet_sha256"]
            .as_str()
            .context("missing packet digest")?;
        ensure!(
            proof["studio_key"] == format!("model/1-{packet}"),
            "invalid module digest"
        );
    }
    Ok(())
}
