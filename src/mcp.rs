//! Local, single-client MCP server. The root is a trusted workspace, not a sandbox.
use super::*;
use serde_json::{Value, json, value::RawValue};
use std::io::{BufRead, Read};
use std::sync::LazyLock;

const VERSIONS: [&str; 3] = ["2025-11-25", "2025-06-18", "2025-03-26"];
const MAX_LINE: u64 = 64 * 1024;

use crate::automation::local;

fn check_fit(root: &Path, spec: &fit::Fit, ext: &str) -> Result<()> {
    local(root, &spec.input, ext)?;
    if let Some(path) = &spec.reference {
        local(root, path, "png")?;
    }
    Ok(())
}
pub(crate) fn outputs(root: &Path) -> Result<()> {
    let runs = root.join("runs");
    match fs::symlink_metadata(&runs) {
        Ok(meta) => ensure!(
            meta.is_dir() && runs.canonicalize()? == runs,
            "runs must be a real directory under root"
        ),
        Err(e) if e.kind() == io::ErrorKind::NotFound => (),
        Err(e) => return Err(e.into()),
    }
    Ok(())
}
const TOOLS: &[(&str, &str, bool)] = &[
    (
        "fit",
        "Fit a trusted GLB into a mobile Roblox module or static GLB. Use plan=true before building. Report decision.visual_risks separately from the gate.",
        false,
    ),
    (
        "optimize",
        "Optimize a prop or a folder of GLBs with shared limits. Use format=auto for Studio, plan=true to check inputs, out for verified delivery. Read decision.status and per-asset advisories.",
        false,
    ),
    (
        "timeline",
        "Read the saved pose frame, range, step and native FPS of a trusted local .blend. Returns the frame range for export. Timing is inherited automatically.",
        true,
    ),
    (
        "inspect",
        "Read static GLB geometry, material and import diagnostics.",
        true,
    ),
    (
        "repair",
        "Conservatively repair a GLB to a new file beside the source.",
        false,
    ),
    (
        "compare",
        "Score an opaque PNG candidate against an independent reference.",
        true,
    ),
    (
        "verify",
        "Verify one compiled module or exported GLB and optional SHA-256. For an approved GLB or module manifest use brc_handoff.",
        true,
    ),
    (
        "explain",
        "Explain a fit, folder response or manifest and suggest a next step.",
        true,
    ),
    (
        "handoff",
        "Batch verify a GLB or module manifest by SKU, path and SHA-256. Audit exact paths by default. Compare with a previous manifest using against. Optionally save verdicts to a new file, or search approved directories and stage verified copies. Exit 1 still returns per-item results.",
        false,
    ),
    (
        "pack_diff",
        "Compare two pack specification files without building. Check the pack name, ordered placements, yaw, LOD distance, collision settings and caps before revising a scene.",
        true,
    ),
    (
        "doctor",
        "Check the installation and local project configuration.",
        true,
    ),
    (
        "profiles",
        "List local brc.json budgets or built-in defaults before choosing an optimization target. Read-only.",
        true,
    ),
    (
        "pack",
        "Fit one scene of repeated static GLBs to a shared budget. Use brc_pack_diff for revisions to saved specifications.",
        false,
    ),
    (
        "fit_batch",
        "Fit up to 64 trusted GLBs with individual budgets in request order. Build only.",
        false,
    ),
    (
        "fit_blend",
        "Evaluate a trusted local .blend at its saved frame using headless Blender. Use plan=true first.",
        false,
    ),
];

pub(super) fn tool_names() -> impl Iterator<Item = String> {
    TOOLS.iter().map(|(op, _, _)| format!("brc_{op}"))
}

