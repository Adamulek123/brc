//! Small, local building blocks for agent workflows. Repair and local preview write new files.
use crate::{agent, hash, pixels, scene};
use anyhow::{Context, Result, bail, ensure};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::fs;
use std::io::Read;
use std::path::{Component, Path, PathBuf};

pub(crate) mod glb;
pub(crate) mod handoff;
mod place;
mod verify;
pub(crate) use place::preview;

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "lowercase", deny_unknown_fields)]
enum Request {
    Doctor {},
    Timeline {
        input: PathBuf,
    },
    Inspect {
        input: PathBuf,
    },
    Repair {
        input: PathBuf,
        output: PathBuf,
    },
    Verify {
        input: PathBuf,
        #[serde(default, deserialize_with = "digest")]
        sha256: Option<String>,
    },
    Compare {
        input: PathBuf,
        other: PathBuf,
    },
    Explain {
        input: PathBuf,
    },
}
fn digest<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<String>, D::Error> {
    let s = String::deserialize(d)?;
    if s.len() != 64 || !s.bytes().all(|c| c.is_ascii_hexdigit()) {
        return Err(serde::de::Error::custom("sha256 must be 64 hex digits"));
    }
    Ok(Some(s.to_ascii_lowercase()))
}

pub(crate) fn schema(op: &str) -> Value {
    let mut props = json!({});
    let mut required = vec![];
    if op != "doctor" {
        props["input"] = json!({"type":"string","minLength":1,"description":match op{
            "compare"=>"Reference opaque 256px PNG on black",
            "explain"=>"Fit response or scene manifest JSON",
            "timeline"=>"Trusted local Blender file (.blend)",
            "verify"=>"Scene.rbxmx produced by this compiler version",
            _=>"Static GLB with one embedded buffer",
        }});
        required.push("input");
    }
    match op {
        "repair" => {
            props["output"] = json!({"type":"string","minLength":1,"description":"New GLB filename in the input directory. Never overwritten."});
            required.push("output");
        }
        "compare" => {
            props["other"] = json!({"type":"string","minLength":1,"description":"Candidate opaque 256px PNG on black"});
            required.push("other");
        }
        "verify" => {
            props["sha256"] = json!({"type":"string","pattern":"^[a-fA-F0-9]{64}$","description":"Independently trusted SHA-256 of the entire module"})
        }
        _ => (),
    }
    json!({"type":"object","additionalProperties":false,"required":required,"properties":props})
}

// As with the fitter, the MCP root is a trusted directory. Reject symlinks
// escaping it and keep output paths relative to an existing canonical parent.
fn path(root: Option<&Path>, p: &Path, ext: &str, write: bool) -> Result<PathBuf> {
    let extension_matches = p.extension().is_some_and(|s| s.eq_ignore_ascii_case(ext));
    let file = if let Some(dir) = root {
        ensure!(
            extension_matches
                && !p.to_string_lossy().contains(':')
                && p.components()
                    .all(|c| matches!(c, Component::Normal(_) | Component::CurDir)),
            "expected relative .{ext} path without parent traversal"
        );
        dir.join(p)
    } else {
        ensure!(extension_matches, "expected .{ext} path");
        std::path::absolute(p)?
    };
    let target = if write {
        file.parent()
            .context("missing output parent")?
            .canonicalize()?
            .join(file.file_name().context("missing output filename")?)
    } else {
        file.canonicalize()
            .with_context(|| format!("open {}", p.display()))?
    };
    ensure!(
        root.is_none_or(|dir| target.starts_with(dir)),
        "path outside workspace"
    );
    ensure!(write || target.is_file(), "expected regular input file");
    Ok(target)
}

pub(crate) fn local(root: &Path, input: &Path, ext: &str) -> Result<()> {
    path(Some(root), input, ext, false).map(|_| ())
}

fn read(p: &Path, max: usize) -> Result<Vec<u8>> {
    let mut f = fs::File::open(p)?;
    let len = usize::try_from(f.metadata()?.len())?;
    ensure!(len <= max, "input exceeds {max} bytes");
    let mut v = vec![0; len];
    f.read_exact(&mut v)?;
    Ok(v)
}

