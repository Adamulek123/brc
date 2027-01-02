//! Weighted, request-local packing of static GLB fits. All limits apply to
//! the final packet or its placed instances, never to an average instance.
mod packet;
pub(crate) use packet::verify;
pub(crate) const PLAYER: &str = include_str!("../studio/Pack.luau");

use crate::{fit::Fit, hash, output_dir, safe, scene, studio};
use anyhow::{Context, Result, ensure};
pub(crate) use packet::Costs;
use packet::{Assembly, Group};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    fs,
    path::{Path, PathBuf},
    time::Instant,
};

const MAX_GROUPS: usize = 64;
const MAX_PLACEMENTS: usize = 1024;
// Keep generated modules within the verifier's 128 MiB transport bound,
// including XML wrappers, the embedded player and all chunk headers.
const PACKET_CAP: u64 = 120 << 20;
const PROFILE: Costs = Costs {
    triangles: 6000,
    parts: 6000,
    texture_bytes: 5 * 256 * 256 * 4,
    packet_bytes: PACKET_CAP,
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    assets: Vec<Entry>,
    #[serde(flatten)]
    limits: Costs,
    name: Option<String>,
    #[serde(default)]
    plan: bool,
    #[serde(default)]
    brief: bool,
    #[serde(default)]
    budget_only: bool,
    #[serde(default)]
    collision_boxes: bool,
    lod_distance: Option<f32>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Entry {
    input: PathBuf,
    #[serde(default = "one")]
    weight: u64,
    #[serde(default = "origin")]
    placements: Vec<Vec<f32>>,
}

fn one() -> u64 {
    1
}
fn origin() -> Vec<Vec<f32>> {
    vec![vec![0.; 3]]
}

pub(crate) fn schema() -> Value {
    let count = json!({"type":"integer","minimum":0});
    json!({"type":"object","additionalProperties":false,
        "required":["assets","triangles","texture_bytes","packet_bytes","parts"],
        "properties":{
            "triangles":count,"texture_bytes":count,"packet_bytes":count,"parts":count,
            "name":{"type":"string","pattern":"^[A-Za-z0-9_-]+$"},
            "budget_only":{"type":"boolean","default":false},
            "brief":{"type":"boolean","default":false},"plan":{"type":"boolean","default":false},
            "collision_boxes":{"type":"boolean","default":false},
            "lod_distance":{"type":"number","exclusiveMinimum":0,"maximum":1000000},
            "assets":{"type":"array","minItems":1,"maxItems":MAX_GROUPS,
                "items":{"type":"object","additionalProperties":false,"required":["input"],
                "properties":{
                    "input":{"type":"string","description":"Trusted static GLB under workspace root"},
                    "weight":{"type":"integer","minimum":1,"maximum":100,"default":1},
                    "placements":{"type":"array","minItems":1,"maxItems":MAX_PLACEMENTS,
                        "description":"[x,y,z] or [x,y,z,yawDegrees] in Roblox studs, at most 1024 placements total",
                        "items":{"type":"array","minItems":3,"maxItems":4,"items":{"type":"number","minimum":-1000000,"maximum":1000000}}}
                }}
            }
        }
    })
}

struct Source {
    input: PathBuf,
    weight: u64,
    copies: u64,
}

fn plan(req: &Request) -> Result<(Vec<Source>, Vec<Group>)> {
    ensure!(req.op == "pack", "expected pack");
    if let Some(name) = &req.name {
        ensure!(safe(name), "invalid pack name");
        ensure!(
            req.plan || !Path::new("runs").join(name).try_exists()?,
            "use a fresh run name"
        );
    }
    ensure!(
        req.lod_distance.is_none_or(|d| d > 0. && d <= 1_000_000.),
        "invalid lod_distance"
    );
    let mut groups = Vec::new();
    let mut sources: Vec<Source> = Vec::new();
    for (i, entry) in req.assets.iter().enumerate() {
        let input = &entry.input;
        // Only an exact path already validated in this plan can skip the open.
        // Identical GLB bytes in different directories can reference different textures.
        let existing = sources
            .iter()
            .position(|s| s.input.as_os_str() == input.as_os_str());
        if !req.plan || existing.is_none() {
            ensure!(
                input
                    .extension()
                    .is_some_and(|s| s.eq_ignore_ascii_case("glb"))
                    && input.is_file(),
                "assets[{i}].input must be a readable static GLB file"
            );
            fs::File::open(input).with_context(|| format!("assets[{i}].input"))?;
        }
        ensure!(
            (1..=100).contains(&entry.weight),
            "assets[{i}].weight must be 1..100"
        );
        let mut placements = Vec::new();
        for p in &entry.placements {
            ensure!(
                p.iter().all(|v| v.abs() <= 1_000_000.),
                "assets[{i}] expects finite [x,y,z] or [x,y,z,yawDegrees] in range"
            );
            placements.push([p[0], p[1], p[2], p.get(3).copied().unwrap_or(0.)]);
        }
        let id = existing.unwrap_or_else(|| {
            sources.push(Source {
                input: input.clone(),
                copies: 0,
                weight: 0,
            });
            sources.len() - 1
        });
        sources[id].weight = sources[id].weight.max(entry.weight);
        sources[id].copies += placements.len() as u64;
        groups.push(Group {
            asset: id + 1,
            placements,
        });
    }
    Ok((sources, groups))
}

// Weighted water filling. A small prop's unused share goes back into the
// pool before the larger assets are capped. Use exact integer comparisons.
fn allocate(total: u64, demand: &[u64], weights: &[u64]) -> Vec<u64> {
    let mut order = (0..demand.len()).collect::<Vec<_>>();
    order.sort_by(|&a, &b| {
        (demand[a] as u128 * weights[b] as u128).cmp(&(demand[b] as u128 * weights[a] as u128))
    });
    let mut weight: u128 = weights.iter().map(|&x| x as u128).sum();
    let mut left = total;
    let mut out = vec![0; demand.len()];
    for i in order {
        let available = ((left as u128 * weights[i] as u128) / weight) as u64;
        out[i] = demand[i].min(available);
        weight -= weights[i] as u128;
        left -= out[i];
    }
    out
}

// Never starve a lower-weight placement when all placements can
// afford the minimum request. Preserve the weighted split otherwise.
pub(crate) fn allocate_reserved(
    cap: u64,
    needs: &[u64],
    weights: &[u64],
    minimum: &[u64],
) -> Vec<u64> {
    let limits = allocate(cap, needs, weights);
    let reserved = minimum.iter().sum::<u64>();
    if reserved <= cap && limits.iter().zip(minimum).any(|(a, b)| a < b) {
        let extra = needs
            .iter()
            .zip(minimum)
            .map(|(n, m)| n - m)
            .collect::<Vec<_>>();
        return allocate(cap - reserved, &extra, weights)
            .into_iter()
            .zip(minimum)
            .map(|(n, m)| n + m)
            .collect();
    }
    limits
}

fn rebalance(req: &Request, sources: &[Source], demand: &[Costs], actual: Costs) -> Vec<Costs> {
    let resident = sources.iter().map(|s| s.weight).collect::<Vec<_>>();
    let visible = sources
        .iter()
        .map(|s| s.weight * s.copies)
        .collect::<Vec<_>>();
    let share = |cap: u64, used: u64, weights: &[u64], get: fn(&Costs) -> u64, floor: u64| {
        if used <= cap {
            return vec![u64::MAX; sources.len()];
        }
        let needs = demand
            .iter()
            .zip(sources)
            .map(|(d, s)| get(d) * if floor > 0 { s.copies } else { 1 })
            .collect::<Vec<_>>();
        let minimum = needs
            .iter()
            .zip(sources)
            .map(|(&n, s)| n.min(floor * s.copies))
            .collect::<Vec<_>>();
        allocate_reserved(cap, &needs, weights, &minimum)
    };
    let caps = req.limits;
    let triangles = share(
        caps.triangles,
        actual.triangles,
        &visible,
        |d| d.triangles,
        16,
    );
    let proxies = if req.collision_boxes {
        sources.iter().map(|s| s.copies).sum()
    } else {
        0
    };
    let parts = share(
        caps.parts.saturating_sub(proxies),
        actual.parts.saturating_sub(proxies),
        &visible,
        |d| d.parts,
        1,
    );
    let textures = share(
        caps.texture_bytes,
        actual.texture_bytes,
        &resident,
        |d| d.texture_bytes,
        0,
    );
    let overhead = actual
        .packet_bytes
        .saturating_sub(demand.iter().map(|d| d.packet_bytes).sum());
    let packets = share(
        caps.packet_bytes.min(PACKET_CAP).saturating_sub(overhead),
        actual.packet_bytes - overhead,
        &resident,
        |d| d.packet_bytes,
        0,
    );
    sources
        .iter()
        .enumerate()
        .map(|(i, s)| Costs {
            triangles: (triangles[i] / s.copies).clamp(16, PROFILE.triangles),
            parts: (parts[i] / s.copies).min(PROFILE.parts),
            texture_bytes: textures[i].min(PROFILE.texture_bytes),
            packet_bytes: packets[i].min(PROFILE.packet_bytes),
        })
        .collect()
}

fn build(
    req: &Request,
    sources: &[Source],
    groups: Vec<Group>,
    report: &mut Value,
    dir: &Path,
) -> Result<()> {
    let mut budgets = vec![PROFILE; sources.len()];
    let mut attempts = Vec::new();
    for round in 0..2 {
        let mut rows = Vec::new();
        let mut demands = Vec::new();
        let mut assembly = Assembly::new(groups.clone(), req.lod_distance);
        let mut resources = true;
        let mut visual = true;
        for (i, (s, limits)) in sources.iter().zip(&budgets).enumerate() {
            let fit: Fit =
                serde_json::from_value(json!({"input":s.input,"triangles":limits.triangles,
                "texture_bytes":limits.texture_bytes,"packet_bytes":limits.packet_bytes,
                "parts":limits.parts,"budget_only":req.budget_only}))?;
            let mut group = scene::FitGroup::default();
            *group.packet() = Some(String::new());
            let mut result = fit
                .execute(true, None, &mut group)
                .with_context(|| format!("asset {} ({})", i + 1, s.input.display()))?;
            resources &= result["resource_passed"] == true;
            visual &= result["gate_passed"] != false;
            let mut row = json!({"asset":i+1,"input":s.input,"copies":s.copies,"limits":limits,
                "weight":s.weight,"control":result["control"].take(),
                "resource_passed":result["resource_passed"],"gate_passed":result["gate_passed"],
                "selected":result["selected"].take()});
            if !row["selected"].is_null() {
                let actual = &row["selected"]["actual"];
                let demand = Costs {
                    triangles: actual["triangles"].as_u64().context("missing triangles")?,
                    parts: actual["mesh_parts"].as_u64().context("missing parts")?,
                    texture_bytes: actual["texture_rgba_bytes"]
                        .as_u64()
                        .context("missing texture cost")?,
                    packet_bytes: actual["packet_bytes"]
                        .as_u64()
                        .context("missing packet cost")?,
                };
                let bytes = group.packet().take().context("missing fit packet")?;
                ensure!(bytes.len() as u64 == demand.packet_bytes, "incomplete fit");
                assembly.append(&bytes, req.collision_boxes)?;
                demands.push(demand);
            } else {
                row["next"] = result["next"].take();
                row["candidates"] = result["candidates"].take();
            }
            rows.push(row);
        }
        report["assets"] = Value::Array(rows);
        report["resource_passed"] = json!(resources);
        report["gate_passed"] = if req.budget_only || !resources && visual {
            Value::Null
        } else {
            json!(visual)
        };
        if !resources || !visual {
            report["next"] = json!(
                "Inspect the failed asset fits. Repair, split, or change the scene allocation explicitly."
            );
            if resources && !visual {
                // A failed visual candidate has no packet for cross-asset resource measurement.
                report["resource_passed"] = Value::Null;
            }
            break;
        }
        let (packet, actual, stats) = assembly.finish()?;
        let violations = actual.violations(Costs {
            packet_bytes: req.limits.packet_bytes.min(PACKET_CAP),
            ..req.limits
        });
        let remaining = |cap: u64, used: u64| i128::from(cap) - i128::from(used);
        report["remaining"] = json!({"triangles":remaining(req.limits.triangles,actual.triangles),
            "parts":remaining(req.limits.parts,actual.parts),
            "texture_bytes":remaining(req.limits.texture_bytes,actual.texture_bytes),
            "packet_bytes":remaining(req.limits.packet_bytes.min(PACKET_CAP),actual.packet_bytes)});
        attempts.push(json!({"actual":actual,"violations":violations,"statistics":stats}));
        if violations.is_empty() {
            let digest = hash(&packet);
            // Publish only the complete XML file. The run is a fresh, private
            // directory, so no previous delivery can be replaced.
            let stage = dir.join("pack-stage");
            fs::create_dir(&stage)?;
            studio::game_module(&stage, PLAYER, &digest, &packet)?;
            let module_sha256 = scene::digest_file(&stage.join("Scene.rbxmx"))?;
            fs::rename(stage.join("Scene.rbxmx"), dir.join("Scene.rbxmx"))?;
            fs::remove_dir(&stage)?;
            report["selected"] = json!({"module":dir.join("Scene.rbxmx"),"actual":actual,
                "module_sha256":module_sha256,"statistics":stats,"studio_key":format!("model/1-{digest}")});
            break;
        }
        report["resource_passed"] = json!(false);
        if round == 1 {
            report["next"] =
                json!("Inspect aggregate violations. Reduce placements or split the scene.");
            break;
        }
        budgets = rebalance(req, sources, &demands, actual);
    }
    report["attempts"] = Value::Array(attempts);
    Ok(())
}

/// Match ordered groups and instances, even when multiple groups use one source.
pub(crate) fn diff(old: &Value, new: &Value) -> Value {
    // Group and instance indices already give the desired sort order. Borrow
    // both plans and only materialize the placements that changed.
    fn group(report: &Value, i: usize) -> (&Value, &[Value]) {
        let plan = &report["plan"];
        let Some(group) = plan["groups"].get(i) else {
            return (&Value::Null, &[]);
        };
        let asset = group["asset"].as_u64().unwrap() as usize;
        let input = &plan["assets"][asset - 1]["input"];
        (input, group["placements"].as_array().unwrap())
    }

    let count = |r: &Value| r["plan"]["groups"].as_array().unwrap().len();
    let mut changes = Vec::new();
    for i in 0..count(old).max(count(new)) {
        let (old_input, before) = group(old, i);
        let (new_input, after) = group(new, i);
        let same_input = old_input == new_input;
        for j in 0..before.len().max(after.len()) {
            if same_input && before.get(j) == after.get(j) {
                continue;
            }
            let mut change = json!({"group":i+1,"instance":j+1});
            let row = |input: &Value, poses: &[Value]| match poses.get(j) {
                Some(pose) => json!({"input":input,"pose":pose}),
                None => Value::Null,
            };
            change["before"] = row(old_input, before);
            change["after"] = row(new_input, after);
            changes.push(change);
        }
    }
    let mut result = json!({});
    result["placements"] = Value::Array(changes);
    // Allocation uses one effective weight per exact input path, even when
    // several placement groups refer to it. Compare the resolved plans.
    let mut weights = std::collections::BTreeMap::new();
    for (side, report) in [old, new].into_iter().enumerate() {
        for asset in report["plan"]["assets"].as_array().unwrap() {
            let input = asset["input"].as_str().unwrap();
            weights.entry(input).or_insert([None; 2])[side] = asset["weight"].as_u64();
        }
    }
    let changed = weights
        .into_iter()
        .filter(|(_, [before, after])| before != after)
        .map(|(input, [before, after])| json!({"input":input,"before":before,"after":after}))
        .collect::<Vec<_>>();
    if !changed.is_empty() {
        result["weights"] = Value::Array(changed);
    }
    for field in [
        "name",
        "limits",
        "collision_boxes",
        "lod_distance",
        "visual",
    ] {
        if old[field] != new[field] {
            result[field] = json!({"before":old[field],"after":new[field]});
        }
    }
    result
}

pub(crate) fn run(request: &Value) -> Result<Value> {
    let start = Instant::now();
    let entries = request["assets"]
        .as_array()
        .context("pack requires assets")?;
    ensure!(
        (1..=MAX_GROUPS).contains(&entries.len()),
        "expected 1..64 asset groups"
    );
    let mut n = 0;
    for entry in entries {
        ensure!(entry.is_object(), "expected asset object");
        if let Some(p) = entry.get("placements") {
            let list = p.as_array().context("expected placements array")?;
            ensure!(
                !list.is_empty()
                    && list
                        .iter()
                        .all(|p| p.as_array().is_some_and(|v| (3..=4).contains(&v.len()))),
                "expected nonempty placements, each with 3 or 4 numbers"
            );
            n += list.len();
        } else {
            n += 1;
        }
        ensure!(n <= MAX_PLACEMENTS, "expected at most 1024 placements");
    }
    for key in ["name", "lod_distance"] {
        ensure!(
            !request.get(key).is_some_and(Value::is_null),
            "{key} must not be null"
        );
    }
    let req: Request = serde_json::from_value(request.clone())?;
    let (sources, groups) = plan(&req)?;
    let mut report = json!({"op":"pack","name":req.name,"limits":req.limits,"placements":n,"distinct_inputs":sources.len(),
        "visual":if req.budget_only{"disabled"}else{"per_asset_first_lit"},"packet_capacity":PACKET_CAP,
        "resource_passed":null,"gate_passed":null,"selected":null,
        "collision_boxes":req.collision_boxes,"lod_distance":req.lod_distance});
    let proxies = if req.collision_boxes { n as u64 } else { 0 };
    report["required_collision_parts"] = json!(proxies);
    if proxies > req.limits.parts {
        report["part_blocker"] = json!({"required_collision_parts":proxies,"limit":req.limits.parts,
            "minimum_excess":proxies-req.limits.parts});
    }
    if req.plan {
        report["plan"] = json!({"assets":sources.iter().enumerate().map(|(i,s)|json!({
            "asset":i+1,"input":s.input,"copies":s.copies,"weight":s.weight})).collect::<Vec<_>>(),
            "groups":groups,"placement_columns":["x_studs","y_studs","z_studs","yaw_degrees"],
            "max_fits":2*sources.len(),"profile":"mobile","max_triangles_per_asset":PROFILE.triangles});
        return Ok(report);
    }
    let dir = output_dir(req.name.clone())?;
    report["evidence"] = json!(dir);
    build(&req, &sources, groups, &mut report, &dir)?;
    report["ms"] = json!(start.elapsed().as_millis());
    fs::write(
        dir.join("manifest.json"),
        serde_json::to_vec_pretty(&report)?,
    )?;
    if req.brief && report["selected"].is_object() {
        for asset in report["assets"].as_array_mut().unwrap() {
            let mut result = asset["selected"].take();
            for key in [
                "actual",
                "metrics",
                "evidence",
                "atlas_size",
                "issue_counts",
                "material_blocker_count",
            ] {
                asset[key] = result[key].take();
            }
            asset.as_object_mut().unwrap().remove("selected");
            asset.as_object_mut().unwrap().remove("control");
        }
    }
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn diff_matches_repeated_inputs_by_group_and_instance() {
        let assets = json!([{"input":"a.glb","weight":1},{"input":"b.glb","weight":1}]);
        let old = json!({"plan":{"assets":assets,"groups":[
            {"asset":1,"placements":[[0,0,0,0],[1,0,0,0]]},
            {"asset":1,"placements":[[2,0,0,0]]},
            {"asset":2,"placements":[[3,0,0,0]]}
        ]}});
        let new = json!({"plan":{"assets":assets,"groups":[
            {"asset":1,"placements":[[0,0,0,0]]},
            {"asset":2,"placements":[[2,0,0,0],[4,0,0,0]]}
        ]}});
        assert_eq!(diff(&old, &old), json!({"placements":[]}));
        let a = |x| json!({"input":"a.glb","pose":[x,0,0,0]});
        let b = |x| json!({"input":"b.glb","pose":[x,0,0,0]});
        assert_eq!(
            diff(&old, &new),
            json!({"placements":[
                {"group":1,"instance":2,"before":a(1),"after":null},
                {"group":2,"instance":1,"before":a(2),"after":b(2)},
                {"group":2,"instance":2,"before":null,"after":b(4)},
                {"group":3,"instance":1,"before":b(3),"after":null}
            ]})
        );
    }

    #[test]
    fn allocation_redistributes_slack_and_handles_maxima() {
        assert_eq!(allocate(100, &[2, 100, 100], &[1, 1, 1]), [2, 49, 49]);
        assert_eq!(allocate(100, &[99, 99], &[1, 3]), [25, 75]);
        assert_eq!(allocate(u64::MAX, &[100, 200], &[10, 100]), [100, 200]);
    }

    #[test]
    fn low_weight_does_not_starve_a_visible_placement() {
        let limits = Costs {
            triangles: 64,
            parts: 3,
            texture_bytes: 100,
            packet_bytes: 1000,
        };
        let req:Request = serde_json::from_value(json!({"op":"pack","assets":[],
            "triangles":limits.triangles,"parts":limits.parts,"texture_bytes":limits.texture_bytes,"packet_bytes":limits.packet_bytes})).unwrap();
        let source = |weight, copies| Source {
            input: PathBuf::new(),
            weight,
            copies,
        };
        let demand = Costs {
            triangles: 100,
            parts: 2,
            texture_bytes: 30,
            packet_bytes: 500,
        };
        let actual = Costs {
            triangles: 300,
            parts: 6,
            texture_bytes: 50,
            packet_bytes: 1100,
        };
        let result = rebalance(&req, &[source(100, 1), source(1, 2)], &[demand; 2], actual);
        assert_eq!([result[0].parts, result[1].parts], [1, 1]);
        assert_eq!([result[0].triangles, result[1].triangles], [31, 16]);
        assert_eq!(result[0].packet_bytes + result[1].packet_bytes, 900);
    }
}
