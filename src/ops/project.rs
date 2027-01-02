//! Independent assets for a directory, with a shared deployment budget.
pub(super) mod cache;
mod groups;
pub(super) mod review;

use super::{Budget, Job, parse, read};
use crate::{
    automation::glb,
    fit, hash, mcp,
    pack::{self, Costs},
    scene,
};
use anyhow::{Context, Result, ensure};
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    fs,
    path::{Component, Path, PathBuf},
    time::Instant,
};

const MAX_MODELS: usize = 64;
const MAX_ENTRIES: usize = 10_000;
pub(super) type Groups = BTreeMap<String, Costs>;
pub(super) use groups::{grouped_path, scan_groups, validate_groups};

pub(super) fn capabilities() -> Value {
    let mut format = fit::format_schema(super::OPTIMIZE_FORMAT);
    format["description"] = json!(
        "glb requires static export for every model. auto prefers GLB per model and reports fit.format_reason for module fallbacks. Blender scenes require manual review."
    );
    json!({"models":["glb"],"manual_review":["blend"],"recursive":true,
        "cli":{"default_delivery":"plain scored optimize DIR chooses the first unused Import1, Import2, ...",
            "folder_review":"folder_review.html for plain scored CLI or positional --json with --out"},
        "format":format,
        "groups":{"policy":"brc.json groups keyed by exact child name","max_groups":groups::MAX_GROUPS,
            "max_models_per_group":MAX_MODELS,"conflicts":["fast","combined"],
            "against":"previous handoff.json with grouped out"},
        "cache_dir":{"path":"project-relative directory outside input, runs and out",
            "requires":"scored optimize DIR","evidence":"retain runs","plan":"no lookups or writes"},
        "max_glb_bytes":256 << 20,"max_json_bytes":8 << 20,"max_external_images":256,"max_external_bytes":256 << 20,
        "max_models":MAX_MODELS,"max_entries":MAX_ENTRIES,"concurrent_fits":1,"max_rounds":2,
        "combined":{"default":"one resolved profile across all paths","file":"JSON",
            "required":["triangles","texture_bytes","packet_bytes","parts"],
            "weights":"optional map of relative/path.glb to 1..100"},
        "accounting":"sum per path including reused outputs, using equivalent packet bytes for GLBs","conflicts":["reference"]})
}

// Walk prefixes in order. Even an in-tree link is ambiguous for relative images.
pub(super) fn regular(path: &Path) -> Result<fs::Metadata> {
    let meta = path.symlink_metadata()?;
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        ensure!(
            meta.file_attributes() & 0x400 == 0,
            "reparse point: {}",
            path.display()
        );
    }
    ensure!(
        meta.is_dir() || meta.is_file(),
        "link or special file: {}",
        path.display()
    );
    Ok(meta)
}

pub(super) fn check_path(path: &Path) -> Result<()> {
    for parent in path.ancestors().collect::<Vec<_>>().into_iter().rev() {
        if matches!(parent.components().next_back(), Some(Component::Normal(_))) {
            regular(parent).with_context(|| format!("check {}", parent.display()))?;
        }
        ensure!(
            !matches!(parent.components().next_back(), Some(Component::ParentDir)),
            "parent traversal in {}",
            path.display()
        );
    }
    Ok(())
}

pub(super) fn discover(root: &Path) -> Result<BTreeMap<String, PathBuf>> {
    scan(root, |_, _| Ok(()))
}

pub(super) fn scan(
    root: &Path,
    visit: impl FnMut(&Path, &fs::Metadata) -> Result<()>,
) -> Result<BTreeMap<String, PathBuf>> {
    scan_counted(root, &mut 0, false, visit)
}