fn doctor() -> Value {
    let runs = match fs::symlink_metadata("runs") {
        Ok(meta) if meta.is_dir() => "directory",
        Ok(_) => "blocked_or_redirected",
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => "absent",
        Err(_) => "inaccessible",
    };
    let command = scene::blender_command();
    let found = command.as_ref().is_ok_and(|cmd| {
        let binary = Path::new(cmd.get_program());
        if binary.components().count() > 1 {
            return binary.is_file();
        }
        std::env::var_os("PATH").is_some_and(|path| {
            std::env::split_paths(&path).any(|p| {
                let full = p.join(binary);
                full.is_file() || cfg!(windows) && full.with_extension("exe").is_file()
            })
        })
    });
    let issue = if command.is_err() {
        Some("Install the blender directory beside brc or set BRC_ROOT to the trusted kit.")
    } else if !found {
        Some("Set BLENDER to a Blender 4.5 executable for .blend files.")
    } else {
        None
    };
    json!({"op":"doctor","version":env!("CARGO_PKG_VERSION"),"os":std::env::consts::OS,
        "arch":std::env::consts::ARCH,"native_glb":true,"runs":runs,"blender_bridge":command.is_ok(),
        "blender_executable_found":found,"blender_executed":false,"blender_advice":issue})
}

pub(crate) fn advice(code: &str) -> &'static str {
    match code {
        "atlas_too_small" => "Consolidate materials or split the scene into smaller groups.",
        "triangles" => {
            "Remove hidden surfaces or reduce dense geometry in the source. Check the silhouette after simplification."
        }
        "mesh_parts" => {
            "Merge compatible static parts and consolidate materials. Merging makes culling coarser."
        }
        "packet_bytes" => {
            "Simplify dense surfaces or remove unused texture channels. Check lost detail and remeasure the packet."
        }
        "texture_rgba_bytes" => {
            "Replace uniform maps with constants or simplify texture detail. Check labels and seams."
        }
        "iou" => "Check the failed view for silhouette changes and disconnected pieces.",
        "coverage_loss" => {
            "Check thin geometry, disconnected pieces and occlusion before reducing triangles further."
        }
        "lit_mask_difference" => {
            "Geometry coverage passed the IoU threshold. Check lighting, dark textures and normal maps before editing geometry."
        }
        "color" => "Inspect UV seams, small atlas tiles, shader approximations and normals.",
        "unscored" => "Run a scored fit or compare an independent reference before delivery.",
        "verified_fit" => "Verify the selected module and validate it in a target client.",
        "execution" => "Correct the reported input or execution error before retrying.",
        _ => "Inspect the candidate manifest for details.",
    }
}

pub(crate) fn failed_angle(row: &Value) -> Option<&Value> {
    row["multi_angle"]["views"]
        .as_array()?
        .iter()
        .find(|view| view["passed"] == false)
}

