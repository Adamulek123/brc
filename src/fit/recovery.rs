//! A refusal stays a refusal. Optional trials capture packets in memory only.
use super::*;
use crate::automation::{advice, failed_angle};

pub(crate) fn capabilities() -> Value {
    json!({"on_rejection":"result.recovery","option":"probe_recovery","default":false,
        "probe_inputs":["glb"],"max_extra_trials":8,"publishes":false,
        "retry":"brc --json -","rank_by":"packet_bytes"})
}

// Cite one example per failed check. Candidate indices matter: independent
// minima need not be achievable together. Missing costs are never inferred.
pub(crate) fn failures(report: &Value) -> Vec<Value> {
    let mut examples = std::collections::BTreeMap::new();
    let Some(rows) = report["candidates"].as_array() else {
        return vec![];
    };
    for (i, row) in rows.iter().enumerate() {
        for code in row["violations"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
        {
            if code == "atlas_too_small" {
                examples.insert(
                    code,
                    json!({"candidate":i,"check":code,"action":advice(code)}),
                );
                continue;
            }
            if !matches!(
                code,
                "triangles" | "mesh_parts" | "texture_rgba_bytes" | "packet_bytes"
            ) {
                continue;
            }
            let (Some(actual), Some(requested)) = (
                row["actual"][code].as_u64(),
                report["limits"][code].as_u64(),
            ) else {
                continue;
            };
            let limit =
                if code == "triangles" && report["optimization"]["triangle_steps"].is_array() {
                    row["budget"].as_u64().unwrap_or(requested).min(requested)
                } else {
                    requested
                };
            if actual > limit {
                // Four non-emissive maps always occupy at least one RGBA
                // pixel each, with separate padded Base64 payloads.
                let action = match code {
                    "mesh_parts" if limit == 0 => {
                        "Withhold this asset. A mesh needs at least one part. Check the per-asset allocation."
                    }
                    "texture_rgba_bytes" if limit < 16 => {
                        "Withhold this asset. Even four constant maps require 16 decoded bytes. Check the per-asset allocation."
                    }
                    "packet_bytes" if limit <= 32 => {
                        "Withhold this asset. Even four constant maps require 32 packet bytes before the JSON envelope. Check the per-asset allocation."
                    }
                    _ => advice(code),
                };
                examples.insert(
                    code,
                    json!({"candidate":i,"check":code,"actual":actual,
                    "requested":requested,"limit":limit,"over_by":actual-limit,"action":action}),
                );
            }
        }
        if row["visual_passed"] == false {
            let angle = failed_angle(row);
            let metrics = angle.unwrap_or(&row["metrics"]);
            for (key, limit, sense) in [
                ("iou", scene::FIT_IOU, "minimum"),
                ("color", scene::FIT_COLOR, "maximum"),
            ] {
                if let Some(value) = metrics[key].as_f64()
                    && (if key == "iou" {
                        value < limit
                    } else {
                        value > limit
                    })
                {
                    examples.entry(key).or_insert_with(|| {
                        json!({"candidate":i,"check":key,
                        "actual":value,"limit":limit,"required":sense,"action":advice(key),
                        "view":if angle.is_some() {"multi_angle"} else {"first_lit"},
                        "direction":metrics["direction"]})
                    });
                }
            }
        }
    }
    examples.into_values().collect()
}

fn hint(checks: &[Value]) -> String {
    let mut parts = Vec::new();
    for check in checks {
        let i = &check["candidate"];
        let code = check["check"].as_str().unwrap();
        let actual = &check["actual"];
        let limit = &check["limit"];
        let detail = match code {
            "iou" | "color" => {
                let view = if check["view"] == "multi_angle" {
                    format!("direction {}", check["direction"])
                } else {
                    "first view".to_owned()
                };
                if code == "iou" {
                    format!("{view}, IoU {actual} below {limit}")
                } else {
                    format!("{view}, color error {actual} above {limit}")
                }
            }
            "atlas_too_small" => "too many materials for this atlas".to_owned(),
            _ => format!("{code} was {actual} against a limit of {limit}"),
        };
        parts.push(format!(
            "In candidates[{i}], {detail}. {}",
            check["action"].as_str().unwrap()
        ));
    }
    parts.join(" ")
}

impl Fit {
    // At most two explicit, reproducible fits. Probe just the first budget
    // of each request (four atlas sizes). A later retry stops at that same
    // first winner if the inputs and compiler are unchanged.
    fn alternatives(&self, report: &Value) -> Vec<(usize, bool)> {
        if !self.has_extension("glb")
            || self.parts == Some(0)
            || self.packet_bytes == 0
            || self.texture_bytes == 0
        {
            return vec![];
        }
        let rows = report["candidates"].as_array().unwrap();
        let Some((low, source)) = rows
            .iter()
            .filter_map(|row| {
                let source = row["source_triangles"].as_u64().filter(|&n| n > 16)?;
                Some((row["budget"].as_u64()?, source))
            })
            .min()
        else {
            return vec![];
        };
        let (low, source) = (low as usize, source as usize);
        let visual = report["resource_passed"] == true;
        let targets = if visual {
            // Search between existing steps for a better detail/cost balance.
            [self.triangles * 3 / 4, self.triangles * 3 / 8]
        } else {
            // Keep existing reductions, but don't spend probes repeating
            // the full mesh when even the lowest ceiling exceeds the source.
            let first = [low / 2, low / 4]
                .into_iter()
                .find(|&n| n < source)
                .unwrap_or(source / 2);
            [first, first / 2]
        };
        let mut targets = targets.map(|n| n.clamp(16, 6000)).to_vec();
        targets.dedup();
        targets.retain(|&target| !rows.iter().any(|r| r["budget"] == target));
        let mut options = vec![];
        // An explicit transfer can expand a constant normal map. Keep the
        // adaptive layout (and its control), but try source normals instead.
        if self.bake_normals && !self.automatic {
            options.push((self.triangles, false));
        }
        options.extend(
            targets
                .into_iter()
                .map(|n| (n, self.bake_normals && visual)),
        );
        options.truncate(2);
        options
    }

    pub(super) fn diagnose(&self, report: &mut Value, group: &mut scene::FitGroup) {
        let targets = self.alternatives(report);
        let checks = failures(report);
        let reason = hint(&checks);
        let mut recovery = json!({"failures":checks,"trials":[],
            "smallest_tested_pass":null,"retry":null,
            "status": if targets.is_empty() {"no_alternative"} else {"not_probed"}});
        if !targets.is_empty() {
            recovery["tradeoff"]=if self.bake_normals {
                "Smaller meshes may lose silhouette detail. Using source normals instead of transfer can save texture bytes but flatten relief."
            } else {
                "Smaller meshes may save packet bytes but lose silhouette and surface detail."
            }.into();
        }
        if self.probe_recovery && !targets.is_empty() {
            let start = Instant::now();
            let mut trials = Vec::new();
            let mut best = u64::MAX;
            recovery["status"] = "no_tested_pass".into();
            for (triangles, bake_normals) in targets {
                let retry = Fit {
                    triangles,
                    bake_normals,
                    // Replay the selected route. Probes themselves never write an asset.
                    format: match report["format"].as_str() {
                        Some("glb") => Some(Format::Glb),
                        Some("module") => Some(Format::Module),
                        _ => self.format,
                    },
                    automatic: false,
                    ascending: false,
                    probe_recovery: false,
                    ..self.clone()
                };
                *group.packet() = Some(String::new());
                let result = retry.search(true, None, group, true);
                let packet = group.packet().take();
                let mut probe = match result {
                    Ok(value) => value,
                    Err(error) => {
                        recovery["probe_error"] = format!("{error:#}").into();
                        if recovery["retry"].is_null() {
                            recovery["status"] = "probe_error".into();
                        }
                        break;
                    }
                };
                let mut pass = probe["selected"].take();
                if let Value::Array(rows) = probe["candidates"].take() {
                    for mut row in rows {
                        row["bake_normals"] = bake_normals.into();
                        trials.push(row);
                    }
                }
                if pass.is_null() {
                    continue;
                }
                pass["bake_normals"] = bake_normals.into();
                if let Some(bytes) = pass["actual"]["packet_bytes"].as_u64()
                    && bytes < best
                    && packet.is_some_and(|p| !p.is_empty() && p.len() as u64 == bytes)
                    && probe["resource_passed"] == true
                    && (self.budget_only || pass["visual_passed"] == true)
                {
                    best = bytes;
                    recovery["status"] = "tested_pass".into();
                    recovery["smallest_tested_pass"] = json!({"trial":trials.len(),"by":"packet_bytes","actual":pass["actual"],"visual_passed":pass["visual_passed"]});
                    recovery["retry"] = json!({"fit":retry});
                }
                trials.push(pass);
            }
            recovery["trials"] = trials.into();
            recovery["ms"] = json!(start.elapsed().as_millis());
        }
        let follow = match recovery["status"].as_str() {
            Some("tested_pass") if self.budget_only => {
                "Only resource limits were tested. Rebuild with recovery.retry on brc --json - using unchanged inputs and policy, then verify the output. Visual quality is unmeasured."
            }
            Some("tested_pass") => {
                "The smallest tested passing packet is in recovery.smallest_tested_pass. Rebuild with recovery.retry on brc --json - using unchanged inputs and policy, then verify the output."
            }
            Some("not_probed") => {
                "Add --probe-recovery to test alternatives under the same limits without publishing an asset."
            }
            Some("probe_error") => {
                "The recovery search stopped early. Check recovery.probe_error before retrying with the same limits and scoring mode."
            }
            Some("no_tested_pass") => {
                "No tested alternative passed. Inspect recovery.trials and revise the source before retrying."
            }
            _ => "No alternative is available from this probe. Keep the limits and scoring mode.",
        };
        report["next"] =
            format!("No candidate passed the original search. {reason} {follow}").into();
        report["recovery"] = recovery;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejection_hint_uses_failed_angle_instead_of_passing_first_view() {
        let row = json!({"visual_passed":false,"metrics":{"iou":1,"color":0},
            "multi_angle":{"views":[{"passed":true},{"passed":false,
                "direction":[0,1,0],"iou":0.8,"color":0.2}]}});
        let checks = failures(&json!({"candidates":[row]}));
        let hint = hint(&checks);
        assert!(hint.contains("direction [0,1,0]") && hint.contains("color error 0.2"));
        assert!(hint.contains("IoU 0.8") && !hint.contains("first view"));
    }

    #[test]
    fn rejection_hint_skips_unmeasured_atlas_attempts_and_keeps_joint_overruns() {
        let row = json!({"actual":{"mesh_parts":3,"triangles":1700,"packet_bytes":null},
            "budget":1500,"violations":["triangles","mesh_parts"]});
        let skipped = json!({"violations":["atlas_too_small"]});
        let mut report = json!({"limits":{"mesh_parts":2,"triangles":6000,"packet_bytes":0},
            "optimization":{"triangle_steps":[1500,6000]},"candidates":[row, skipped]});
        let checks = failures(&report);
        let hint = hint(&checks);
        assert!(
            hint.contains("candidates[0]")
                && hint.contains("mesh_parts was 3 against a limit of 2")
        );
        assert!(!hint.contains("packet_bytes"));
        let step = checks.iter().find(|r| r["check"] == "triangles").unwrap();
        assert_eq!(step["requested"], 6000);
        assert_eq!(step["limit"], 1500);
        assert_eq!(step["over_by"], 200);
        report["optimization"] = Value::Null;
        assert!(failures(&report).iter().all(|r| r["check"] != "triangles"));
    }
}
