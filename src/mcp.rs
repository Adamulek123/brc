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
fn outputs(root: &Path) -> Result<()> {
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
        "Fit a trusted GLB into a mobile Roblox module. Use plan=true before building.",
        false,
    ),
    (
        "optimize",
        "Optimize a static GLB using a named project profile or the default mobile budget. Use profile for brc.json budgets and plan=true first.",
        false,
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
        "Check a compiled scene packet, embedded player and optional whole-file SHA-256.",
        true,
    ),
    (
        "explain",
        "Explain a fit response or manifest and suggest a next step.",
        true,
    ),
    ("doctor", "Check this local compiler installation.", true),
    (
        "pack",
        "Fit one scene containing repeated placements of trusted static GLBs to a shared budget.",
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
        let schema=match op{
            "fit"=>fit::schema(true),
            "optimize"=>json!({"type":"object","additionalProperties":false,"required":["input"],
                "properties":{"input":{"type":"string","description":"Relative GLB path"},
                    "profile":{"type":"string","minLength":1,"description":"Exact profile name in the root brc.json. Omit for the standard mobile target."},
                    "fast":{"type":"boolean","description":"Draft without visual scoring. Keeps all resource limits. Conflicts with reference and multi_angle."},
                    "multi_angle":{"type":"boolean","description":"Require five extra opaque source views. Conflicts with fast and reference."},
                    "plan":{"type":"boolean"},"reference":{"type":"string","description":"Optional relative opaque PNG path"}}}),
            "fit_blend"=>{
                let mut schema=fit::schema(true);
                schema["properties"]["input"]["description"]=json!("Relative path to a trusted .blend under the server root");
                if let Some(fields)=schema["properties"].as_object_mut(){
                    fields.remove("adaptive");
                    fields.remove("bake_normals");
                    fields.remove("multi_angle");
                }
                schema
            }
            "pack"=>pack::schema(),
            "fit_batch"=>{
                let mut spec=fit::schema(true);
                spec["properties"]["plan"]=json!({"const":false});
                json!({"type":"object","additionalProperties":false,"required":["jobs"],
                    "properties":{"jobs":{"type":"array","minItems":1,"maxItems":64,"items":spec}}})
            }
            _=>automation::schema(op)
        };
        json!({"name":name,"description":description,"inputSchema":schema,
          "annotations":{"readOnlyHint":read_only,"destructiveHint":false,"idempotentHint":read_only,"openWorldHint":false}})
    }).collect())
}

fn call(root: &Path, op: &str, args: &serde_json::Map<String, Value>) -> Result<Value> {
    ensure!(
        args.get("op").is_none(),
        "tool name already specifies the operation"
    );
    match op {
        "optimize" => {
            ensure!(
                args.keys().all(|k| matches!(
                    k.as_str(),
                    "input" | "profile" | "plan" | "reference" | "fast" | "multi_angle"
                )),
                "expected input, optional profile, plan, fast, multi_angle and reference"
            );
            local(
                root,
                Path::new(
                    args.get("input")
                        .and_then(Value::as_str)
                        .context("missing input")?,
                ),
                "glb",
            )?;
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
            if !args.contains_key("profile") {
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
                for entry in assets {
                    local(
                        root,
                        Path::new(entry["input"].as_str().context("missing input")?),
                        "glb",
                    )?;
                }
                if args.get("plan") != Some(&Value::Bool(true)) {
                    outputs(root)?
                }
                pack::run(&request)
            } else {
                automation::run(&request, Some(root))
            }
        }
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

fn handle(root: &Path, state: &mut State, msg: Value) -> Option<Reply> {
    let id = &msg["id"];
    if msg["jsonrpc"] != "2.0"
        || !msg["method"].is_string()
        || (msg.get("id").is_some() && !(id.is_string() || id.is_i64() || id.is_u64()))
    {
        return Some(error(&Value::Null, -32600, "Invalid request"));
    }
    let method = msg["method"].as_str()?;
    let params = &msg["params"];
    if msg.get("id").is_none() {
        if method == "notifications/initialized" && matches!(state, State::Pending) {
            *state = State::Ready;
        }
        return None;
    }
    let result = match method {
        "ping" => json!({}),
        "initialize" if matches!(state, State::New) => {
            let Some(version) = params["protocolVersion"].as_str() else {
                return Some(error(id, -32602, "Missing protocolVersion"));
            };
            *state = State::Pending;
            json!({"protocolVersion":if VERSIONS.contains(&version){version}else{VERSIONS[0]},
                "capabilities":{"tools":{}},"serverInfo":{"name":"brc","version":env!("CARGO_PKG_VERSION")}})
        }
        _ if !matches!(state, State::Ready) => {
            return Some(error(id, -32002, "Initialize the server first"));
        }
        "tools/list" => {
            // Only the static schemas are shared across requests and protocol versions.
            static CATALOG: LazyLock<Box<RawValue>> = LazyLock::new(|| {
                serde_json::value::to_raw_value(&json!({"tools":tools()}))
                    .expect("tool schemas are JSON values")
            });
            return Some(Reply::Catalog {
                id: id.clone(),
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
                return Some(error(id, -32602, "Unknown tool"));
            };
            let empty = json!({});
            let args = if op == "doctor" && params.get("arguments").is_none() {
                &empty
            } else {
                &params["arguments"]
            };
            let Some(args) = args.as_object() else {
                return Some(error(id, -32602, "Expected named arguments"));
            };
            let reply = envelope(call(root, op, args));
            json!({"isError":reply["exit"]!=0,"structuredContent":reply,
                "content":[{"type":"text","text":reply.to_string()}]})
        }
        _ => return Some(error(id, -32601, "Unknown method")),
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
