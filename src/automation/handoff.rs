//! Whole-file identity and structural verification are separate checks.
//! Operates on a trusted, stationary local workspace. No searches by default.
use super::*;
use std::collections::BTreeSet;
use std::io::ErrorKind;

#[derive(clap::Args, serde::Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Options {
    /// JSON object keyed by SKU, each value containing a .rbxmx or .glb path and sha256.
    manifest: PathBuf,
    /// Compare expected file hashes by SKU with a previous handoff manifest.
    #[arg(long)]
    against: Option<PathBuf>,
    /// Save just the SKU verdicts to a fresh JSON file, even on a partial audit.
    #[arg(long, conflicts_with = "stage")]
    verdicts_out: Option<PathBuf>,
    /// Search only these directories recursively instead of auditing listed paths.
    #[arg(long)]
    #[serde(default)]
    search: Vec<PathBuf>,
    /// Copy approved files as SKU.rbxmx or SKU.glb. Never replace existing files.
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
    /// Keep the first passing SKU per format and digest in lexical order.
    #[arg(long)]
    #[serde(default)]
    deduplicate: bool,
    /// Maximum encoded packet size for each module.
    #[arg(long)]
    packet_bytes: Option<u64>,
    /// Maximum whole-file size for each module.
    #[arg(long)]
    module_bytes: Option<u64>,
    /// Maximum whole-file size for each BRC GLB.
    #[arg(long)]
    glb_bytes: Option<u64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Entry {
    path: PathBuf,
    sha256: String,
}

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Format {
    Module,
    Glb,
}

impl Format {
    fn from_path(path: &Path) -> Option<Self> {
        let ext = path.extension()?;
        [Self::Module, Self::Glb]
            .into_iter()
            .find(|f| ext.eq_ignore_ascii_case(f.extension()))
    }

    fn extension(self) -> &'static str {
        match self {
            Self::Module => "rbxmx",
            Self::Glb => "glb",
        }
    }

    // Match the corresponding standalone verifier during search and copy.
    fn max_bytes(self) -> usize {
        match self {
            Self::Module => 128 << 20,
            Self::Glb => 256 << 20,
        }
    }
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

fn inspect(root: &Path, p: &Path, format: Format, expected: &str) -> Result<Value> {
    let target = p.canonicalize()?;
    ensure!(
        target.starts_with(root) && target.is_file(),
        "expected regular file within workspace"
    );
    // The manifest selects the verifier even when a listed path is a link.
    let verified = match format {
        Format::Module => verify::check(&target, Some(expected.into())),
        Format::Glb => verify::check_glb(&target, Some(expected.into())),
    };
    let check = match verified {
        Ok(value) => value,
        Err(e) if e.downcast_ref::<std::io::Error>().is_some() => return Err(e),
        Err(e) => return Ok(json!({"status":"corrupt","error":format!("{e:#}")})),
    };
    let status = if check["gate_passed"] == true {
        "ok"
    } else {
        "swapped"
    };
    Ok(match format {
        Format::Module => json!({"status":status,
            "sha256":check["module_sha256"],"module_bytes":check["module_bytes"],
            "packet_bytes":check["packet_bytes"],"packet_sha256":check["packet_sha256"]}),
        Format::Glb => json!({"status":status,
            "sha256":check["glb_sha256"],"glb_bytes":check["glb_bytes"],
            "triangles":check["triangles"],"mesh_parts":check["mesh_parts"]}),
    })
}

