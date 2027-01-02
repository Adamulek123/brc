//! Offline reports for positional optimize builds. Pixels come
//! from scoring and never feed back into candidate selection.
use anyhow::{Result, ensure};
use base64::{Engine as _, prelude::BASE64_STANDARD};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    cell::RefCell,
    fs::File,
    io::{self, Write},
    path::{Path, PathBuf},
};

/// Remember only a path created by this invocation, never one read from a reply.
#[derive(Default)]
pub(crate) struct Pending(Option<PathBuf>);

impl Pending {
    pub(crate) fn folder(&mut self, page: &str) -> Result<PathBuf> {
        crate::mcp::outputs(&std::env::current_dir()?.canonicalize()?)?;
        let dir = crate::output_dir(None)?;
        let path = dir.join("folder-report.html");
        if let Err(e) = write_page(&path, page) {
            let _ = std::fs::remove_dir(dir);
            return Err(e);
        }
        self.0 = Some(path.clone());
        Ok(path)
    }

    pub(crate) fn optimize(&mut self, fit: impl FnOnce() -> Result<Value>) -> Result<Value> {
        let (result, captures) = observe(fit);
        // In particular, never create runs/ for a policy or input error.
        let result = result?;
        let mut reply = json!({"exit":crate::quality_exit(&result)});
        reply["result"] = result;
        let published = captures.publish(&reply);
        Ok(self.attach(reply["result"].take(), published))
    }

    fn attach(&mut self, mut result: Value, published: Result<PathBuf>) -> Value {
        match published {
            Ok(path) => {
                result["asset_report"] = json!(path);
                self.0 = Some(path);
            }
            Err(e) => {
                let _ = writeln!(io::stderr().lock(), "Could not save asset report: {e:#}");
            }
        }
        result
    }

    pub(crate) fn discard(self) {
        if let Some(path) = self.0 {
            if let Err(e) = std::fs::remove_file(&path) {
                let _ = writeln!(
                    io::stderr().lock(),
                    "Could not remove {}: {e}",
                    path.display()
                );
            } else if let Some(dir) = path.parent() {
                let _ = std::fs::remove_dir(dir);
            }
        }
    }
}

#[derive(Default)]
struct Trial {
    evidence: String,
    pairs: Vec<Pair>,
}

struct Pair {
    direction: Option<[i32; 3]>,
    before: Vec<u8>,
    after: Vec<u8>,
}

#[derive(Default)]
pub(crate) struct Captures {
    trials: Vec<Trial>,
}

thread_local! {
    static ACTIVE: RefCell<Option<Captures>> = const { RefCell::new(None) };
}

/// Observe one synchronous fit at a time. Keep worker, MCP and batch calls outside.
pub(crate) fn observe<T>(fit: impl FnOnce() -> T) -> (T, Captures) {
    struct Reset(Option<Captures>);
    impl Drop for Reset {
        fn drop(&mut self) {
            ACTIVE.replace(self.0.take());
        }
    }
    let _reset = Reset(ACTIVE.replace(Some(Captures::default())));
    let result = fit();
    (result, ACTIVE.take().unwrap_or_default())
}

// A deferred passing refit can win after many more rejections. Once it
// exists, it supersedes the first scored failure. Keep at most two trials.
pub(crate) fn begin(dir: &Path, held: Option<&str>) {
    ACTIVE.with_borrow_mut(|state| {
        if let Some(state) = state {
            state
                .trials
                .retain(|t| !t.pairs.is_empty() && held.is_none_or(|p| t.evidence == p));
            state.trials.truncate(1);
            state.trials.push(Trial {
                evidence: dir.to_string_lossy().into_owned(),
                pairs: vec![],
            });
        }
    });
}

