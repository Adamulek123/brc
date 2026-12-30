//! Interpret only the saved measurements. Paths are labels, never inputs to
//! another operation. In particular, do not replay saved next steps or probes.
use super::*;

pub(super) fn run(path: &Path) -> Result<Value> {
    explain(&crate::ops::parse(&read(path, 8 << 20)?)?)
}

const COSTS: [&str; 4] = [
    "triangles",
    "mesh_parts",
    "texture_rgba_bytes",
    "packet_bytes",
];

#[derive(Default)]
struct Summary {
    counts: BTreeMap<String, usize>,
    misses: usize,
}

fn action(code: &str) -> &'static str {
    match code {
        "manual_review" => "Review this scene or animated asset separately in Blender.",
        "verify_directory" => {
            "Verify each selected file and inspect flagged details in a target client."
        }
        "planned" => "Build with the same limits to measure costs and check the result.",
        "combined_parts" => {
            "Reduce the number of paths or merge compatible parts. Each path costs at least one part."
        }
        "combined_triangles" => "Simplify the largest meshes. Reused assets count once per path.",
        "combined_texture_bytes" => {
            "Simplify maps on texture-heavy assets. Reused maps count once per path."
        }
        "combined_packet_bytes" => {
            "Reduce geometry or maps on the largest packets and remeasure the directory."
        }
        _ => advice(code),
    }
}

impl Summary {
    fn note(&mut self, code: &str) -> &'static str {
        *self.counts.entry(code.to_owned()).or_default() += 1;
        action(code)
    }

    fn inspect(&mut self, violations: &Value, pass: &Value, row: &Value) -> Result<()> {
        if let Some(items) = violations.as_array() {
            for code in items {
                let code = code.as_str().context("invalid resource violation")?;
                ensure!(
                    code == "atlas_too_small" || COSTS.contains(&code),
                    "unknown resource violation"
                );
                self.note(code);
            }
        }
        if pass == false {
            self.misses += 1;
            let angle = failed_angle(row);
            let metrics = angle.unwrap_or(&row["metrics"]);
            let iou = metrics["iou"].as_f64().context("missing IoU")?;
            let color = metrics["color"].as_f64().context("missing color")?;
            if iou < scene::FIT_IOU {
                self.note("iou");
                if angle.is_none()
                    && let Some(mask) = row["coverage"]["iou"].as_f64()
                {
                    self.note(if mask >= scene::FIT_IOU {
                        "lit_mask_difference"
                    } else {
                        "coverage_loss"
                    });
                }
            }
            if color > scene::FIT_COLOR {
                self.note("color");
            }
        }
        Ok(())
    }

    fn fit(&mut self, fit: &Value, out: &mut Value) -> Result<()> {
        let candidates = fit["candidates"]
            .as_array()
            .context("expected a completed fit, not a plan")?;
        for row in candidates {
            self.inspect(&row["violations"], &row["visual_passed"], row)?;
        }
        if fit["selected"].is_null() {
            out["failures"] = Value::Array(crate::fit::recovery::failures(fit));
            out["next"] = json!(
                "Revise the source using the failed checks. Keep limits and scoring unchanged."
            );
        } else {
            let code = selection(fit, out)?;
            out["next"] = self.note(code).into();
        }
        Ok(())
    }
}

// A brief report can omit the winner from candidates. Earlier attempts, the
// requested format and recovery trials cannot identify the selected output.
fn selection(fit: &Value, out: &mut Value) -> Result<&'static str> {
    let selected = &fit["selected"];
    let glb = selected["glb"].is_string();
    ensure!(
        fit["resource_passed"] != false
            && fit["gate_passed"] != false
            && selected["visual_passed"] != false,
        "selected output conflicts with failed checks"
    );
    ensure!(
        glb != selected["module"].is_string(),
        "expected one selected output"
    );
    out["format"] = json!(if glb { "glb" } else { "module" });
    out["advisories"] = crate::mcp::build_decision(fit)["advisories"].take();
    out["budget"] = json!(selected["budget"].as_u64());
    for key in COSTS {
        if let Some(cost) = selected["actual"][key].as_u64() {
            out["actual"][key] = cost.into();
        }
    }
    if glb {
        out["glb_bytes"] = json!(selected["glb_bytes"].as_u64());
        if let Some(hash) = selected["glb_sha256"].as_str()
            && hash.len() == 64
            && hash.bytes().all(|c| c.is_ascii_hexdigit())
        {
            out["glb_sha256"] = hash.into();
        }
    }
    Ok(if selected["visual_passed"] != true {
        "unscored"
    } else if glb {
        "glb_fit"
    } else {
        "verified_fit"
    })
}

