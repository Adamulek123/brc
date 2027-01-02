//! A common last step for all transports, after projection and delivery.
//! Never make a separate fit, retry a failed operation or change the exit code.
use crate::mcp::build_decision;
use serde_json::{Value, json};

pub(crate) fn summarize(report: &mut Value) {
    if matches!(report["op"].as_str(), Some("verify" | "handoff")) {
        let passed = report["gate_passed"] == true;
        report["decision"] = json!({
            "status":if passed {"passed"} else {"blocked"},
            "scope":report["op"],
            "checks":{"files":passed,"visual":null,"studio_import":null,"device_performance":null},
            "next":{"action":if !passed {"withhold"} else if report["op"] == "handoff" {
                "review_item_verdicts"
            } else {"review_build_and_visuals"}}
        });
        return;
    }
    if report["fit"] != true && report["project"] != true && report["op"] != "pack" {
        return;
    }
    let mut decision = build_decision(report);
    decision["scope"] = json!("build");
    let selected = &report["selected"];
    let manifest = &report["delivery"]["manifest"];
    let passed = decision["status"] == "passed";
    let delivered = passed && manifest.is_string();
    decision["checks"] = json!({
        "resources":report["resource_passed"], "visual":report["gate_passed"],
        "delivery_files":delivered.then_some(true),
        "studio_import":null,"device_performance":null
    });
    decision["next"] = match decision["status"].as_str() {
        Some("planned") => json!({"action":"build_with_same_limits"}),
        Some("blocked") => {
            let mut next = json!({"action":"withhold","keep_limits":true,"keep_scoring":true});
            if let Some(reason) = report.get("diagnosis") {
                next["reason"] = reason.clone();
            } else if let Some(attempt) = report["attempts"].as_array().and_then(|a| a.last())
                && !attempt["violations"].as_array().is_none_or(Vec::is_empty)
            {
                next["reason"] = json!({"scope":"pack","actual":attempt["actual"],
                    "requested":report["limits"],"packet_capacity":report["packet_capacity"],
                    "violations":attempt["violations"],"action":report["next"]});
            } else if let Some(miss) = report["recovery"]["failures"]
                .as_array()
                .and_then(|a| a.first())
            {
                next["reason"] = miss.clone();
            } else if let Some(hint) = report.get("next") {
                next["hint"] = hint.clone();
            }
            if report["recovery"]["retry"].is_object() {
                next["review_option"] = json!("recovery.retry");
            }
            next
        }
        Some("passed") if delivered => json!({"action":"check_handoff",
            "request":{"op":"handoff","manifest":manifest}}),
        Some("passed") if report["project"] == true => json!({"action":"verify_each_selection"}),
        Some("passed") => {
            let field = if selected["glb"].is_string() {
                "glb"
            } else {
                "module"
            };
            if let Some(hash) = selected[format!("{field}_sha256")].as_str()
                && hash.len() == 64
                && hash.bytes().all(|b| b.is_ascii_hexdigit())
            {
                json!({"action":"verify_selection",
                    "request":{"op":"verify","input":selected[field],"sha256":hash}})
            } else {
                decision["status"] = json!("blocked");
                decision["blockers"] = json!(["selection_digest"]);
                json!({"action":"withhold","reason":"missing_or_invalid_selection_digest"})
            }
        }
        _ => json!({"action":"score_before_delivery"}),
    };
    report["decision"] = decision;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn missing_or_invalid_pin_never_suggests_unpinned_verification() {
        for selected in [
            json!({"module":"Scene.rbxmx"}),
            json!({"glb":"Scene.glb","glb_sha256":"z".repeat(64)}),
        ] {
            let mut report = json!({"fit":true,"gate_passed":true,
                "resource_passed":true,"selected":selected});
            summarize(&mut report);
            let decision = &report["decision"];
            assert_eq!(decision["status"], "blocked");
            assert_eq!(decision["next"]["action"], "withhold");
            assert!(decision["next"].get("request").is_none());
        }
    }
}
