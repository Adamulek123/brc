//! Whole-file identity and structural verification are separate checks.
//! Operates on a trusted, stationary local workspace. No searches by default.
use super::*;
use std::collections::BTreeSet;
use std::io::ErrorKind;

#[derive(clap::Args, serde::Serialize)]
pub(crate) struct Options {
    /// JSON object keyed by SKU, each value containing path and sha256.
    manifest: PathBuf,
    /// Search only these directories recursively instead of auditing listed paths.
    #[arg(long)]
    search: Vec<PathBuf>,
    /// Copy approved modules as SKU.rbxmx. Never replace existing files.
    #[arg(long, requires = "search")]
    stage: Option<PathBuf>,
    /// Omit this SKU (repeatable).
    #[arg(long)]
    exclude: Vec<String>,
    /// Reject this whole-file SHA-256 under all names (repeatable).
    #[arg(long)]
    revoke: Vec<String>,
    /// Keep only the first SKU per digest in lexical order.
    #[arg(long)]
    deduplicate: bool,
    #[arg(long)]
    packet_bytes: Option<u64>,
    #[arg(long)]
    module_bytes: Option<u64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Entry {
    path: PathBuf,
    sha256: String,
}

fn normalize(value: &str) -> Result<String> {
    ensure!(
        value.len() == 64 && value.bytes().all(|b| b.is_ascii_hexdigit()),
        "expected SHA-256"
    );
    Ok(value.to_ascii_lowercase())
}

fn relative(p: &Path) -> Result<()> {
    ensure!(
        !p.as_os_str().is_empty()
            && !p.to_string_lossy().contains(':')
            && p.components()
                .all(|c| matches!(c, Component::Normal(_) | Component::CurDir)),
        "expected relative path without traversal"
    );
    Ok(())
}

fn inspect(root: &Path, p: &Path, expected: &str) -> Result<Value> {
    let target = p.canonicalize()?;
    ensure!(
        target.starts_with(root) && target.is_file(),
        "expected regular file within workspace"
    );
    let check = match verify::check(&target, Some(expected.into())) {
        Ok(value) => value,
        Err(e) if e.downcast_ref::<std::io::Error>().is_some() => return Err(e),
        Err(e) => return Ok(json!({"status":"corrupt","error":format!("{e:#}")})),
    };
    Ok(
        json!({"status":if check["gate_passed"]==true {"ok"}else{"swapped"},
        "sha256":check["module_sha256"],"module_bytes":check["module_bytes"],
        "packet_bytes":check["packet_bytes"],"packet_sha256":check["packet_sha256"]}),
    )
}

fn audit(root: &Path, path: &Path, expected: &str) -> Value {
    match inspect(root, path, expected) {
        Ok(v) => v,
        Err(e)
            if e.downcast_ref::<std::io::Error>()
                .is_some_and(|e| e.kind() == ErrorKind::NotFound) =>
        {
            json!({"status":"missing"})
        }
        Err(e) => json!({"status":"inaccessible","error":format!("{e:#}")}),
    }
}

// Reject redirects even when they point to another directory inside the
// workspace. Permission failures invalidate a search, rather than hiding files.
fn index(
    root: &Path,
    dirs: &[PathBuf],
    wanted: &BTreeSet<String>,
) -> Result<BTreeMap<String, PathBuf>> {
    let mut pending = Vec::new();
    for dir in dirs {
        relative(dir)?;
        let target = root.join(dir);
        ensure!(
            target.canonicalize()? == target && target.is_dir(),
            "expected real search directory"
        );
        pending.push(target);
    }
    let mut found = BTreeMap::new();
    let mut seen = BTreeSet::new();
    let mut count = 0;
    while let Some(dir) = pending.pop() {
        if !seen.insert(dir.clone()) {
            continue;
        }
        for item in fs::read_dir(dir)? {
            count += 1;
            ensure!(count <= 10000, "search exceeds 10000 entries");
            let item = item?;
            let file = item.path();
            let kind = item.file_type()?;
            if kind.is_symlink() || file.canonicalize()? != file {
                continue;
            }
            if kind.is_dir() {
                pending.push(file);
            } else if kind.is_file()
                && file
                    .extension()
                    .is_some_and(|e| e.eq_ignore_ascii_case("rbxmx"))
                && item.metadata()?.len() <= 128 << 20
            {
                let key = hash(&read(&file, 128 << 20)?);
                if wanted.contains(&key) {
                    found.entry(key).or_insert(file);
                }
            }
        }
    }
    Ok(found)
}

fn stage(root: &Path, dest: &Path, source: &Path, key: &str) -> Result<&'static str> {
    use std::io::Write;
    let mut out = match fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(dest)
    {
        Ok(f) => f,
        Err(e) if e.kind() == ErrorKind::AlreadyExists => {
            ensure!(
                dest.canonicalize()? == dest && inspect(root, dest, key)?["status"] == "ok",
                "existing destination does not match"
            );
            return Ok("verified_existing");
        }
        Err(e) => return Err(e.into()),
    };
    let copy = (|| -> Result<()> {
        std::io::copy(&mut fs::File::open(source)?.take((128 << 20) + 1), &mut out)?;
        out.flush()?;
        drop(out);
        ensure!(
            inspect(root, dest, key)?["status"] == "ok",
            "copy failed verification"
        );
        Ok(())
    })();
    if let Err(e) = copy {
        fs::remove_file(dest)?;
        return Err(e);
    }
    Ok("copied")
}

