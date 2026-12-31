//! Local project commands. Studio handoffs are data only.
use super::{delivery, parse, project};
use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    io::{Read, Write},
    path::{Component, Path, PathBuf},
};

mod audit;
mod sync;
mod watch;

pub(super) use audit::{Audit, Bindings};
pub(super) use sync::Sync;
pub(crate) use watch::RECONCILE_SECONDS;
pub(super) use watch::Watch;

fn local(path: &Path) -> Result<()> {
    ensure!(
        path.to_str()
            .is_some_and(|s| !s.is_empty() && !s.contains(':') && !s.chars().any(char::is_control))
            && path.components().all(|c| match c {
                Component::Normal(name) => !name.to_string_lossy().ends_with([' ', '.']),
                Component::CurDir => true,
                _ => false,
            }),
        "expected a relative project path without traversal: {}",
        path.display()
    );
    Ok(())
}

fn destination(path: &Path) -> Result<PathBuf> {
    local(path)?;
    let parent = path.parent().context("missing parent")?;
    project::check_path(parent)?;
    let root = std::env::current_dir()?.canonicalize()?;
    let parent = root.join(parent).canonicalize()?;
    let dest = parent.join(path.file_name().context("missing directory name")?);
    ensure!(
        parent.is_dir()
            && dest.starts_with(&root)
            && !dest
                .strip_prefix(&root)?
                .components()
                .next()
                .is_some_and(|c| ["runs", ".git"]
                    .iter()
                    .any(|name| c.as_os_str().eq_ignore_ascii_case(name))),
        "choose a project directory outside runs and .git"
    );
    Ok(dest)
}

fn read_json(path: &Path) -> Result<Value> {
    read_json_mib(path, 1)
}

fn read_json_mib(path: &Path, mib: usize) -> Result<Value> {
    checked_json(path, mib, None)
}

fn checked_json(path: &Path, mib: usize, expected: Option<&str>) -> Result<Value> {
    local(path)?;
    project::check_path(path)?;
    ensure!(path.is_file(), "expected file: {}", path.display());
    let mut bytes = vec![];
    fs::File::open(path)?
        .take((mib << 20) as u64 + 1)
        .read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= mib << 20, "JSON exceeds {mib} MiB");
    ensure!(
        expected.is_none_or(|sha| sha == crate::hash(&bytes)),
        "input changed while reading {}",
        path.display()
    );
    parse(bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&bytes))
        .with_context(|| format!("parse {}", path.display()))
}

fn write_json(path: &Path, value: &Value) -> Result<()> {
    let bytes = serde_json::to_vec(value)?;
    ensure!(bytes.len() <= 1 << 20, "JSON exceeds 1 MiB");
    let mut file = fs::File::create_new(path)?;
    file.write_all(&bytes)?;
    file.flush()?;
    Ok(())
}

fn hex(s: &str, len: usize) -> bool {
    s.len() == len
        && s.bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

fn valid_id(id: &str) -> bool {
    id.rsplit_once('_')
        .is_some_and(|(stem, suffix)| stem.len() <= 48 && crate::safe(stem) && hex(suffix, 12))
}
