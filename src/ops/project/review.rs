//! Positional CLI only. Observe the actual search, then describe the verified
//! delivery (or the refusal) without changing the fit, cache or manifest.
use super::*;
use crate::asset_report::{self, Pending};

pub(in crate::ops) fn destination() -> Result<PathBuf> {
    for number in 1..=MAX_ENTRIES {
        let path = PathBuf::from(format!("Import{number}"));
        // Include dangling links as occupied names. delivery::check still
        // validates this choice and publication exclusively creates the dir.
        match path.symlink_metadata() {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(path),
            Err(e) => return Err(e.into()),
            Ok(_) => {}
        }
    }
    anyhow::bail!("choose a fresh destination with --out")
}

#[derive(Default)]
pub(in crate::ops) struct Gallery {
    pairs: BTreeMap<String, [String; 2]>,
    bytes: usize,
}

fn subject(fit: &Value) -> &Value {
    if fit["selected"].is_object() {
        &fit["selected"]
    } else if let Some(i) = fit["diagnosis"]["candidate"].as_u64() {
        &fit["candidates"][i as usize]
    } else {
        &Value::Null
    }
}

impl Gallery {
    pub(super) fn capture(&mut self, build: impl FnOnce() -> Result<Value>) -> Result<Value> {
        // Keep only encoded pairs across fits. The observer drops all raw
        // rasters after each fit, including unselected refits and probes.
        const MAX_IMAGES: usize = 24 << 20;
        let (result, captures) = asset_report::observe(build);
        let fit = result?;
        let row = subject(&fit);
        let direction = &fit["diagnosis"]["visual"]["direction"];
        if let Some(key) = row["evidence"].as_str()
            && row["metrics"].is_object()
            && let Ok(Some(pair)) = captures.comparison(row, direction)
        {
            let bytes = pair[0].len() + pair[1].len();
            if self.bytes + bytes <= MAX_IMAGES {
                self.bytes += bytes;
                self.pairs.insert(key.into(), pair);
            }
        }
        Ok(fit)
    }

    pub(in crate::ops) fn prepare(mut self, result: &Value) -> Review {
        let rows: Vec<_> = result["assets"]
            .as_array()
            .into_iter()
            .flatten()
            .map(asset)
            .collect();
        // Reallocations supersede the first round. Duplicates share evidence.
        self.pairs
            .retain(|key, _| rows.iter().any(|r| r["evidence"] == *key));
        Review {
            rows,
            images: self.pairs,
        }
    }
}

// Use decimal strings for caps. JSON.parse rounds u64 values above 2^53.
fn limits(row: &Value) -> BTreeMap<&str, String> {
    row.as_object()
        .into_iter()
        .flatten()
        .map(|(k, v)| (k.as_str(), v.to_string()))
        .collect()
}

fn asset(row: &Value) -> Value {
    let fit = &row["fit"];
    let item = subject(fit);
    let decision = &row["decision"];
    let blockers = item["material_blocker_count"].as_u64().unwrap_or_else(|| {
        item["material_blockers"]
            .as_array()
            .map_or(0, |v| v.len() as u64)
    });
    let native = item["glb"].is_string();
    let review = !native
        || blockers != 0
        || decision["advisories"]
            .as_array()
            .is_some_and(|v| !v.is_empty())
        || decision["visual_risks"]
            .as_array()
            .is_some_and(|v| !v.is_empty());
    let bytes = |path: &Value| fs::metadata(path.as_str()?).ok().map(|meta| meta.len());
    let d = &fit["diagnosis"];
    json!({
        "path":row["path"], "fit_status":row["status"], "cache":row["cache"],
        "error":row["error"], "action":row["next"].as_str().or_else(|| d["action"].as_str()),
        "candidate":d["candidate"], "visual":d["visual"], "violations":item["violations"],
        "actual":item["actual"], "limits":limits(&row["limits"]), "step":d["triangle_limit"],
        "source_triangles":item["source_triangles"], "input_bytes":bytes(&row["input"]),
        "output_bytes":bytes(&item["glb"]).or_else(|| bytes(&item["module"])),
        "evidence":item["evidence"], "metrics":item["metrics"], "review":review,
        "module":item["module"].is_string(), "reason":fit["format_reason"],
        "advisories":decision["advisories"], "material_blockers":blockers
    })
}