fn tools() -> Value {
    Value::Array(TOOLS.iter().zip(tool_names()).map(|(&(op,description,read_only),name)|{
        let mut schema=match op{
            "fit"=>fit::schema(true),
            "optimize"=>json!({"type":"object","additionalProperties":false,"required":["input"],
                "properties":{"input":{"type":"string","description":"Relative GLB file or folder, or a trusted .blend for format glb or auto"},
                    "format":fit::format_schema(),
                    "preserve_structure":fit::structure_schema(),
                    "combined":{"type":"string","description":"Optional relative JSON path to shared limits and weights for a folder."},
                    "compact_reply":{"type":"boolean","description":"With out on a folder, return short asset rows and save the detailed result at delivery.report on success."},
                    "out":{"type":"string","description":"New relative folder for verified outputs and handoff.json. Incompatible with fast."},
                    "profile":{"type":"string","minLength":1,"description":"Exact profile name in the root brc.json. Conflicts with target."},
                    "target":{"type":"string","enum":ops::TARGETS,"description":"Defaults to roblox-mobile. roblox-auto tries increasing triangle ceilings and checks extra GLB views. Conflicts with profile. Auto requires visual scoring."},
                    "probe_recovery":{"type":"boolean","description":"Measure up to eight alternatives after rejection without publishing a module."},
                    "fast":{"type":"boolean","description":"Draft without visual scoring. Keeps all resource limits. Conflicts with reference and multi_angle."},
                    "multi_angle":{"type":"boolean","description":"Require five extra opaque source views. Conflicts with fast and reference."},
                    "plan":{"type":"boolean"},"reference":{"type":"string","description":"Optional relative opaque PNG path"}}}),
            "fit_blend"=>{
                let mut schema=fit::schema(true);
                schema["properties"]["input"]["description"]=json!("Relative path to a trusted .blend under the server root");
                if let Some(fields)=schema["properties"].as_object_mut(){
                    fields.remove("adaptive");
                    fields.remove("preserve_structure");
                    fields.remove("bake_normals");
                    fields.remove("multi_angle");
                    fields.remove("probe_recovery");
                }
                schema
            }
            "handoff"=>automation::handoff::schema(),
            "pack_diff"=>json!({"type":"object","additionalProperties":false,"required":["input","against"],
                "properties":{"input":{"type":"string","description":"Revised pack JSON path"},
                  "against":{"type":"string","description":"Earlier pack JSON path"}}}),
            "pack"=>pack::schema(),
            "fit_batch"=>{
                let mut spec=fit::schema(true);
                spec["properties"]["plan"]=json!({"const":false});
                json!({"type":"object","additionalProperties":false,"required":["jobs"],
                    "properties":{"jobs":{"type":"array","minItems":1,"maxItems":64,"items":spec}}})
            }
            _=>automation::schema(op)
        };
        if matches!(op,"fit"|"fit_blend"|"optimize") {
            schema["properties"]["full_plan"]=json!({"type":"boolean","description":"For one file with plan=true, include all candidate jobs. Folders support counts only."});
        }
        json!({"name":name,"description":description,"inputSchema":schema,
          "annotations":{"readOnlyHint":read_only,"destructiveHint":false,"idempotentHint":read_only,"openWorldHint":false}})
    }).collect())
}

fn call(root: &Path, op: &str, args: &serde_json::Map<String, Value>) -> Result<Value> {
    ensure!(
        args.get("op").is_none(),
        "tool name already specifies the operation"
    );
    if matches!(op, "fit" | "fit_blend" | "optimize") && args.contains_key("full_plan") {
        ensure!(
            args.get("plan") == Some(&Value::Bool(true)),
            "full_plan requires plan=true"
        );
        let mut request = args.clone();
        let full = request
            .remove("full_plan")
            .and_then(|v| v.as_bool())
            .context("full_plan must be boolean")?;
        return build_plan(root, op, &request, full);
    }
    build_plan(root, op, args, false)
}

fn build_plan(
    root: &Path,
    op: &str,
    args: &serde_json::Map<String, Value>,
    full: bool,
) -> Result<Value> {
    let mut result = execute(root, op, args)?;
    ensure!(
        !(full && result["project"] == true),
        "full_plan requires a single file"
    );
    summarize_plan(&mut result, full)?;
    Ok(result)
}