fn explain(report: &Value) -> Result<Value> {
    let result = report.get("result").unwrap_or(report);
    let mut notes = Summary::default();
    let mut out = json!({"op":"explain","top_region":null,
        "reported_gate":result["gate_passed"].as_bool(),"reported_error":report["error"].as_str(),
        "reported_resource_passed":result.get("resource_passed").unwrap_or(&result["resources"]["passed"]).as_bool()});
    if result["project"] == true {
        ensure!(
            report
                .get("exit")
                .is_none_or(|exit| *exit == result["project_exit"]),
            "inconsistent directory exit"
        );
        ensure!(
            result["compact_reply"] != true,
            "For compact exports, run brc explain on the detailed JSON at delivery.report"
        );
        notes.project(result, &mut out)?;
    } else if result["fit"] == true {
        notes.fit(result, &mut out)?;
        for key in COSTS {
            if let Some(limit) = result["limits"][key].as_u64() {
                out["limits"][key] = limit.into();
            }
        }
        for key in ["requested_format", "format_reason", "visual"] {
            if let Some(value) = result[key].as_str() {
                out[key] = value.into();
            }
        }
        if let Some(steps) = result["optimization"]["triangle_steps"].as_array()
            && steps.iter().all(Value::is_u64)
        {
            out["triangle_steps"] = json!(steps);
        }
    } else if result["source_triangles"].is_number() && result["triangles"].is_array() {
        let comparison = &result["comparison"];
        notes.inspect(
            &result["resources"]["violations"],
            &comparison["passed"],
            comparison,
        )?;
        if failed_angle(comparison).is_none() {
            out["top_region"] = comparison["regions"][0].clone();
        }
        if result["glb"].is_string() && comparison["passed"] == true {
            notes.note("glb_fit");
        } else if (result["game_module"].is_string() || result["glb"].is_string())
            && comparison["passed"].is_null()
        {
            notes.note("unscored");
        }
    } else if report["exit"] == 2 && report["error"].is_string() {
        out["next"] = notes.note("execution").into();
    } else {
        bail!("expected a fit result, directory optimization, scene manifest or execution error");
    }
    out["visual_misses"] = notes.misses.into();
    out["actions"] = Value::Array(
        notes
            .counts
            .into_iter()
            .map(|(code, count)| json!({"code":code,"count":count,"action":action(&code)}))
            .collect(),
    );
    Ok(out)
}

impl Summary {
    fn asset(&mut self, row: &Value) -> Result<Value> {
        let path = row["path"].as_str().context("missing asset path")?;
        let fit = &row["fit"];
        let mut out = json!({"path":path,"status":row["status"]});
        if let Some(source) = row["reused_from"].as_str() {
            out["reused_from"] = source.into();
        }
        match row["status"].as_str() {
            Some("failed") if row["error"].is_string() => {
                out["reported_error"] = row["error"].clone();
                out["next"] = self.note("execution").into();
            }
            Some("failed") => {
                ensure!(
                    fit["fit"] == true && fit["selected"].is_null(),
                    "missing rejected fit"
                );
                out["reported_gate"] = json!(fit["gate_passed"].as_bool());
                out["reported_resource_passed"] = json!(fit["resource_passed"].as_bool());
                self.fit(fit, &mut out)?;
            }
            Some("manual_review") => out["next"] = self.note("manual_review").into(),
            Some("planned") => (),
            Some("draft" | "ready") => {
                // A passing asset cannot clear a shared failure. Keep only the
                // final costs and advisories, not superseded candidate misses.
                selection(fit, &mut out)?;
            }
            _ => bail!("invalid asset status"),
        }
        Ok(out)
    }