fn scan_counted(
    root: &Path,
    count: &mut usize,
    grouped: bool,
    mut visit: impl FnMut(&Path, &fs::Metadata) -> Result<()>,
) -> Result<BTreeMap<String, PathBuf>> {
    check_path(root)?;
    let mut pending = vec![root.to_owned()];
    let mut models = BTreeMap::new();
    while let Some(dir) = pending.pop() {
        for item in fs::read_dir(&dir)? {
            *count += 1;
            ensure!(
                *count <= MAX_ENTRIES,
                "directory exceeds {MAX_ENTRIES} entries"
            );
            let path = item?.path();
            let meta = regular(&path)?;
            if meta.is_file() {
                visit(&path, &meta)?;
            }
            if meta.is_dir() {
                let name = path.file_name().unwrap();
                let excluded = [".git", "runs"].iter().any(|&dir| {
                    if cfg!(windows) {
                        name.eq_ignore_ascii_case(dir)
                    } else {
                        name == dir
                    }
                });
                ensure!(
                    !grouped || !excluded,
                    "reserved directory in group: {}",
                    path.display()
                );
                if !excluded {
                    pending.push(path);
                }
            } else if path
                .extension()
                .is_some_and(|x| x.eq_ignore_ascii_case("glb") || x.eq_ignore_ascii_case("blend"))
            {
                let name = path
                    .strip_prefix(root)?
                    .to_str()
                    .context("expected UTF-8 model path")?
                    .replace(std::path::MAIN_SEPARATOR, "/");
                models.insert(name, path);
                ensure!(
                    models.len() <= MAX_MODELS,
                    "directory exceeds {MAX_MODELS} models"
                );
            }
        }
    }
    ensure!(
        !models.is_empty(),
        "expected .glb or .blend models in directory"
    );
    Ok(models)
}

pub(super) fn checked_identity(path: &Path, row: &mut Value) -> Result<Option<String>> {
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| identify(path, row)))
        .map_err(|_| anyhow::anyhow!("invalid GLB structure"))?
}

fn identify(path: &Path, row: &mut Value) -> Result<Option<String>> {
    if path
        .extension()
        .is_some_and(|x| x.eq_ignore_ascii_case("blend"))
    {
        row["next"] = json!("Evaluate this trusted Blender scene individually.");
        return Ok(None);
    }
    ensure!(path.metadata()?.len() <= 256 << 20, "GLB exceeds 256 MiB");
    let bytes = fs::read(path)?;
    let container = gltf::binary::Glb::from_slice(&bytes)?;
    ensure!(container.json.len() <= 8 << 20, "JSON chunk exceeds 8 MiB");
    let doc = gltf::Document::from_json(gltf::json::deserialize::from_slice(&container.json)?)?;
    ensure!(
        container.bin.is_some()
            && doc.buffers().len() == 1
            && doc
                .buffers()
                .all(|b| matches!(b.source(), gltf::buffer::Source::Bin)),
        "expected one embedded GLB buffer"
    );
    let digest = hash(&bytes);
    row["source_sha256"] = json!(digest);
    let mut images = BTreeMap::new();
    let mut image_bytes = 0;
    // Image::source unwraps missing fields even after document validation.
    for image in &doc.as_json().images {
        if image.buffer_view.is_some() {
            ensure!(
                image.mime_type.is_some(),
                "invalid GLB structure: missing image MIME type"
            );
        } else {
            let uri = image
                .uri
                .as_deref()
                .context("invalid GLB structure: missing image URI")?;
            ensure!(glb::valid_image_uri(uri), "unsafe external image {uri:?}");
            if !images.contains_key(uri) {
                let file = path.parent().context("missing GLB directory")?.join(uri);
                check_path(&file)?;
                ensure!(
                    file.is_file() && file.metadata()?.len() <= 64 << 20,
                    "invalid or oversized image {uri}"
                );
                image_bytes += file.metadata()?.len();
                ensure!(
                    image_bytes <= 256 << 20 && images.len() < 256,
                    "external images exceed 256 MiB or 256 files"
                );
                images.insert(uri, scene::digest_file(&file)?);
            }
        }
    }
    row["external_images"] = json!(images);
    if doc.animations().len() > 0
        || doc.skins().len() > 0
        || doc
            .meshes()
            .any(|m| m.primitives().any(|p| p.morph_targets().len() > 0))
    {
        row["next"] = json!("Evaluate animation, skin or morph targets separately in Blender.");
        return Ok(None);
    }
    Ok(Some(hash(&serde_json::to_vec(&(digest, images))?)))
}

fn measured(row: &Value) -> Result<Costs> {
    let actual = &row["fit"]["selected"]["actual"];
    Ok(Costs {
        triangles: actual["triangles"].as_u64().context("missing triangles")?,
        parts: actual["mesh_parts"].as_u64().context("missing parts")?,
        texture_bytes: actual["texture_rgba_bytes"]
            .as_u64()
            .context("missing texture cost")?,
        packet_bytes: actual["packet_bytes"]
            .as_u64()
            .context("missing packet cost")?,
    })
}