pub(crate) fn summarize_plan(result: &mut Value, full: bool) -> Result<()> {
    if let Some(plan) = result.get_mut("plan").and_then(Value::as_object_mut)
        && let Some(jobs) = plan.get("jobs").and_then(Value::as_array)
    {
        let count = jobs.len();
        let route = jobs.first().context("missing plan jobs")?["route"].clone();
        plan.insert("route".into(), route);
        plan.insert("job_count".into(), json!(count));
        plan.insert(
            "pending".into(),
            json!(["import", "build", "resource_checks", "verification"]),
        );
        if !full {
            plan.remove("jobs");
        }
    }
    Ok(())
}

fn execute(root: &Path, op: &str, args: &serde_json::Map<String, Value>) -> Result<Value> {
    match op {
        "optimize" => {
            ensure!(
                !(args.contains_key("profile") && args.contains_key("target"))
                    && args.keys().all(|k| matches!(
                        k.as_str(),
                        "input"
                            | "format"
                            | "out"
                            | "compact_reply"
                            | "combined"
                            | "target"
                            | "profile"
                            | "plan"
                            | "reference"
                            | "probe_recovery"
                            | "preserve_structure"
                            | "fast"
                            | "multi_angle"
                    )),
                "expected input, optional profile or target, format, preserve_structure, out, compact_reply, combined, plan, fast, probe_recovery, multi_angle and reference"
            );
            let input = Path::new(
                args.get("input")
                    .and_then(Value::as_str)
                    .context("missing input")?,
            );
            let blend = matches!(
                args.get("format").and_then(Value::as_str),
                Some("glb" | "auto")
            ) && input
                .extension()
                .is_some_and(|s| s.eq_ignore_ascii_case("blend"));
            let folder = !input.as_os_str().is_empty()
                && !input.to_string_lossy().contains(':')
                && input.components().all(|c| {
                    matches!(
                        c,
                        std::path::Component::Normal(_) | std::path::Component::CurDir
                    )
                })
                && root.join(input).is_dir();
            if folder {
                // project::discover additionally rejects redirects along every input path.
                ensure!(
                    root.join(input).canonicalize()?.starts_with(root),
                    "directory outside workspace"
                );
            } else {
                local(root, input, if blend { "blend" } else { "glb" })?;
            }
            if let Some(path) = args.get("combined") {
                local(
                    root,
                    Path::new(path.as_str().context("expected combined limits path")?),
                    "json",
                )?;
            }
            if let Some(path) = args.get("reference") {
                local(
                    root,
                    Path::new(path.as_str().context("expected reference path")?),
                    "png",
                )?;
            }
            if root.join("brc.json").is_symlink() || root.join("brc.json").try_exists()? {
                local(root, Path::new("brc.json"), "json")?;
            }
            if args.get("plan") != Some(&Value::Bool(true)) {
                outputs(root)?;
            }
            let mut request = Value::Object(args.clone());
            request["op"] = json!("optimize");
            if !args.contains_key("profile") && !args.contains_key("target") {
                request["target"] = json!("roblox-mobile");
            }
            request["brief"] = json!(true);
            ops::run(&request)
        }
        "fit" | "fit_blend" => {
            let spec: fit::Fit = serde_json::from_value(Value::Object(args.clone()))?;
            check_fit(root, &spec, if op == "fit" { "glb" } else { "blend" })?;
            if !spec.plan {
                outputs(root)?
            }
            spec.run(true)
        }
        "handoff" => automation::handoff::request(Some(root), &Value::Object(args.clone())),
        "pack_diff" => {
            ensure!(args.len() == 2, "expected input and against");
            let plan = |key: &str| -> Result<Value> {
                let path = Path::new(
                    args.get(key)
                        .and_then(Value::as_str)
                        .context("expected input and against paths")?,
                );
                local(root, path, "json")?;
                let mut spec = ops::pack_spec(path)?;
                spec["plan"] = json!(true);
                // Reuse pack's MCP root checks for every nested GLB.
                execute(root, "pack", spec.as_object().unwrap())
            };
            let old = plan("against")?;
            let new = plan("input")?;
            Ok(json!({"op":"pack_diff","diff":pack::diff(&old,&new),
                "name":new["name"],"limits":new["limits"],"collision_boxes":new["collision_boxes"],
                "lod_distance":new["lod_distance"],"visual":new["visual"],
                "placement_columns":new["plan"]["placement_columns"],"placements":new["placements"],
                "required_collision_parts":new["required_collision_parts"],"part_blocker":new["part_blocker"]}))
        }
        "fit_batch" => {
            let jobs = args
                .get("jobs")
                .and_then(Value::as_array)
                .context("missing jobs array")?;
            ensure!(
                args.len() == 1 && (1..=64).contains(&jobs.len()),
                "expected only 1..64 jobs"
            );
            let mut specs = Vec::with_capacity(jobs.len());
            for job in jobs {
                ensure!(job.is_object(), "each job needs named arguments");
                let spec = serde_json::from_value(job.clone())?;
                check_fit(root, &spec, "glb")?;
                specs.push(spec);
            }
            outputs(root)?;
            fit::run_batch(specs.into_iter().map(Ok), Instant::now())
        }
        _ => {
            let mut request = Value::Object(args.clone());
            request["op"] = json!(op);
            if op == "pack" {
                let assets = args
                    .get("assets")
                    .and_then(Value::as_array)
                    .context("missing assets array")?;
                ensure!((1..=64).contains(&assets.len()), "expected 1..64 assets");
                let plan = args.get("plan") == Some(&Value::Bool(true));
                // Check each exact spelling once per plan, independently for each revision.
                let mut checked = std::collections::HashSet::new();
                for entry in assets {
                    let input = entry["input"].as_str().context("missing input")?;
                    if !plan || checked.insert(input) {
                        local(root, Path::new(input), "glb")?;
                    }
                }
                if !plan {
                    outputs(root)?
                }
                pack::run(&request)
            } else {
                automation::run(&request, Some(root))
            }
        }
    }
}