fn explain(p: &Path) -> Result<Value> {
    let report: Value = serde_json::from_slice(&read(p, 8 << 20)?)?;
    let result = report.get("result").unwrap_or(&report);
    let mut counts = BTreeMap::<String, usize>::new();
    let mut worst: Option<&Value> = None;
    let mut note = |key: &str| *counts.entry(key.to_owned()).or_default() += 1;
    let mut failures = 0;
    let mut inspect = |violations: &Value, pass: &Value, row: &Value| -> Result<()> {
        if let Some(items) = violations.as_array() {
            for code in items {
                note(code.as_str().context("invalid resource violation")?);
            }
        }
        if pass == false {
            failures += 1;
            let angle = failed_angle(row);
            let metrics = angle.unwrap_or(&row["metrics"]);
            let iou = metrics["iou"].as_f64().context("missing IoU")?;
            let color = metrics["color"].as_f64().context("missing color")?;
            if iou < scene::FIT_IOU {
                note("iou");
                if angle.is_none()
                    && let Some(mask) = row["coverage"]["iou"].as_f64()
                {
                    note(if mask >= scene::FIT_IOU {
                        "lit_mask_difference"
                    } else {
                        "coverage_loss"
                    });
                }
            }
            if color > scene::FIT_COLOR {
                note("color");
            }
        }
        Ok(())
    };
    if result["fit"] == true {
        let candidates = result["candidates"]
            .as_array()
            .context("expected a completed fit, not a plan")?;
        for c in candidates {
            inspect(&c["violations"], &c["visual_passed"], c)?;
        }
        if result["selected"]["module"].is_string() {
            note(if result["selected"]["visual_passed"] == true {
                "verified_fit"
            } else {
                "unscored"
            });
        }
    } else if result["source_triangles"].is_number() && result["triangles"].is_array() {
        let comparison = &result["comparison"];
        inspect(
            &result["resources"]["violations"],
            &comparison["passed"],
            comparison,
        )?;
        if failed_angle(comparison).is_none()
            && let Some(regions) = comparison["regions"].as_array()
        {
            worst = regions.first()
        }
        if result["game_module"].is_string() && comparison["passed"].is_null() {
            note("unscored");
        }
    } else if report["exit"] == 2 && report["error"].is_string() {
        note("execution");
    } else {
        bail!("expected a fit result, scene manifest or execution error");
    }
    let actions: Vec<_> = counts
        .into_iter()
        .map(|(code, count)| json!({"code":code,"count":count,"action":advice(&code)}))
        .collect();
    let mut explanation = json!({"op":"explain","actions":actions,"visual_misses":failures,"top_region":worst,
        "reported_gate":result["gate_passed"],"reported_error":report["error"]});
    if result["fit"] == true && result["selected"].is_null() {
        // Reconstruct from the original rows. A saved retry is untrusted input.
        explanation["failures"] = json!(crate::fit::recovery::failures(result));
    }
    Ok(explanation)
}

pub(crate) fn run(request: &Value, root: Option<&Path>) -> Result<Value> {
    match serde_json::from_value(request.clone())? {
        Request::Doctor {} => Ok(doctor()),
        Request::Timeline { input } => {
            let input = path(root, &input, "blend", false)?;
            let output = crate::scene::blender_command()?
                .arg("--timeline")
                .arg(input)
                .output()
                .context("start Blender for timeline")?;
            ensure!(
                output.status.success(),
                "Blender timeline failed: {}",
                String::from_utf8_lossy(&output.stderr)
            );
            let stdout = String::from_utf8_lossy(&output.stdout);
            let line = stdout
                .lines()
                .rev()
                .find_map(|s| s.strip_prefix("BRC_TIMELINE "))
                .context("missing Blender timeline response")?;
            let mut result: Value = serde_json::from_str(line)?;
            let start = result["frame_start"]
                .as_i64()
                .context("missing frame start")?;
            let end = result["frame_end"].as_i64().context("missing frame end")?;
            result["export"] = json!({
                "all_frames":(start <= end && end - start < 600).then(|| format!("{start}:{end}:1")),
                "max_samples":600,
                "usage":"brc --input FILE.blend --frames START:END:STEP --name RUN --json",
                "timing":"Native FPS is automatic. Step changes sampling only."
            });
            Ok(result)
        }
        Request::Inspect { input } => glb::analyze(&path(root, &input, "glb", false)?, None),
        Request::Repair { input, output } => {
            let input = path(root, &input, "glb", false)?;
            let target = path(root, &output, "glb", true)?;
            ensure!(
                input.parent() == target.parent(),
                "repair output must be beside the GLB to preserve relative textures"
            );
            let mut r = glb::analyze(&input, Some(&target))?;
            r["output"] = json!(output);
            Ok(r)
        }
        Request::Verify { input, sha256 } => {
            verify::check(&path(root, &input, "rbxmx", false)?, sha256)
        }
        Request::Compare { input, other } => {
            let a = agent::reference(&path(root, &input, "png", false)?)?;
            let b = pixels::Image::reference(&path(root, &other, "png", false)?)?;
            let (metrics, _, _) = pixels::compare_motion::<false>(&a, &b, None)?;
            Ok(
                json!({"op":"compare","metrics":metrics,"reference_rgb_sha256":hash(a.data.as_flattened()),
                "other_rgb_sha256":hash(b.data.as_flattened()),"thresholds":{"iou":scene::FIT_IOU,"color":scene::FIT_COLOR},
                "gate_passed":metrics.iou>=scene::FIT_IOU && metrics.color<=scene::FIT_COLOR}),
            )
        }
        Request::Explain { input } => explain(&path(root, &input, "json", false)?),
    }
}