fn audit(root: &Path, path: &Path, format: Format, expected: &str) -> Value {
    match inspect(root, path, format, expected) {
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
    wanted: &BTreeMap<Format, BTreeSet<String>>,
) -> Result<BTreeMap<(Format, String), PathBuf>> {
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
                && let Some(format) = Format::from_path(&file)
                && let Some(digests) = wanted.get(&format)
                && item.metadata()?.len() <= format.max_bytes() as u64
            {
                let key = scene::digest_file(&file)?;
                if digests.contains(&key) {
                    ensure!(file.to_str().is_some(), "matched file path must be UTF-8");
                    found.entry((format, key)).or_insert(file);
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

// An excluded SKU can still have an older revision in a reused shipment.
// Check the bytes on disk against recalls without following redirects.
fn excluded_digest(dest: &Path, format: Format) -> Result<Option<String>> {
    let meta = match fs::symlink_metadata(dest) {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
        result => result?,
    };
    ensure!(
        meta.is_file() && dest.canonicalize()? == dest,
        "expected regular staged file"
    );
    ensure!(
        meta.len() <= format.max_bytes() as u64,
        "staged file exceeds handoff limit"
    );
    scene::digest_file(dest).map(Some)
}

fn verify_existing(root: &Path, dest: &Path, format: Format, key: &str) -> Result<()> {
    ensure!(
        dest.canonicalize()? == dest && inspect(root, dest, format, key)?["status"] == "ok",
        "existing destination does not match"
    );
    Ok(())
}

fn stage(
    root: &Path,
    dest: &Path,
    source: &Path,
    format: Format,
    key: &str,
) -> Result<&'static str> {
    use std::io::Write;
    let mut out = match fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(dest)
    {
        Ok(f) => f,
        Err(e) if e.kind() == ErrorKind::AlreadyExists => {
            verify_existing(root, dest, format, key)?;
            return Ok("verified_existing");
        }
        Err(e) => return Err(e.into()),
    };
    let copy = (|| -> Result<()> {
        std::io::copy(
            &mut fs::File::open(source)?.take(format.max_bytes() as u64 + 1),
            &mut out,
        )?;
        out.flush()?;
        drop(out);
        ensure!(
            inspect(root, dest, format, key)?["status"] == "ok",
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
    let cap = |description: &str| json!({"type":"integer","minimum":0,"description":description});
    json!({"type":"object","additionalProperties":false,"required":["manifest"],
    "properties":{
        "manifest":{"type":"string","description":"Relative JSON file keyed by SKU with path and whole-file sha256 for each BRC module (.rbxmx) or static GLB (.glb)."},
        "against":{"type":"string","description":"Previous relative JSON manifest. Compare expected format and SHA-256 per SKU without reading old assets."},
        "verdicts_out":{"type":"string","description":"Optional new JSON file containing only the SKU verdicts. Cannot combine with stage."},
        "search":{"type":"array","minItems":1,"items":{"type":"string"},"description":"Only these approved folders, recursively. Omit to check exact listed paths."},
        "stage":{"type":"string","description":"Optional top-level destination for verified SKU.rbxmx or SKU.glb copies. Requires search. Never replaces existing files."},
        "exclude":list,"revoke":{"type":"array","items":{"type":"string","pattern":"^[a-fA-F0-9]{64}$"},"description":"Recalled whole-file SHA-256 digests."},
        "deduplicate":{"type":"boolean","description":"Keep the first passing SKU per format and digest in lexical order."},
        "packet_bytes":cap("Maximum encoded packet size for each module."),
        "module_bytes":cap("Maximum whole-file size for each module."),
        "glb_bytes":cap("Maximum whole-file size for each BRC GLB.")
    }})
}

pub(crate) fn request(root: Option<&Path>, args: &Value) -> Result<Value> {
    let mut options: Options = serde_json::from_value(args.clone())?;
    ensure!(
        !args.as_object().unwrap().values().any(Value::is_null),
        "omit unused options"
    );
    ensure!(
        args.get("search").is_none() || !options.search.is_empty(),
        "search requires at least one directory"
    );
    options.manifest = path(root, &options.manifest, "json", false)?;
    if let Some(old) = &mut options.against {
        *old = path(root, old, "json", false)?;
    }
    options.run()
}

pub(crate) fn validate_skus<'a>(skus: impl Iterator<Item = &'a String>) -> Result<()> {
    let mut names = BTreeSet::new();
    for sku in skus {
        ensure!(
            crate::safe(sku) && names.insert(sku.to_ascii_lowercase()),
            "unsafe or duplicate SKU: {sku}"
        );
    }
    Ok(())
}

// Normalize both revisions before comparing them. Old files need not be present.
pub(crate) fn manifest(path: &Path) -> Result<BTreeMap<String, Entry>> {
    parse_manifest(&read(path, 1 << 20)?)
}

pub(crate) fn parse_manifest(bytes: &[u8]) -> Result<BTreeMap<String, Entry>> {
    ensure!(bytes.len() <= 1 << 20, "handoff manifest exceeds 1 MiB");
    let raw = crate::ops::parse(bytes)?;
    ensure!(
        raw.as_object()
            .is_some_and(|map| map.values().all(Value::is_object)),
        "expected an object mapping SKUs to path and sha256 objects"
    );
    let mut entries: BTreeMap<String, Entry> = serde_json::from_value(raw)?;
    ensure!(
        (1..=1024).contains(&entries.len()),
        "expected 1..1024 entries"
    );
    validate_skus(entries.keys())?;
    for row in entries.values_mut() {
        relative(&row.path)?;
        Format::from_path(&row.path).context("expected .rbxmx or .glb")?;
        row.sha256 = normalize(&row.sha256)?;
    }
    Ok(entries)
}

impl Entry {
    fn format(&self) -> Format {
        Format::from_path(&self.path).expect("manifest validates every extension")
    }
}

pub(crate) fn changes(old: &Path, current: &Path) -> Result<Value> {
    Ok(compare_manifests(manifest(old)?, &manifest(current)?))
}

pub(crate) fn compare_manifests(
    mut old: BTreeMap<String, Entry>,
    current: &BTreeMap<String, Entry>,
) -> Value {
    let (mut added, mut changed, mut unchanged) = (Vec::new(), Vec::new(), Vec::new());
    for (sku, entry) in current {
        match old.remove(sku) {
            None => added.push(sku),
            Some(prev) if prev.sha256 == entry.sha256 && prev.format() == entry.format() => {
                unchanged.push(sku)
            }
            Some(_) => changed.push(sku),
        }
    }
    json!({"added":added,"changed":changed,"unchanged":unchanged,"removed":old.into_keys().collect::<Vec<_>>()})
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
        let entries = manifest(&self.manifest)?;
        let changes = self
            .against
            .as_deref()
            .map(manifest)
            .transpose()?
            .map(|old| compare_manifests(old, &entries));
        ensure!(
            self.exclude.iter().all(|s| entries.contains_key(s)),
            "unknown excluded SKU"
        );
        let mut wanted = BTreeMap::<Format, BTreeSet<String>>::new();
        for row in entries.values() {
            wanted
                .entry(row.format())
                .or_default()
                .insert(row.sha256.clone());
        }
        let revoked = self
            .revoke
            .iter()
            .map(|s| normalize(s))
            .collect::<Result<BTreeSet<_>>>()?;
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
        for (sku, row) in entries {
            let format = row.format();
            let Entry {
                path: listed,
                sha256: key,
            } = row;
            // Renaming a file cannot satisfy or deduplicate a different format.
            // Revocation still applies to the whole digest under every name.
            let identity = (format, key.clone());
            let source = if self.search.is_empty() {
                Some(root.join(&listed))
            } else {
                found.get(&identity).cloned()
            };
            let dest = stage_dir
                .as_ref()
                .map(|dir| dir.join(format!("{sku}.{}", format.extension())));
            // Do not mix two revisions of the same SKU after a format switch.
            // Check even excluded or duplicate rows so stale files remain visible.
            let conflict = if let Some(dir) = &stage_dir {
                let other = match format {
                    Format::Glb => Format::Module,
                    Format::Module => Format::Glb,
                };
                staged_entry_exists(&dir.join(format!("{sku}.{}", other.extension())))?
            } else {
                false
            };
            let mut row = if revoked.contains(&key)
                && let Some(dest) = &dest
                && (conflict || staged_entry_exists(dest)?)
            {
                json!({"status":"revoked_staged","error":"Remove the existing staged file for this revoked SKU before delivery"})
            } else if conflict {
                json!({"status":"stage_failed","error":"A different format already exists for this SKU. Choose a new staging folder or review the old copy."})
            } else if self.exclude.contains(&sku) {
                if !revoked.is_empty()
                    && let Some(dest) = &dest
                {
                    match excluded_digest(dest, format) {
                        Ok(Some(digest)) if revoked.contains(&digest) => {
                            json!({"status":"revoked_staged","sha256":digest,"error":"Remove the recalled staged file before delivery"})
                        }
                        Err(e) => json!({"status":"stage_failed","error":format!("{e:#}")}),
                        _ => json!({"status":"excluded"}),
                    }
                } else {
                    json!({"status":"excluded"})
                }
            } else if revoked.contains(&key) {
                json!({"status":"revoked"})
            } else if self.deduplicate && used.contains(&identity) {
                // Skip creating aliases, but never silently accept an old staged copy.
                if let Some(dest) = &dest
                    && staged_entry_exists(dest)?
                    && let Err(e) = verify_existing(&root, dest, format, &key)
                {
                    json!({"status":"stage_failed","error":format!("{e:#}")})
                } else {
                    json!({"status":"duplicate"})
                }
            } else if let Some(path) = source {
                let mut row = if !self.search.is_empty() {
                    // Staging may change the filesystem between SKUs.
                    audit(&root, &path, format, &key)
                } else if let Some(previous) = verified.get(listed.as_os_str()) {
                    let mut row = previous.clone();
                    if row["sha256"] != key {
                        row["status"] = json!("swapped");
                    }
                    row
                } else {
                    let row = audit(&root, &path, format, &key);
                    if row["status"] == "ok" {
                        verified.insert(listed.into_os_string(), row.clone());
                    }
                    row
                };
                row["source"] = json!(path.strip_prefix(&root)?);
                if row["status"] == "ok" {
                    for (field, cap) in [
                        ("packet_bytes", self.packet_bytes),
                        ("module_bytes", self.module_bytes),
                        ("glb_bytes", self.glb_bytes),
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
                    && let Some(dest) = &dest
                {
                    match stage(&root, dest, &path, format, &key) {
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
                used.insert(identity);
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
        if let Some(changes) = changes {
            report["manifest_changes"] = changes;
        }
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

#[test]
fn failed_glb_recheck_removes_only_the_new_copy() -> Result<()> {
    let dir = crate::reserve_run(&std::env::temp_dir(), line!() as u128)?.canonicalize()?;
    let source = dir.join("source.glb");
    let dest = dir.join("shipment.glb");
    let bytes = b"invalid GLB";
    fs::write(&source, bytes)?;
    let error = stage(&dir, &dest, &source, Format::Glb, &hash(bytes)).unwrap_err();
    assert_eq!(error.to_string(), "copy failed verification");
    assert!(!staged_entry_exists(&dest)?);
    assert_eq!(fs::read(&source)?, bytes);
    fs::remove_file(source)?;
    fs::remove_dir(dir)?;
    Ok(())
}
