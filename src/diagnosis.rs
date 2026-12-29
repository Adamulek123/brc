//! Project a single failure from the completed search. Never run another fit
//! or combine independent candidate measurements into a hypothetical asset.
use crate::{automation::advice, pack::Costs};
use serde_json::{Value, json};

pub(super) fn rejected(fit: &Value) -> Value {
    // Recovery already identifies the failed view, step ceilings and measured
    // overruns. Prefer an eligible visual miss to a different, over-budget row.
    let checks = &fit["recovery"]["failures"];
    let example = checks
        .as_array()
        .into_iter()
        .flatten()
        .min_by_key(|check| match check["check"].as_str() {
            Some("iou" | "color") => 0,
            Some("atlas_too_small") => 2,
            _ => 1,
        });
    let Some(check) = example else {
        return json!({"scope":"fit","action":"Inspect the rejected candidates. Keep the limits and scoring mode unchanged."});
    };
    let index = check["candidate"].as_u64().unwrap() as usize;
    let row = &fit["candidates"][index];
    let mut result = json!({"scope":"candidate","candidate":index,"action":check["action"],
        "actual":row["actual"],"requested":fit["limits"],"violations":row["violations"]});
    if fit["optimization"]["triangle_steps"].is_array() {
        result["triangle_limit"] = row["budget"].clone();
    }
    if check.get("view").is_some() {
        result["visual"] = json!({"view":check["view"],"direction":check["direction"],
            "check":check["check"],"actual":check["actual"],"limit":check["limit"],
            "required":check["required"]});
    }
    result
}

pub(super) fn blocked(rows: &[Value], actual: Option<Costs>, combined: Costs) -> Value {
    // Match project_exit precedence. A failed reallocation invalidates the
    // original totals, even if an earlier round had a complete measurement.
    if let Some(used) = actual {
        let violations = used.violations(combined);
        let action = match violations.first().copied() {
            _ if combined.parts < rows.len() as u64 => {
                "Reduce the number of paths. Each model costs at least one part."
            }
            _ if combined.triangles < rows.len() as u64 => {
                "Reduce the number of paths. Each model costs at least one triangle."
            }
            Some("parts") => advice("mesh_parts"),
            Some("texture_bytes") => advice("texture_rgba_bytes"),
            Some(code) => advice(code),
            None => advice("execution"),
        };
        return json!({"scope":"combined","actual":used,"requested":combined,
            "violations":violations,"action":action});
    }
    let Some((index, row)) = rows
        .iter()
        .enumerate()
        .filter(|(_, row)| matches!(row["status"].as_str(), Some("failed" | "manual_review")))
        .min_by_key(|(_, row)| (row.get("error").is_none(), row["status"] == "manual_review"))
    else {
        return json!({"scope":"project","action":advice("execution")});
    };
    let mut result = if let Some(error) = row["error"].as_str() {
        // The full diagnostic remains with the asset, including external paths.
        let detail = error.chars().take(240).collect::<String>();
        json!({"scope":"execution","error":detail,"action":advice("execution")})
    } else if row["status"] == "manual_review" {
        json!({"scope":"manual_review","action":row["next"]})
    } else {
        row["fit"]["diagnosis"].clone()
    };
    result["asset"] = index.into();
    result["path"] = row["path"].clone();
    result
}

// Plain CLI stdout is also a machine-readable report. Put the short human
// summary on stderr only, leaving JSON, worker and MCP streams untouched.
pub(super) fn message(report: &Value) -> Option<String> {
    let d = report.get("diagnosis")?;
    let mut parts = vec![format!("Optimize blocked for {}", report["input"])];
    if let Some(path) = d.get("path") {
        parts.push(format!("asset {path}"));
    }
    match d["scope"].as_str() {
        Some("execution") => parts.push(d["error"].as_str()?.to_owned()),
        Some("combined") => parts.push("combined budget".into()),
        Some("candidate") => parts.push(format!("candidate {}", d["candidate"])),
        _ => {}
    }
    if let Some(violations) = d["violations"].as_array().filter(|v| !v.is_empty()) {
        parts.push(format!(
            "failed {}",
            violations
                .iter()
                .filter_map(Value::as_str)
                .collect::<Vec<_>>()
                .join(", ")
        ));
    }
    if let Some(limits) = d["requested"].as_object() {
        for (code, requested) in limits {
            let actual = &d["actual"][code];
            let cost = if actual.is_null() {
                "unmeasured".into()
            } else {
                actual.to_string()
            };
            let step = if code == "triangles"
                && d["triangle_limit"].is_number()
                && d["triangle_limit"] != *requested
            {
                format!(" (step limit {})", d["triangle_limit"])
            } else {
                String::new()
            };
            parts.push(format!("{code} {cost}/{requested}{step}"));
        }
    }
    if let Some(v) = d.get("visual") {
        let view = if v["view"] == "multi_angle" {
            format!("direction {}", v["direction"])
        } else {
            "first view".into()
        };
        parts.push(format!(
            "{view} {} {} ({} {})",
            v["check"].as_str()?,
            v["actual"],
            v["required"].as_str()?,
            v["limit"]
        ));
    }
    Some(format!("{}. {}", parts.join(", "), d["action"].as_str()?))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn diagnose(mut fit: Value) -> Value {
        fit["recovery"] = json!({"failures":crate::fit::recovery::failures(&fit)});
        rejected(&fit)
    }

    #[test]
    fn candidate_costs_stay_together_and_keep_the_step_ceiling() {
        let fit = json!({"limits":{"triangles":6000,"mesh_parts":2,"packet_bytes":8000},
        "optimization":{"triangle_steps":[1500,6000]}, "candidates":[
            {"budget":1500,"actual":{"triangles":1700,"mesh_parts":3,"packet_bytes":null},
                "violations":["triangles","mesh_parts"]},
            {"budget":6000,"actual":{"triangles":4000,"mesh_parts":1,"packet_bytes":8100},
                "violations":["packet_bytes"]},
            {"budget":6000,"violations":["atlas_too_small"]}
        ]});
        let d = diagnose(fit.clone());
        assert_eq!(d["actual"], fit["candidates"][0]["actual"]);
        assert_eq!(d["requested"]["triangles"], 6000);
        assert_eq!(d["triangle_limit"], 1500);
        let text = message(&json!({"input":"prop.glb","diagnosis":d})).unwrap();
        assert!(text.contains("1700/6000 (step limit 1500)"));
        assert!(text.contains("packet_bytes unmeasured/8000"));
    }

    #[test]
    fn a_scored_failure_takes_priority_over_unscored_attempts() {
        let d = diagnose(json!({"limits":{"packet_bytes":100},"candidates":[
            {"violations":["packet_bytes"],"actual":{"packet_bytes":110}},
            {"violations":[],"visual_passed":false,"metrics":{"iou":0.5,"color":0}}
        ]}));
        assert_eq!(d["candidate"], 1);
        assert_eq!(d["visual"]["view"], "first_lit");
        assert_eq!(d["visual"]["required"], "minimum");
        assert_eq!(d["visual"]["limit"], crate::scene::FIT_IOU);
        let d = diagnose(json!({"candidates":[{"violations":["atlas_too_small"]}]}));
        assert!(d["actual"].is_null() && d.get("visual").is_none());
        assert_eq!(d["action"], advice("atlas_too_small"));
    }
}