fn total(costs: &[Costs]) -> Costs {
    // At most 64 measured assets, each bounded by the mobile transport.
    Costs {
        triangles: costs.iter().map(|c| c.triangles).sum(),
        parts: costs.iter().map(|c| c.parts).sum(),
        texture_bytes: costs.iter().map(|c| c.texture_bytes).sum(),
        packet_bytes: costs.iter().map(|c| c.packet_bytes).sum(),
    }
}

// Full RGBA maps share the selected atlas side. Constant maps cost one pixel
// each. Estimate the same channels at the smallest fit tier. The second fit
// still measures them because resampling can change which maps are constant.
fn texture_floor(bytes: u64, side: u64) -> u64 {
    if !matches!(side, 32 | 64 | 128 | 256) {
        return 0;
    }
    let full = 4 * side * side;
    (bytes / full) * (4 * 32 * 32) + bytes % full
}

fn allocate(
    cap: Costs,
    limits: Budget,
    demand: &[Costs],
    weights: &[u64],
    atlas_sizes: Option<&[u64]>,
) -> Vec<Budget> {
    let minimum: Vec<_> = demand
        .iter()
        .enumerate()
        .map(|(i, d)| Costs {
            triangles: d.triangles.min(16),
            parts: d.parts.min(1),
            texture_bytes: atlas_sizes.map_or(0, |sizes| texture_floor(d.texture_bytes, sizes[i])),
            packet_bytes: 0,
        })
        .collect();
    let share = |cap, max, get: fn(&Costs) -> u64| {
        let needs: Vec<_> = demand.iter().map(get).collect();
        if needs.iter().sum::<u64>() <= cap {
            return vec![max; needs.len()];
        }
        let minimum: Vec<_> = minimum.iter().map(get).collect();
        pack::allocate_reserved(cap, &needs, weights, &minimum)
    };
    let triangles = share(cap.triangles, limits.triangles.into(), |c| c.triangles);
    let parts = share(cap.parts, limits.parts, |c| c.parts);
    let textures = share(cap.texture_bytes, limits.texture_bytes, |c| c.texture_bytes);
    let packets = share(cap.packet_bytes, limits.packet_bytes, |c| c.packet_bytes);
    demand
        .iter()
        .enumerate()
        .map(|(i, d)| {
            // A tiny measured mesh can cost less than the minimum request.
            // Leave passing fits alone. Recheck all totals after any change.
            let mut b = limits;
            if triangles[i] < d.triangles {
                b.triangles = triangles[i].max(16) as u32;
            }
            if parts[i] < d.parts {
                b.parts = parts[i];
            }
            if textures[i] < d.texture_bytes {
                b.texture_bytes = textures[i];
            }
            if packets[i] < d.packet_bytes {
                b.packet_bytes = packets[i];
            }
            b
        })
        .collect()
}

pub(super) fn run(
    job: &Job,
    limits: Budget,
    mut policy: Value,
    groups: &Groups,
    review: Option<&mut review::Gallery>,
) -> Result<Value> {
    let start = Instant::now();
    ensure!(job.reference.is_none(), "reference requires a single model");
    ensure!(
        (16..=16000).contains(&limits.triangles),
        "triangles must be in 16..16000"
    );
    mcp::outputs(&std::env::current_dir()?.canonicalize()?)?;
    if job.groups {
        return groups::run(job, limits, policy, groups, review);
    }
    let models = discover(&job.input)?;
    let mut priorities: BTreeMap<String, u64> = BTreeMap::new();
    let combined: Costs = if let Some(path) = &job.combined {
        check_path(path)?;
        let bytes = read(path)?;
        let mut raw = parse(&bytes)?;
        if let Some(value) = raw
            .as_object_mut()
            .context("expected combined limits object")?
            .remove("weights")
        {
            priorities = serde_json::from_value(value)?;
            for (name, weight) in &priorities {
                ensure!(
                    models.contains_key(name) && (1..=100).contains(weight),
                    "expected discovered path and weight 1..100: {name}"
                );
            }
        }
        policy["combined"] = json!({"file":path,"sha256":hash(&bytes)});
        serde_json::from_value(raw)?
    } else {
        serde_json::from_value(serde_json::to_value(limits)?)?
    };
    let mut disk = cache::Cache::open(job, &policy, limits)?;
    let mut report = fit_folder(
        job,
        limits,
        &models,
        combined,
        &priorities,
        &mut disk,
        review,
    )?;
    report["policy"] = policy;
    if let Some(disk) = disk {
        report["cache"] = disk.summary();
    }
    report["ms"] = json!((!job.plan).then(|| start.elapsed().as_millis()));
    Ok(report)
}