/// Summarize the existing verdict, never rescore a candidate or infer approval from exit 0.
pub(crate) fn build_decision(report: &Value) -> Value {
    if report["project"] == true {
        let status = match report["status"].as_str() {
            Some("ready") => "passed",
            Some("planned") => "planned",
            Some("draft") => "unscored",
            _ => "blocked",
        };
        let mut blockers = Vec::new();
        if report["resource_passed"] == false {
            blockers.push("resources");
        }
        if report["gate_passed"] == false {
            blockers.push("visual");
        }
        if report["assets"].as_array().is_some_and(|rows| {
            rows.iter()
                .any(|r| matches!(r["status"].as_str(), Some("manual_review" | "failed")))
        }) {
            blockers.push("assets");
        }
        let details = if report["compact_reply"] == true {
            "assets[].advisories and delivery.report"
        } else {
            "assets[].decision"
        };
        return json!({"status":status,"blockers":blockers,"advisories":[],"details":details});
    }
    let selected = &report["selected"];
    let mut blockers = Vec::new();
    if report["resource_passed"] == false {
        blockers.push("resources");
    }
    if report["gate_passed"] == false {
        blockers.push("visual");
    }
    let status = if !blockers.is_empty() {
        "blocked"
    } else if report["plan"].is_object() {
        "planned"
    } else if report["gate_passed"] == true
        && report["resource_passed"] == true
        && (selected["module"].is_string() || selected["glb"].is_string())
    {
        "passed"
    } else {
        "unscored"
    };

    let mut advisories = Vec::new();
    if report["visual"] == "coverage_control" && selected["brightness"]["passed"] == false {
        advisories.push("brightness_failed");
    }
    for flag in [
        "review_fine_detail",
        "review_other_angles",
        "review_transparency",
        "review_emission",
    ] {
        if selected["decisions"][flag] == true {
            advisories.push(flag);
        }
    }
    let mut decision = json!({"status": status, "active_visual": report["visual"],
           "blockers": blockers, "advisories": advisories});
    if let Some(risks) = selected["decisions"].get("visual_risks") {
        decision["visual_risks"] = risks.clone();
    }
    decision
}

