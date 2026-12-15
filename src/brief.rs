use serde_json::{Map, Value, json};
use std::collections::BTreeMap;

/// Compact only the worker's copy after writing the complete evidence.
pub(super) fn project(report: &mut Value) {
    let Some(fields) = report.as_object_mut() else {
        return;
    };
    if fields.contains_key("fit") {
        return;
    }
    if let Some(Value::Array(jobs)) = fields.get_mut("jobs") {
        jobs.iter_mut().for_each(project);
        fields.retain(|key, _| {
            matches!(
                key.as_str(),
                "jobs"
                    | "resource_passed"
                    | "verdict_only"
                    | "selected"
                    | "completed"
                    | "first_failure"
                    | "shared_evaluation"
                    | "ms"
                    | "gate_passed"
            )
        });
    } else if let Some(Value::Object(views)) = fields.get_mut("views") {
        for result in views.values_mut() {
            if let Some(Value::Array(regions)) = result.get_mut("regions") {
                regions.truncate(1);
            }
            if let Some(row) = result.as_object_mut() {
                row.remove("reference");
            }
        }
        conversion(fields);
    } else if fields.contains_key("verdict_only") {
        fields.retain(|key, _| {
            matches!(
                key.as_str(),
                "name"
                    | "verdict_only"
                    | "snapshot_samples"
                    | "scored"
                    | "comparison"
                    | "gate_passed"
                    | "rgb_sha256"
            )
        });
    } else if fields.contains_key("backend") {
        // A list reply also has cases, but no backend or outcomes.
        if let Some(Value::Array(cases)) = fields.get_mut("cases") {
            cases.retain(|case| case["status"] != "PASS");
        }
        fields.retain(|key, _| {
            matches!(
                key.as_str(),
                "backend"
                    | "scores_only"
                    | "focused"
                    | "context_frames"
                    | "evidence"
                    | "gate_passed"
                    | "baseline_gate"
                    | "selected"
                    | "completed"
                    | "frames"
                    | "reused"
                    | "cases"
            )
        });
    } else if fields.contains_key("studio_key")
        || fields.contains_key("preview_only")
        || fields.contains_key("resources")
    {
        conversion(fields);
    }
}