impl Options {
    pub(crate) fn run(self) -> Result<Value> {
        let root = std::env::current_dir()?.canonicalize()?;
        let mut entries: BTreeMap<String, Entry> =
            serde_json::from_value(crate::ops::parse(&read(&self.manifest, 1 << 20)?)?)?;
        ensure!(
            (1..=1024).contains(&entries.len()),
            "expected 1..1024 entries"
        );
        let mut names = BTreeSet::new();
        for (sku, row) in &mut entries {
            ensure!(
                crate::safe(sku) && names.insert(sku.to_ascii_lowercase()),
                "unsafe or duplicate SKU: {sku}"
            );
            relative(&row.path)?;
            ensure!(
                row.path
                    .extension()
                    .is_some_and(|e| e.eq_ignore_ascii_case("rbxmx")),
                "expected .rbxmx"
            );
            row.sha256 = normalize(&row.sha256)?;
        }
        ensure!(
            self.exclude.iter().all(|s| entries.contains_key(s)),
            "unknown excluded SKU"
        );
        let revoked = self
            .revoke
            .iter()
            .map(|s| normalize(s))
            .collect::<Result<BTreeSet<_>>>()?;
        let wanted = entries.values().map(|v| v.sha256.clone()).collect();
        let found = index(&root, &self.search, &wanted)?;
        let stage_dir = if let Some(dir) = self.stage {
            relative(&dir)?;
            let target = root.join(dir);
            ensure!(
                target.parent() == Some(&root),
                "use a top-level staging directory"
            );
            if !target.try_exists()? {
                fs::create_dir(&target)?;
            }
            ensure!(
                target.canonicalize()? == target && target.is_dir(),
                "expected real staging directory"
            );
            Some(target)
        } else {
            None
        };
        let mut used = BTreeSet::new();
        let mut rows = json!({});
        let mut verdicts = json!({});
        let mut passed = true;
        for (sku, entry) in entries {
            let key = entry.sha256;
            let source = if self.search.is_empty() {
                Some(root.join(entry.path))
            } else {
                found.get(&key).cloned()
            };
            let mut row = if self.exclude.contains(&sku) {
                json!({"status":"excluded"})
            } else if revoked.contains(&key) {
                json!({"status":"revoked"})
            } else if self.deduplicate && used.contains(&key) {
                json!({"status":"duplicate"})
            } else if let Some(path) = source {
                let mut row = audit(&root, &path, &key);
                row["source"] = json!(path.strip_prefix(&root)?);
                if row["status"] == "ok" {
                    for (field, cap) in [
                        ("packet_bytes", self.packet_bytes),
                        ("module_bytes", self.module_bytes),
                    ] {
                        if let Some(limit) = cap
                            && let Some(n) = row[field].as_u64()
                            && n > limit
                        {
                            row["status"] = json!("over_budget");
                            row["excess"][field] = json!(n - limit);
                        }
                    }
                }
                if row["status"] == "ok"
                    && let Some(dir) = &stage_dir
                {
                    match stage(&root, &dir.join(format!("{sku}.rbxmx")), &path, &key) {
                        Ok(action) => row["stage"] = json!(action),
                        Err(e) => {
                            row["status"] = json!("stage_failed");
                            row["error"] = json!(format!("{e:#}"));
                        }
                    }
                }
                row
            } else {
                json!({"status":"missing"})
            };
            if row["status"] == "ok" {
                used.insert(key.clone());
            }
            row["expected_sha256"] = json!(key);
            passed &= matches!(
                row["status"].as_str(),
                Some("ok" | "excluded" | "duplicate" | "revoked")
            );
            verdicts[&sku] = row["status"].clone();
            rows[&sku] = row;
        }
        Ok(json!({"op":"handoff","gate_passed":passed,"verdicts":verdicts,"items":rows}))
    }
}