pub(crate) fn lit(before: &[[u8; 3]], after: &[[u8; 3]]) {
    ACTIVE.with_borrow_mut(|state| {
        if let Some(t) = state.as_mut().and_then(|s| s.trials.last_mut())
            && t.pairs.is_empty()
            && before.len() == 256 * 256
            && before.len() == after.len()
        {
            t.pairs.push(Pair {
                direction: None,
                before: before.as_flattened().to_vec(),
                after: after.as_flattened().to_vec(),
            });
        }
    });
}

pub(crate) fn angle(direction: [i32; 3], before: &[[u8; 4]], after: &[[u8; 4]]) {
    // The fourth channel is a 0/1 coverage bit. Preserve covered black faces.
    let rgba = |pixels: &[[u8; 4]]| {
        pixels
            .iter()
            .flat_map(|&[r, g, b, a]| [r, g, b, if a == 0 { 0 } else { 255 }])
            .collect()
    };
    ACTIVE.with_borrow_mut(|state| {
        if let Some(t) = state.as_mut().and_then(|s| s.trials.last_mut())
            && (1..=5).contains(&t.pairs.len())
            && before.len() == 512 * 512
            && before.len() == after.len()
        {
            t.pairs.push(Pair {
                direction: Some(direction),
                before: rgba(before),
                after: rgba(after),
            });
        }
    });
}

pub(crate) fn png_data(data: &[u8], angle: bool) -> Result<String> {
    let side = if angle { 512 } else { 256 };
    let mut bytes = vec![];
    let mut enc = png::Encoder::new(&mut bytes, side, side);
    enc.set_color(if angle {
        png::ColorType::Rgba
    } else {
        png::ColorType::Rgb
    });
    enc.set_compression(png::Compression::Fast);
    enc.write_header()?.write_image_data(data)?;
    Ok(BASE64_STANDARD.encode(bytes))
}