fn conversion(fields: &mut Map<String, Value>) {
    if let Some(Value::Array(issues)) = fields.remove("issues") {
        let mut counts = BTreeMap::new();
        for issue in &issues {
            let code = issue["code"].as_str().unwrap_or("unknown");
            *counts.entry(code).or_insert(0usize) += 1;
        }
        fields.insert("issue_counts".into(), json!(counts));
    }
    if let Some(blockers) = fields.remove("material_blockers") {
        // Null means the importer did not audit materials. Zero means it did.
        let count = blockers.as_array().map(Vec::len);
        fields.insert("material_blocker_count".into(), json!(count));
    }
    if let Some(Value::Object(comparison)) = fields.get_mut("comparison") {
        if comparison.get("passed").and_then(Value::as_bool) == Some(false) {
            // The rasterizer emits regions in descending absolute RGB error.
            if let Some(Value::Array(regions)) = comparison.get_mut("regions") {
                regions.truncate(1);
            }
        } else {
            comparison.remove("regions");
        }
    }
    fields.retain(|key, value| match key.as_str() {
        "views"
        | "limits"
        | "verdict_only"
        | "name"
        | "evidence"
        | "preview_only"
        | "snapshot_samples"
        | "preview"
        | "preview_sha256"
        | "studio_key"
        | "game_module"
        | "resources"
        | "profile"
        | "direct_blend"
        | "direct_glb"
        | "module_only"
        | "triangles"
        | "gate_passed"
        | "scored"
        | "issue_counts"
        | "material_blocker_count" => true,
        "comparison" => !value.is_null(),
        _ => false,
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn evaluated_json_preserves_absent_gate_and_scalar_triangles() {
        let mut report = json!({
            "evidence":"runs/a", "studio_key":"model/1-a", "triangles":12, "scored":false,
            "vertices":20, "texture_size":null, "source_sha256":"a", "packet_sha256":"b"
        });
        project(&mut report);
        assert_eq!(
            report,
            json!({
                "evidence":"runs/a", "studio_key":"model/1-a", "triangles":12, "scored":false
            })
        );
    }

    #[test]
    fn batch_keeps_order_and_distinguishes_missing_audit_from_clean_audit() {
        let mut report = json!({
            "shared_evaluation":true, "ms":17, "gate_passed":null,
            "jobs":[
                {"studio_key":"z", "evidence":"runs/z", "game_module":"runs/z/Scene.rbxmx",
                 "profile":"pbr", "module_only":true, "direct_glb":false, "direct_blend":true,
                 "triangles":[12,6], "issues":[{"code":"x"},{"code":"y","count":5},{"code":"x"}],
                 "material_blockers":null, "gate_passed":null, "comparison":null, "clips":[]},
                {"studio_key":"a", "direct_glb":true, "issues":[], "material_blockers":[],
                 "gate_passed":null, "packet_bytes":123}
            ]
        });
        project(&mut report);
        assert_eq!(
            report,
            json!({
                "shared_evaluation":true, "ms":17, "gate_passed":null,
                "jobs":[
                    {"studio_key":"z", "evidence":"runs/z", "game_module":"runs/z/Scene.rbxmx",
                     "profile":"pbr", "module_only":true, "direct_glb":false, "direct_blend":true,
                     "triangles":[12,6], "issue_counts":{"x":2,"y":1},
                     "material_blocker_count":null, "gate_passed":null},
                    {"studio_key":"a", "direct_glb":true, "issue_counts":{},
                     "material_blocker_count":0, "gate_passed":null}
                ]
            })
        );
    }

    #[test]
    fn scored_jobs_keep_metrics_and_only_the_worst_failed_region() {
        let metrics = json!({"iou":0.97, "color":0.01, "motion":0.0});
        let worst = json!({"absolute_rgb_error":45, "target":{"object":"leaf"}});
        let mut report = json!({"gate_passed":false, "jobs":[
            {"studio_key":"a", "gate_passed":true,
             "comparison":{"metrics":metrics, "passed":true, "regions":[worst]}},
            {"studio_key":"b", "gate_passed":false, "material_blockers":["mix","layer"],
             "comparison":{"metrics":{"iou":0.7}, "passed":false,
                           "regions":[worst,{"absolute_rgb_error":10}]}}
        ]});
        project(&mut report);
        assert_eq!(
            report,
            json!({"gate_passed":false, "jobs":[
                {"studio_key":"a", "gate_passed":true, "comparison":{"metrics":metrics, "passed":true}},
                {"studio_key":"b", "gate_passed":false, "material_blocker_count":2,
                 "comparison":{"metrics":{"iou":0.7}, "passed":false, "regions":[worst]}}
            ]})
        );
    }

    #[test]
    fn benchmark_keeps_all_failures_and_original_totals() {
        let miss = json!({"case":"a", "status":"FAIL", "first_failure":2, "worst":{"iou":0.8}});
        let regression = json!({"case":"b", "status":"REGRESSION", "regressions":[1,3]});
        let mut report = json!({
            "backend":"preview", "evidence":"runs/check", "gate_passed":false,
            "baseline_gate":true, "selected":4, "completed":3, "frames":5, "reused":0,
            "limits":{}, "ms":42, "cases":[miss, {"case":"c","status":"PASS"}, regression]
        });
        project(&mut report);
        assert_eq!(
            report,
            json!({
                "backend":"preview", "evidence":"runs/check", "gate_passed":false,
                "baseline_gate":true, "selected":4, "completed":3, "frames":5, "reused":0,
                "cases":[miss, regression]
            })
        );
    }

    #[test]
    fn list_is_untouched() {
        let list = json!({"cases":[{"id":"a","frames":[1,3]}]});
        let mut report = list.clone();
        project(&mut report);
        assert_eq!(report, list);
    }
}