fn summarize_build(op: &str, reply: &mut Value) {
    // Invalid requests keep the original exit-2 error without a fabricated result.
    let Some(report) = reply.get_mut("result") else {
        return;
    };
    match op {
        "fit" | "fit_blend" | "optimize" | "pack" => {
            report["decision"] = build_decision(report);
        }
        "fit_batch" => {
            if let Some(rows) = report["fits"].as_array_mut() {
                for row in rows {
                    summarize_build("fit", row);
                }
            }
        }
        _ => {}
    }
}

#[derive(Serialize)]
#[serde(untagged)]
enum Reply {
    Json(Value),
    // Keep the same key order as the JSON Value envelope.
    Catalog {
        id: Value,
        jsonrpc: &'static str,
        result: &'static RawValue,
    },
}

fn error(id: &Value, code: i32, message: &str) -> Reply {
    Reply::Json(json!({"jsonrpc":"2.0","id":id,"error":{"code":code,"message":message}}))
}

#[derive(Default)]
enum State {
    #[default]
    New,
    Pending,
    Ready,
}

fn handle(root: &Path, state: &mut State, mut msg: Value) -> Option<Reply> {
    let id = msg.get_mut("id").map(Value::take);
    if msg["jsonrpc"] != "2.0"
        || !msg["method"].is_string()
        || id
            .as_ref()
            .is_some_and(|id| !(id.is_string() || id.is_i64() || id.is_u64()))
    {
        return Some(error(&Value::Null, -32600, "Invalid request"));
    }
    let method = msg["method"].as_str()?;
    let params = &msg["params"];
    let Some(id) = id else {
        if method == "notifications/initialized" && matches!(state, State::Pending) {
            *state = State::Ready;
        }
        return None;
    };
    let result = match method {
        "ping" => json!({}),
        "initialize" if matches!(state, State::New) => {
            let Some(version) = params["protocolVersion"].as_str() else {
                return Some(error(&id, -32602, "Missing protocolVersion"));
            };
            *state = State::Pending;
            json!({"protocolVersion":if VERSIONS.contains(&version){version}else{VERSIONS[0]},
                "capabilities":{"tools":{}},"serverInfo":{"name":"brc","version":env!("CARGO_PKG_VERSION")}})
        }
        _ if !matches!(state, State::Ready) => {
            return Some(error(&id, -32002, "Initialize the server first"));
        }
        "tools/list" => {
            // Only the static schemas are shared across requests and protocol versions.
            static CATALOG: LazyLock<Box<RawValue>> = LazyLock::new(|| {
                #[derive(Serialize)]
                struct Catalog {
                    tools: Value,
                }
                serde_json::value::to_raw_value(&Catalog { tools: tools() })
                    .expect("tool schemas are JSON values")
            });
            return Some(Reply::Catalog {
                id,
                jsonrpc: "2.0",
                result: &CATALOG,
            });
        }
        "tools/call" => {
            let Some(op) = params["name"]
                .as_str()
                .and_then(|n| n.strip_prefix("brc_"))
                .filter(|op| TOOLS.iter().any(|(name, _, _)| name == op))
            else {
                return Some(error(&id, -32602, "Unknown tool"));
            };
            let empty = json!({});
            let args = if matches!(op, "doctor" | "profiles") && params.get("arguments").is_none() {
                &empty
            } else {
                &params["arguments"]
            };
            let Some(args) = args.as_object() else {
                return Some(error(&id, -32602, "Expected named arguments"));
            };
            let mut reply = envelope(call(root, op, args));
            summarize_build(op, &mut reply);
            json!({"isError":reply["exit"]!=0,"structuredContent":reply,
                "content":[{"type":"text","text":reply.to_string()}]})
        }
        _ => return Some(error(&id, -32601, "Unknown method")),
    };
    Some(Reply::Json(
        json!({"jsonrpc":"2.0","id":id,"result":result}),
    ))
}