    fn project(&mut self, result: &Value, out: &mut Value) -> Result<()> {
        let groups = result
            .get("groups")
            .map(|value| {
                value
                    .as_object()
                    .filter(|groups| (1..=8).contains(&groups.len()))
                    .context("expected 1..8 directory groups")
            })
            .transpose()?;
        let maximum = groups.map_or(1, |g| g.len()) * 64;
        let rows = result["assets"]
            .as_array()
            .filter(|rows| (1..=maximum).contains(&rows.len()))
            .with_context(|| format!("expected 1..{maximum} directory assets"))?;
        // Grouped reports keep flat asset rows but have no pooled budget.
        let mut shared = vec![];
        let mut initial = vec![];
        let mut measured = true;
        if let Some(groups) = groups {
            let mut counts = BTreeMap::new();
            for row in rows {
                let (name, _) = row["path"]
                    .as_str()
                    .and_then(|p| p.split_once('/'))
                    .context("missing group prefix")?;
                ensure!(groups.contains_key(name), "unknown directory group");
                *counts.entry(name).or_insert(0usize) += 1;
            }
            for (name, group) in groups {
                ensure!(
                    name.len() <= 64 && crate::safe(name),
                    "invalid directory group"
                );
                let count = counts.get(name.as_str()).copied().unwrap_or_default();
                ensure!((1..=64).contains(&count), "expected 1..64 assets per group");
                if result["status"] != "blocked" {
                    ensure!(
                        group["status"] == result["status"] && group["project_exit"] == 0,
                        "inconsistent group status"
                    );
                    if result["status"] == "ready" {
                        ensure!(
                            group["resource_passed"] == true && group["gate_passed"] == true,
                            "inconsistent group checks"
                        );
                    }
                }
                let (mut failures, mut earlier) = shared_failures(group, count)?;
                for failure in failures.iter_mut().chain(&mut earlier) {
                    failure["group"] = json!(name);
                }
                shared.extend(failures);
                initial.extend(earlier);
                measured &= group["actual"].is_object();
            }
        } else {
            (shared, initial) = shared_failures(result, rows.len())?;
            measured = result["actual"].is_object();
        }
        if !initial.is_empty()
            || (groups.is_none() && !measured && !result["rounds"][0]["actual"].is_null())
        {
            out["initial_shared_failures"] = Value::Array(initial);
        }
        let assets = rows
            .iter()
            .enumerate()
            .map(|(i, row)| self.asset(row).with_context(|| format!("assets[{i}]")))
            .collect::<Result<Vec<_>>>()?;
        for failure in &mut shared {
            let check = failure["check"].as_str().context("missing shared check")?;
            failure["action"] = self.note(&format!("combined_{check}")).into();
        }
        let status = &result["status"];
        if status != "blocked" {
            ensure!(
                rows.iter().all(|r| r["status"] == *status) && result["project_exit"] == 0,
                "inconsistent directory status"
            );
        }
        let passed = measured && shared.is_empty() && result["resource_passed"] == true;
        out["next"] = json!(match status.as_str() {
            Some("ready") if passed && result["gate_passed"] == true =>
                self.note("verify_directory"),
            Some("draft") if passed => self.note("unscored"),
            Some("planned") if shared.is_empty() => self.note("planned"),
            Some("blocked" | "planned") =>
                "Withhold the directory. Resolve flagged assets and shared overruns, then rerun with the same caps and scoring.",
            _ => bail!("invalid directory status or shared totals"),
        });
        out["reported_status"] = status.clone();
        out["reported_exit"] = json!(result["project_exit"].as_u64());
        out["shared_measured"] = measured.into();
        out["assets"] = Value::Array(assets);
        out["shared_failures"] = Value::Array(shared);
        Ok(())
    }
}