pub(in crate::ops) struct Review {
    rows: Vec<Value>,
    images: BTreeMap<String, [String; 2]>,
}

impl Review {
    pub(in crate::ops) fn finish(mut self, result: &mut Value, pending: &mut Pending) {
        let delivery = &result["delivery"];
        let verified = result["status"] == "ready" && delivery["manifest"].is_string();
        let mut counts = json!({"ready_for_import":0,"review":0,"blocked":0});
        for (i, row) in self.rows.iter_mut().enumerate() {
            let state = if verified {
                row["file"] = if result["compact_reply"] == true {
                    result["assets"][i]["file"].clone()
                } else {
                    let id = &delivery["sources"][row["path"].as_str().unwrap()];
                    delivery["items"][id.as_str().unwrap()]["path"].clone()
                };
                if row["review"] == true {
                    "review"
                } else {
                    "ready_for_import"
                }
            } else {
                "blocked"
            };
            row["state"] = json!(state);
            counts[state] = json!(counts[state].as_u64().unwrap() + 1);
        }

        let mut message = format!(
            "Ready for import {}   Review {}   Blocked {}",
            counts["ready_for_import"], counts["review"], counts["blocked"]
        );
        let mut summary = json!({"verified":verified,"counts":counts});
        if verified {
            let total = |key| {
                self.rows
                    .iter()
                    .map(|r| r[key].as_u64())
                    .sum::<Option<u64>>()
            };
            let after = self
                .rows
                .iter()
                .map(|r| r["actual"]["triangles"].as_u64())
                .sum::<Option<u64>>();
            if let (Some(before), Some(after)) = (total("source_triangles"), after) {
                summary["triangles"] = json!({"source":before,"output":after});
                message.push_str(&format!("\nTriangles {before} -> {after}"));
            }
            message.push_str(&format!(
                "\nVerified {} files in {}. Manifest {}",
                delivery["files"], delivery["directory"], delivery["manifest"]
            ));
        } else {
            message.push_str("\nDelivery withheld for the entire folder.");
        }
        let page = self
            .html(result, &summary)
            .and_then(|page| pending.folder(&page));
        match page {
            Ok(path) => {
                message.push_str(&format!("\nComparison report {}", path.display()));
                summary["html"] = json!(path);
            }
            Err(error) => {
                summary["error"] = json!(format!("{error:#}"));
                message.push_str(&format!("\nComparison report unavailable. {error:#}"));
            }
        }
        summary["message"] = json!(message);
        result["folder_review"] = summary;
    }

    fn html(&self, result: &Value, summary: &Value) -> Result<String> {
        let budget = |name: &str, group: &Value| {
            json!({"name":name, "actual":group["actual"],
            "limits":limits(&group["combined"]),"action":group["diagnosis"]["action"]})
        };
        let budgets = match result["groups"].as_object() {
            Some(groups) => groups.iter().map(|(k, v)| budget(k, v)).collect::<Vec<_>>(),
            None => vec![budget("Folder", result)],
        };
        let details = json!({"input":result["input"],"summary":summary,"budgets":budgets,
            "manifest":result["delivery"]["manifest"],"profile":result["policy"]["profile"]});
        // Borrow the bounded image map instead of cloning it for serialization.
        #[derive(serde::Serialize)]
        struct Page<'a> {
            details: Value,
            rows: &'a [Value],
            images: &'a BTreeMap<String, [String; 2]>,
        }
        asset_report::page(
            "BRC folder review",
            &Page {
                details,
                rows: &self.rows,
                images: &self.images,
            },
            include_str!("review.js"),
            include_str!("review.css"),
        )
    }
}
