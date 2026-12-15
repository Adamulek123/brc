//! Local, single-client MCP server. The root is a trusted workspace, not a sandbox.
use super::*;
use serde_json::{Value, json};
use std::io::{BufRead, Read};

const VERSIONS: [&str; 3] = ["2025-11-25", "2025-06-18", "2025-03-26"];
const MAX_LINE: u64 = 64 * 1024;

fn local(root: &Path, path: &Path, extension: &str) -> Result<()> {
    ensure!(
        path.components().all(|c| matches!(
            c,
            std::path::Component::Normal(_) | std::path::Component::CurDir
        )) && path
            .extension()
            .is_some_and(|s| s.eq_ignore_ascii_case(extension))
            && !path.to_string_lossy().contains(':'),
        "expected relative .{extension} path without parent traversal"
    );
    let target = root.join(path).canonicalize()?;
    ensure!(
        target.starts_with(root) && target.is_file(),
        "file outside workspace or not a file"
    );
    Ok(())
}

fn call(root: &Path, args: &Value) -> Result<Value> {
    let spec: fit::Fit = serde_json::from_value(args.clone())?;
    local(root, &spec.input, "glb")?;
    if let Some(path) = &spec.reference {
        local(root, path, "png")?;
    }
    let runs = root.join("runs");
    if !spec.plan {
        match fs::symlink_metadata(&runs) {
            Ok(meta) => ensure!(
                meta.is_dir() && runs.canonicalize()? == runs,
                "runs must be a real directory under root"
            ),
            Err(e) if e.kind() == io::ErrorKind::NotFound => (),
            Err(e) => return Err(e.into()),
        }
    }
    spec.run(true)
}

fn error(id: &Value, code: i32, message: &str) -> Value {
    json!({"jsonrpc":"2.0","id":id,"error":{"code":code,"message":message}})
}

#[derive(Default)]
enum State {
    #[default]
    New,
    Pending,
    Ready,
}

fn handle(root: &Path, state: &mut State, msg: Value) -> Option<Value> {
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
        "tools/list" => json!({"tools":[{
            "name":"brc_fit","description":"Find a mobile Roblox module for a trusted local GLB. Use plan=true for read-only preflight. Builds write under runs. Check selected, violations and visual_passed.",
            "inputSchema":fit::schema(true),
            "annotations":{"readOnlyHint":false,"destructiveHint":false,"idempotentHint":false,"openWorldHint":false}
        }]}),
        "tools/call" => {
            if params["name"] != "brc_fit" || !params["arguments"].is_object() {
                return Some(error(id, -32602, "Expected brc_fit with named arguments"));
            }
            let reply = envelope(call(root, &params["arguments"]));
            json!({"isError":reply["exit"]!=0,"structuredContent":reply,
                "content":[{"type":"text","text":reply.to_string()}]})
        }
        _ => return Some(error(id, -32601, "Unknown method")),
    };
    Some(json!({"jsonrpc":"2.0","id":id,"result":result}))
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
            match serde_json::from_slice(&line) {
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