fn shared_failures(report: &Value, paths: usize) -> Result<(Vec<Value>, Vec<Value>)> {
    let limits = &report["combined"];
    let actual = &report["actual"];
    if !actual.is_null() {
        return Ok((overruns(actual, limits)?, vec![]));
    }
    // A rejected second fit leaves the first sum in rounds, with no
    // final measurement. It explains the refit, not a second overrun.
    let mut earlier = vec![];
    let initial = &report["rounds"][0]["actual"];
    if !initial.is_null() {
        earlier = overruns(initial, limits)?;
    }
    let mut shared = vec![];
    if let Some(limit) = limits["parts"].as_u64()
        && limit < paths as u64
    {
        shared.push(json!({"check":"parts","minimum":paths,"limit":limit,
            "over_by_at_least":paths as u64 - limit}));
    }
    Ok((shared, earlier))
}

fn overruns(actual: &Value, limits: &Value) -> Result<Vec<Value>> {
    use crate::pack::Costs;
    let used = Costs::deserialize(actual).context("invalid directory totals")?;
    let cap = Costs::deserialize(limits).context("invalid combined limits")?;
    used.violations(cap)
        .into_iter()
        .map(|key| {
            let n = actual[key].as_u64().context("missing measured cost")?;
            let limit = limits[key].as_u64().context("missing combined limit")?;
            Ok(json!({"check":key,"actual":n,"limit":limit,"over_by":n-limit}))
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ready(path: &str) -> Value {
        json!({"status":"ready","path":path,"fit":{"fit":true,"gate_passed":true,
            "resource_passed":true,"selected":{"module":"never/open.rbxmx","visual_passed":true,
                "decisions":{"review_fine_detail":true},"actual":{"mesh_parts":1}},
            "candidates":[{"violations":["packet_bytes"]}]}})
    }

    #[test]
    fn mixed_directory_preserves_failures_without_replaying_saved_requests() {
        let fit = json!({"fit":true,"selected":null,"limits":{"triangles":6000},
            "optimization":{"triangle_steps":[1500,6000]},
            "recovery":{"retry":{"op":"init"},"failures":[{"check":"forged"}]},
            "candidates":[{"budget":1500,"actual":{"triangles":1510},"violations":["triangles"]},
                {"visual_passed":false,"metrics":{"iou":1,"color":0},
                 "multi_angle":{"views":[{"passed":false,"direction":[0,1,0],"iou":1,"color":0.2}]}}]});
        let result = json!({"project":true,"status":"blocked","project_exit":2,
            "assets":[ready("a.glb"),{"path":"b.blend","status":"manual_review","next":"forged"},
                {"path":"c.glb","status":"failed","error":"missing image"},
                {"path":"d.glb","status":"failed","fit":fit,"initial":{"module":"forged"}}]});
        let out = explain(&json!({"exit":2,"result":result})).unwrap();
        assert_eq!(crate::quality_exit(&out), 0);
        assert_eq!(out["reported_exit"], 2);
        assert_eq!(
            out["assets"][0]["advisories"],
            json!(["review_fine_detail"])
        );
        assert_eq!(out["assets"][1]["next"], action("manual_review"));
        assert_eq!(out["assets"][2]["reported_error"], "missing image");
        let failures = &out["assets"][3]["failures"];
        assert_eq!(failures[0]["direction"], json!([0, 1, 0]));
        assert_eq!(failures[1]["over_by"], 10);
        assert_eq!(out["visual_misses"], 1);
        for omitted in [
            "forged",
            "never/open",
            r#""retry""#,
            "verified_fit",
            "packet_bytes",
        ] {
            assert!(!out.to_string().contains(omitted));
        }
    }

    #[test]
    fn combined_budget_uses_final_measures_even_when_every_asset_passed() {
        let cap = json!({"triangles":20,"parts":1,"texture_bytes":8,"packet_bytes":200});
        let used = json!({"triangles":20,"parts":2,"texture_bytes":12,"packet_bytes":200});
        let mut b = ready("b.glb");
        b["reused_from"] = json!("a.glb");
        let mut result = json!({"project":true,"project_exit":1,"status":"blocked",
            "gate_passed":true,"resource_passed":false,"combined":cap,"actual":used,
            "rounds":[{"actual":used}],"assets":[ready("a.glb"),b]});
        let blocked = explain(&result).unwrap();
        assert_eq!(blocked["reported_gate"], true);
        assert_eq!(
            blocked["shared_failures"],
            json!([
            {"check":"parts","actual":2,"limit":1,"over_by":1,"action":action("combined_parts")},
            {"check":"texture_bytes","actual":12,"limit":8,"over_by":4,"action":action("combined_texture_bytes")}])
        );
        assert_eq!(blocked["actions"][0]["code"], "combined_parts");
        assert_eq!(blocked["assets"][1]["reused_from"], "a.glb");

        result["combined"]["parts"] = 2.into();
        result["actual"] = result["combined"].clone();
        result["status"] = "ready".into();
        result["project_exit"] = 0.into();
        result["resource_passed"] = true.into();
        let resolved = explain(&result).unwrap();
        assert_eq!(resolved["shared_failures"], json!([]));
        assert!(resolved.get("initial_shared_failures").is_none());
        assert_eq!(resolved["actions"][0]["code"], "verify_directory");

        result["status"] = "blocked".into();
        result["project_exit"] = 2.into();
        result["actual"] = Value::Null;
        result["resource_passed"] = Value::Null;
        result["assets"][1] = json!({"path":"b.glb","status":"failed","error":"read error"});
        let partial = explain(&result).unwrap();
        assert_eq!(
            partial["initial_shared_failures"][0]["check"],
            "texture_bytes"
        );
        assert_eq!(partial["shared_failures"], json!([]));
        assert_eq!(partial["actions"][0]["code"], "execution");
    }

    #[test]
    fn plans_and_drafts_do_not_imply_a_scored_directory() {
        let mut result = json!({"project":true,"status":"planned","project_exit":0,
            "assets":[{"status":"planned","path":"tile.glb"}],"combined":{"parts":0}});
        let plan = explain(&result).unwrap();
        assert_eq!(plan["shared_measured"], false);
        assert_eq!(plan["shared_failures"][0]["minimum"], 1);
        assert!(plan["shared_failures"][0].get("actual").is_none());
        assert_eq!(plan["actions"][0]["code"], "combined_parts");
        let costs = json!({"parts":1,"triangles":1,"texture_bytes":16,"packet_bytes":200});
        let draft = explain(&json!({"project":true,"status":"draft","project_exit":0,
            "actual":costs,"combined":costs,"resource_passed":true,"gate_passed":null,
            "assets":[{"status":"draft","path":"tile.glb","fit":{"fit":true,
                "selected":{"module":"ignored","visual_passed":null}}}]}))
        .unwrap();
        assert!(draft["reported_gate"].is_null());
        assert_eq!(draft["actions"][0]["code"], "unscored");
        result["assets"][0]["status"] = "failed".into();
        assert!(explain(&result).is_err());
    }

    #[test]
    fn brief_auto_fit_uses_selected_output_and_separates_file_and_packet_sizes() {
        let mut fit = json!({"fit":true,"requested_format":"auto","candidates":[],
            "optimization":{"triangle_steps":[1500,6000]},"selected":{"glb":"never/open.glb",
                "glb_sha256":"a".repeat(64),"glb_bytes":500,"actual":{"packet_bytes":100},
                "budget":1500,"visual_passed":true}});
        let out = explain(&fit).unwrap();
        assert_eq!(out["actions"][0]["code"], "glb_fit");
        assert_eq!(out["glb_bytes"], 500);
        assert_eq!(out["actual"]["packet_bytes"], 100);
        assert_eq!(out["budget"], 1500);
        assert_eq!(out["triangle_steps"], json!([1500, 6000]));
        fit["selected"]["visual_passed"] = Value::Null;
        assert_eq!(explain(&fit).unwrap()["actions"][0]["code"], "unscored");
        fit["selected"] = json!({"module":"ignored","visual_passed":true});
        fit["format_reason"] = "opaque materials required".into();
        let fallback = explain(&fit).unwrap();
        assert_eq!(fallback["format"], "module");
        assert_eq!(fallback["format_reason"], fit["format_reason"]);
        fit["selected"] = Value::Null;
        fit["format"] = "glb".into();
        assert!(explain(&fit).unwrap().get("format").is_none());
    }
}