fn subject(reply: &Value) -> (Option<usize>, &Value) {
    let result = &reply["result"];
    if reply["exit"] == 0 {
        return (None, &result["selected"]);
    }
    let rows = result["candidates"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or_default();
    // Follow the compiler's cited failure even if we only retained pixels
    // for a different trial. A single recovery check is also unambiguous.
    let cited = |check: &Value| {
        usize::try_from(check["candidate"].as_u64()?)
            .ok()
            .filter(|&i| i < rows.len())
    };
    let index = cited(&result["diagnosis"])
        .or_else(
            || match result["recovery"]["failures"].as_array()?.as_slice() {
                [only] => cited(only),
                _ => None,
            },
        )
        .or_else(|| rows.iter().position(|r| r["metrics"].is_object()))
        .or_else(|| rows.iter().position(|r| r["actual"].is_object()))
        .or_else(|| (!rows.is_empty()).then_some(0));
    (index, index.map_or(&Value::Null, |i| &rows[i]))
}

impl Captures {
    // One pair per folder fit. Never substitute a different view or candidate
    // when the diagnosis names a failed angle that was not captured.
    pub(crate) fn comparison(&self, row: &Value, direction: &Value) -> Result<Option<[String; 2]>> {
        let Some(trial) = self.trials.iter().find(|t| row["evidence"] == t.evidence) else {
            return Ok(None);
        };
        let Some(pair) = trial
            .pairs
            .iter()
            .find(|p| json!(p.direction) == *direction)
        else {
            return Ok(None);
        };
        let angle = pair.direction.is_some();
        Ok(Some([
            png_data(&pair.before, angle)?,
            png_data(&pair.after, angle)?,
        ]))
    }

    fn publish(&self, reply: &Value) -> Result<PathBuf> {
        let result = &reply["result"];
        let selected = &result["selected"];
        let bytes = |file: &Value| {
            Path::new(file.as_str()?)
                .metadata()
                .ok()
                .filter(|m| m.is_file())
                .map(|m| m.len())
        };
        let output = bytes(&selected["glb"]).or_else(|| bytes(&selected["module"]));
        // Keep reports independent of rejected manifest cleanup.
        crate::mcp::outputs(&std::env::current_dir()?.canonicalize()?)?;
        let dir = crate::output_dir(None)?;
        let path = dir.join("asset-report.html");
        if let Err(error) = self.save(&path, reply, bytes(&result["input"]), output) {
            let _ = std::fs::remove_dir(dir);
            return Err(error);
        }
        Ok(path)
    }

    fn images(&self, row: &Value) -> Result<Vec<[String; 2]>> {
        let Some(t) = self.trials.iter().find(|t| row["evidence"] == t.evidence) else {
            return Ok(vec![]);
        };
        let mut images = vec![];
        for (i, pair) in t.pairs.iter().enumerate() {
            if let Some(dir) = pair.direction {
                if row["multi_angle"]["views"][i - 1]["direction"] != json!(dir) {
                    break;
                }
            } else if !row["metrics"].is_object() {
                break;
            }
            let angle = pair.direction.is_some();
            images.push([
                png_data(&pair.before, angle)?,
                png_data(&pair.after, angle)?,
            ]);
        }
        Ok(images)
    }

    fn html(
        &self,
        reply: &Value,
        input_bytes: Option<u64>,
        output_bytes: Option<u64>,
    ) -> Result<String> {
        let r = &reply["result"];
        ensure!(
            (reply["exit"] == 0 || reply["exit"] == 1) && r["fit"] == true && r["plan"].is_null(),
            "expected one completed optimize response"
        );
        let (trial, row) = subject(reply);
        #[derive(serde::Serialize)]
        #[serde(rename_all = "camelCase")]
        struct Model<'a> {
            original: String,
            limits: std::collections::BTreeMap<&'a str, String>,
            input_bytes: Option<u64>,
            output_bytes: Option<u64>,
            trial: Option<usize>,
            images: Vec<[String; 2]>,
        }
        let model = Model {
            // JSON.parse rounds u64 caps beyond 2^53. Keep the original text
            // and decimal limits for browsers without JSON reviver context.
            original: serde_json::to_string_pretty(reply)?,
            limits: r["limits"]
                .as_object()
                .into_iter()
                .flatten()
                .filter_map(|(k, v)| Some((k.as_str(), v.as_u64()?.to_string())))
                .collect(),
            input_bytes,
            output_bytes,
            trial,
            images: self.images(row)?,
        };
        page(
            "BRC asset report",
            &model,
            include_str!("../scripts/asset_report/report.js"),
            include_str!("../scripts/asset_report/style.css"),
        )
    }
}

pub(crate) fn page(
    title: &'static str,
    model: &impl serde::Serialize,
    script: &str,
    style: &str,
) -> Result<String> {
    // Prevent a path, material name or diagnostic from closing the data block.
    let data = serde_json::to_string(model)?.replace('<', "\\u003c");
    let script = script.replace("\r\n", "\n");
    let hash = BASE64_STANDARD.encode(Sha256::digest(script.as_bytes()));
    Ok(format!(
        r#"<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-{hash}'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>{style}</style></head>
<body><main id="report"><noscript>Enable local JavaScript to read this report or inspect the original JSON.</noscript></main>
<script type="application/json" id="data">{data}</script><script>{script}</script></body></html>"#
    ))
}

impl Captures {
    /// Create only in a fresh compiler-owned directory. A failed report never
    /// alters the fit verdict, the selected artifact or an existing report.
    fn save(
        &self,
        path: &Path,
        reply: &Value,
        input_bytes: Option<u64>,
        output_bytes: Option<u64>,
    ) -> Result<()> {
        let page = self.html(reply, input_bytes, output_bytes)?;
        write_page(path, &page)
    }
}

fn write_page(path: &Path, page: &str) -> Result<()> {
    let mut file = File::create_new(path)?;
    if let Err(e) = file.write_all(page.as_bytes()).and_then(|_| file.flush()) {
        drop(file);
        let _ = std::fs::remove_file(path);
        return Err(e.into());
    }
    Ok(())
}

#[cfg(test)]
mod tests;