fn fit_folder(
    job: &Job,
    limits: Budget,
    models: &BTreeMap<String, PathBuf>,
    combined: Costs,
    priorities: &BTreeMap<String, u64>,
    disk: &mut Option<cache::Cache>,
    mut review: Option<&mut review::Gallery>,
) -> Result<Value> {
    let weights: Vec<_> = models
        .keys()
        .map(|name| priorities.get(name).copied().unwrap_or(1))
        .collect();
    let mut budgets = vec![limits; models.len()];
    let mut rows = vec![Value::Null; models.len()];
    let mut rounds = Vec::new();
    let mut sources: BTreeMap<String, String> = BTreeMap::new();
    let mut actual = None;
    let mut passed = None;
    let mut calls = 0;
    for round in 0..2 {
        let mut cache: BTreeMap<(String, Budget), usize> = BTreeMap::new();
        for (i, (name, path)) in models.iter().enumerate() {
            let budget = budgets[i];
            if round > 0 && budget == limits {
                continue;
            }
            let mut row = json!({"path":name,"input":path,"weight":weights[i],"limits":budget});
            let mut attempt = || -> Result<&'static str> {
                let Some(key) = checked_identity(path, &mut row)? else {
                    return Ok("manual_review");
                };
                let first = sources.entry(key.clone()).or_insert_with(|| name.clone());
                if first.as_str() != name {
                    row["duplicate_of"] = json!(first);
                }
                if let Some(&j) = cache.get(&(key.clone(), budget)) {
                    if disk.is_some() {
                        row["cache"] = json!("reused");
                    }
                    row["reused_from"] = rows[j]["path"].clone();
                    row["fit"] = rows[j]["fit"].clone();
                    let fit = &mut row["fit"];
                    // Keep the shared artifact and evidence paths. Only the original
                    // fit was timed, and any retry must use this row's own input.
                    fit["input"] = json!(path);
                    if let Some(input) = fit.pointer_mut("/recovery/retry/fit/input") {
                        *input = json!(path);
                    }
                    fit["ms"] = Value::Null;
                    if let Some(ms) = fit.pointer_mut("/recovery/ms") {
                        *ms = Value::Null;
                    }
                } else {
                    let mut build = || {
                        if !job.groups || !job.plan {
                            calls += 1;
                        }
                        match review.as_deref_mut() {
                            Some(gallery) => gallery.capture(|| job.fit(path, budget)),
                            None => job.fit(path, budget),
                        }
                    };
                    row["fit"] = match disk {
                        Some(disk) => disk.fit(&key, budget, &mut row, build)?,
                        None => build()?,
                    };
                    if job.plan {
                        mcp::summarize_plan(&mut row["fit"], false)?;
                        return Ok("planned");
                    }
                    // A probe may fail even after finding a passing alternative.
                    if row["fit"]["recovery"].get("probe_error").is_none() {
                        cache.insert((key, budget), i);
                    }
                }
                if row["fit"]["selected"].is_null() {
                    return Ok("failed");
                }
                row["decision"] = mcp::build_decision(&row["fit"]);
                Ok(if job.fast { "draft" } else { "ready" })
            };
            let status = match attempt() {
                Ok(status) => status,
                Err(e) => {
                    row["error"] = json!(format!("{e:#}"));
                    "failed"
                }
            };
            row["status"] = json!(status);
            if round > 0 {
                row["initial"] = rows[i]["fit"]["selected"].take();
                if disk.is_some() {
                    row["initial_cache"] = rows[i]["cache"].take();
                }
            }
            rows[i] = row;
        }
        if job.plan || rows.iter().any(|r| r["fit"]["selected"].is_null()) {
            break;
        }
        let demand = rows.iter().map(measured).collect::<Result<Vec<_>>>()?;
        let used = total(&demand);
        let violations = used.violations(combined);
        actual = Some(used);
        passed = Some(violations.is_empty());
        rounds.push(json!({"actual":actual,"violations":violations}));
        if round > 0
            || violations.is_empty()
            || combined.parts < models.len() as u64
            || combined.triangles < models.len() as u64
        {
            break;
        }
        // Preserve the caller's weighted split when priorities are explicit.
        let atlas_sizes = priorities.is_empty().then(|| {
            rows.iter()
                .map(|r| {
                    r["fit"]["selected"]["atlas_size"]
                        .as_u64()
                        .unwrap_or_default()
                })
                .collect::<Vec<_>>()
        });
        budgets = allocate(combined, limits, &demand, &weights, atlas_sizes.as_deref());
        if budgets.iter().all(|&b| b == limits) {
            break;
        }
        actual = None;
        passed = None;
    }
    let count = |s: &str| rows.iter().filter(|r| r["status"] == s).count();
    let failed = count("failed");
    let manual = count("manual_review");
    let complete = failed + manual == 0;
    let exit = if rows.iter().any(|r| r.get("error").is_some()) {
        2
    } else if !complete || passed == Some(false) {
        1
    } else {
        0
    };
    let status = if exit != 0 {
        "blocked"
    } else if job.plan {
        "planned"
    } else if job.fast {
        "draft"
    } else {
        "ready"
    };
    let gate = if job.plan || job.fast {
        None
    } else if rows.iter().any(|r| r["fit"]["gate_passed"] == false) {
        Some(false)
    } else {
        complete.then_some(true)
    };
    let resources = passed.or_else(|| {
        rows.iter()
            .any(|r| r["fit"]["resource_passed"] == false)
            .then_some(false)
    });
    let mut report = json!({"project":true,"project_exit":exit,"status":status,"input":job.input,
        "requested_format":job.format,
        "limits":limits,"combined":combined,"actual":actual,"rounds":rounds,"fit_calls":calls,
        "minimum_parts":models.len(),"part_blocker":combined.parts < models.len() as u64,"plan":job.plan.then(capabilities),"resource_passed":resources,"gate_passed":gate,
        "summary":{"ready":count("ready"),"draft":count("draft"),"planned":count("planned"),"failed":failed,"manual_review":manual}});
    if exit != 0 {
        report["diagnosis"] = crate::diagnosis::blocked(&rows, actual, combined);
    }
    report["assets"] = Value::Array(rows);
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mixed_maps_can_share_the_smallest_atlas_tier() {
        let limits = Budget {
            triangles: 6000,
            parts: 24,
            texture_bytes: 1_310_720,
            packet_bytes: 3_200_000,
        };
        let cheap = Costs {
            triangles: 1,
            parts: 1,
            texture_bytes: 4 * 256 * 256 + 12,
            packet_bytes: 350_175,
        };
        let complex = Costs {
            texture_bytes: 2 * 4 * 256 * 256 + 8,
            packet_bytes: 699_697,
            ..cheap
        };
        let demand = [cheap, complex];
        let split = |texture_bytes, weights: &[u64], sizes: Option<&[u64]>| {
            let cap = Costs {
                texture_bytes,
                ..total(&demand)
            };
            allocate(cap, limits, &demand, weights, sizes)
                .into_iter()
                .map(|b| b.texture_bytes)
                .collect::<Vec<_>>()
        };
        let sizes = Some([256, 256].as_slice());
        // Equal shares of 6,154 strand 2,046 bytes on the one-map asset.
        assert_eq!(split(12_308, &[1, 1], sizes), [4_108, 8_200]);
        assert_eq!(split(12_307, &[1, 1], sizes), [6_153, 6_154]);
        assert_eq!(split(20_000, &[1, 1], sizes), [10_000, 10_000]);
        assert_eq!(split(12_308, &[3, 1], None), [9_231, 3_077]);
    }

    #[test]
    fn texture_floor_preserves_constants_and_handles_missing_sizes() {
        assert_eq!(texture_floor(16, 256), 16);
        assert_eq!(texture_floor(3 * 4 * 64 * 64 + 4, 64), 12_292);
        assert_eq!(texture_floor(8200, 32), 8200);
        assert_eq!(texture_floor(8200, 0), 0);
    }
}