pub(super) fn serve(root: &Path) -> Result<()> {
    let root = root.canonicalize()?;
    std::env::set_current_dir(&root)?;
    let mut state = State::New;
    let mut input = io::stdin().lock();
    let mut output = io::stdout().lock();
    let mut line = Vec::new();
    loop {
        line.clear();
        let size = input
            .by_ref()
            .take(MAX_LINE + 1)
            .read_until(b'\n', &mut line)?;
        if size == 0 {
            break;
        }
        let message = if size as u64 > MAX_LINE {
            if !line.ends_with(b"\n") {
                input.skip_until(b'\n')?;
            }
            Some(error(&Value::Null, -32600, "Request exceeds 64 KiB"))
        } else {
            match ops::parse(&line) {
                Ok(msg) => handle(&root, &mut state, msg),
                Err(_) => Some(error(&Value::Null, -32700, "Parse error")),
            }
        };
        if let Some(reply) = message {
            serde_json::to_writer(&mut output, &reply)?;
            writeln!(output)?;
            output.flush()?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn catalog_reuses_string_id_and_preserves_wire_bytes() {
        let mut state = State::Ready;
        let msg = json!({"jsonrpc":"2.0","method":"tools/list","id":"A\"\n\\é"});
        let original = msg["id"].as_str().unwrap().as_ptr();
        let expected = json!({"id":msg["id"],"jsonrpc":"2.0","result":{"tools":tools()}});
        let reply = handle(Path::new("."), &mut state, msg).unwrap();
        let Reply::Catalog { id, .. } = &reply else {
            panic!("expected tool catalog");
        };
        assert_eq!(id.as_str().unwrap().as_ptr(), original);
        assert_eq!(serde_json::to_string(&reply).unwrap(), expected.to_string());
    }

    #[test]
    fn coverage_pass_keeps_brightness_and_review_flags_advisory() {
        let mut report = json!({
            "visual": "coverage_control", "resource_passed": true, "gate_passed": true,
            "selected": {"module": "Scene.rbxmx", "brightness": {"passed": false},
                "decisions": {"review_fine_detail": true, "review_other_angles": false,
                              "review_transparency": true, "normal_transfer": true}},
            "candidates": [{"violations": ["triangles"], "visual_passed": false}]
        });
        assert_eq!(
            build_decision(&report),
            json!({
                "status":"passed", "active_visual":"coverage_control", "blockers":[],
                "advisories":["brightness_failed","review_fine_detail","review_transparency"]
            })
        );
        report["selected"]["brightness"]["passed"] = Value::Null;
        assert_eq!(
            build_decision(&report)["advisories"],
            json!(["review_fine_detail", "review_transparency"])
        );
        report["selected"]["decisions"] = json!({"review_emission":true});
        assert_eq!(
            build_decision(&report)["advisories"],
            json!(["review_emission"])
        );
    }

    #[test]
    fn failed_candidates_do_not_override_the_active_gate() {
        let mut report = json!({
            "visual":"compiler_control","resource_passed":true,"gate_passed":false,
            "selected":null, "candidates":[{"brightness":{"passed":false}}]
        });
        assert_eq!(
            build_decision(&report),
            json!({
                "status":"blocked","active_visual":"compiler_control","blockers":["visual"],"advisories":[]
            })
        );
        report["resource_passed"] = json!(false);
        assert_eq!(
            build_decision(&report)["blockers"],
            json!(["resources", "visual"])
        );
        report["gate_passed"] = Value::Null;
        assert_eq!(build_decision(&report)["blockers"], json!(["resources"]));
    }
}
