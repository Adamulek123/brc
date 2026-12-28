//! Whole-file identity and structural verification are separate checks.
//! Operates on a trusted, stationary local workspace. No searches by default.
use super::*;
use std::collections::BTreeSet;
use std::io::ErrorKind;

#[derive(clap::Args, serde::Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Options {
    /// JSON object keyed by SKU, each value containing path and sha256.
    manifest: PathBuf,
    /// Save just the SKU verdicts to a fresh JSON file, even on a partial audit.
    #[arg(long, conflicts_with = "stage")]
    verdicts_out: Option<PathBuf>,
    /// Search only these directories recursively instead of auditing listed paths.
    #[arg(long)]
    #[serde(default)]
    search: Vec<PathBuf>,
    /// Copy approved modules as SKU.rbxmx. Never replace existing files.
    #[arg(long, requires = "search")]
    stage: Option<PathBuf>,
    /// Omit this SKU (repeatable).
    #[arg(long)]
    #[serde(default)]
    exclude: Vec<String>,
    /// Reject this whole-file SHA-256 under all names (repeatable).
    #[arg(long)]
    #[serde(default)]
    revoke: Vec<String>,
    /// Keep only the first SKU per digest in lexical order.
    #[arg(long)]
    #[serde(default)]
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

// Check the directory entry itself. A dangling link can become live when
// a later SKU is copied into the same shipment.
fn staged_entry_exists(dest: &Path) -> std::io::Result<bool> {
    match fs::symlink_metadata(dest) {
        Ok(_) => Ok(true),
        Err(e) if e.kind() == ErrorKind::NotFound => Ok(false),
        Err(e) => Err(e),
    }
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

pub(crate) fn schema() -> Value {
    let list = json!({"type":"array","items":{"type":"string","minLength":1}});
    let cap = json!({"type":"integer","minimum":0});
    json!({"type":"object","additionalProperties":false,"required":["manifest"],
    "properties":{
        "manifest":{"type":"string","description":"Relative JSON file keyed by SKU with path and sha256 for each module."},
        "verdicts_out":{"type":"string","description":"Optional new JSON file containing only the SKU verdicts. Cannot combine with stage."},
        "search":{"type":"array","minItems":1,"items":{"type":"string"},"description":"Only these approved folders, recursively. Omit to check exact listed paths."},
        "stage":{"type":"string","description":"Optional top-level destination for verified SKU.rbxmx copies. Requires search. Never replaces existing files."},
        "exclude":list,"revoke":{"type":"array","items":{"type":"string","pattern":"^[a-fA-F0-9]{64}$"},"description":"Recalled whole-file SHA-256 digests."},
        "deduplicate":{"type":"boolean"},"packet_bytes":cap,"module_bytes":cap
    }})
}

pub(crate) fn mcp(root: &Path, args: &Value) -> Result<Value> {
    let mut options: Options = serde_json::from_value(args.clone())?;
    ensure!(
        !args.as_object().unwrap().values().any(Value::is_null),
        "omit unused options"
    );
    ensure!(
        args.get("search").is_none() || !options.search.is_empty(),
        "search requires at least one directory"
    );
    options.manifest = path(Some(root), &options.manifest, "json", false)?;
    options.run()
}

impl Options {
    pub(crate) fn run(self) -> Result<Value> {
        let root = std::env::current_dir()?.canonicalize()?;
        ensure!(
            self.stage.is_none() || !self.search.is_empty(),
            "stage requires search"
        );
        ensure!(
            self.stage.is_none() || self.verdicts_out.is_none(),
            "stage conflicts with verdicts_out"
        );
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
        // Only listed paths are stationary throughout the loop. Key by the
        // original spelling so each variant gets its own containment check.
        let mut verified = BTreeMap::<std::ffi::OsString, Value>::new();
        for (sku, entry) in entries {
            let key = entry.sha256;
            let source = if self.search.is_empty() {
                Some(root.join(&entry.path))
            } else {
                found.get(&key).cloned()
            };
            let mut row = if revoked.contains(&key)
                && let Some(dir) = &stage_dir
                && staged_entry_exists(&dir.join(format!("{sku}.rbxmx")))?
            {
                json!({"status":"revoked_staged","error":"Remove the existing staged file for this revoked SKU before delivery"})
            } else if self.exclude.contains(&sku) {
                json!({"status":"excluded"})
            } else if revoked.contains(&key) {
                json!({"status":"revoked"})
            } else if self.deduplicate && used.contains(&key) {
                json!({"status":"duplicate"})
            } else if let Some(path) = source {
                let mut row = if !self.search.is_empty() {
                    // Staging may change the filesystem between SKUs.
                    audit(&root, &path, &key)
                } else if let Some(previous) = verified.get(entry.path.as_os_str()) {
                    let mut row = previous.clone();
                    if row["sha256"] != key {
                        row["status"] = json!("swapped");
                    }
                    row
                } else {
                    let row = audit(&root, &path, &key);
                    if row["status"] == "ok" {
                        verified.insert(entry.path.into_os_string(), row.clone());
                    }
                    row
                };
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
        let mut report =
            json!({"op":"handoff","gate_passed":passed,"verdicts":verdicts,"items":rows});
        if let Some(output) = self.verdicts_out {
            use std::io::Write;
            let file = path(Some(&root), &output, "json", true)?;
            let bytes = serde_json::to_vec_pretty(&report["verdicts"])?;
            let mut out = fs::OpenOptions::new()
                .create_new(true)
                .write(true)
                .open(&file)
                .with_context(|| format!("create new verdict file {}", output.display()))?;
            if let Err(e) = out.write_all(&bytes).and_then(|_| out.flush()) {
                drop(out);
                fs::remove_file(file)?;
                return Err(e.into());
            }
            report["verdicts_out"] = json!(output);
        }
        Ok(report)
    }
}

#[test]
fn revoked_destination_counts_even_before_its_link_target_exists() -> Result<()> {
    let dir = crate::reserve_run(&std::env::temp_dir(), line!() as u128)?;
    let dest = dir.join("revoked.rbxmx");
    assert!(!staged_entry_exists(&dest)?);
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink("later.rbxmx", &dest)?;
        assert!(staged_entry_exists(&dest)?);
        fs::remove_file(&dest)?;
    }
    fs::write(&dest, b"existing")?;
    assert!(staged_entry_exists(&dest)?);
    fs::remove_file(dest)?;
    fs::remove_dir(dir)?;
    Ok(())
}
