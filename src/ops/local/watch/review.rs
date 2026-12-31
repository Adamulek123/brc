//! Independent, opt-in change review. No interaction with Studio.
use super::*;
use history::digest;
use std::fmt::Write as _;

fn escape(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
}

fn compare(dir: &Path, source: &Path, row: &Value, entry: &Value) -> Result<Value> {
    let output = Path::new(entry["path"].as_str().context("missing output")?);
    if !output.extension().is_some_and(|s| s == "glb") {
        return Ok(
            json!({"status":"unsupported","reason":"Module delivery. Sync requires static GLBs."}),
        );
    }
    if row["external_images"]
        .as_object()
        .is_some_and(|images| !images.is_empty())
    {
        return Ok(
            json!({"status":"unsupported","reason":"Five-view comparison requires embedded textures."}),
        );
    }
    // Both files already passed delivery checks. The independent renderer
    // supports a narrower set of materials, extensions and camera views.
    let result = match scene::compare::run(source, output, dir, &Default::default()) {
        Ok(v) => v,
        Err(e) if e.is::<std::io::Error>() => return Err(e),
        Err(e) => return Ok(json!({"status":"unsupported","reason":format!("{e:#}")})),
    };
    ensure!(
        result["source"]["sha256"] == row["source_sha256"]
            && result["output"]["sha256"] == entry["sha256"]
            && result["views"]
                .as_array()
                .is_some_and(|views| views.len() == 5),
        "visual review identity mismatch"
    );
    let passed = result["gate_passed"] == true
        && result["views"]
            .as_array()
            .unwrap()
            .iter()
            .all(|v| v["passed"] == true);
    Ok(json!({"status":if passed {"verified"} else {"failed"},
        "html":result["html"],"report":result["report"],"failed_checks":result["failed_checks"],
        "html_sha256":digest(&dir.join("index.html"),32)?,
        "report_sha256":digest(&dir.join("report.json"),1)?}))
}

pub(super) fn verify_files(dir: &Path, summary: &Value) -> Result<()> {
    let path = dir.join("review.json");
    ensure!(
        summary["html_sha256"] == digest(&dir.join("index.html"), 32)?
            && summary["report_sha256"] == digest(&path, 8)?,
        "review summary changed"
    );
    let review = read_json_mib(&path, 8)?;
    for row in review["items"].as_array().context("missing comparisons")? {
        let id = row["id"]
            .as_str()
            .filter(|s| valid_id(s))
            .context("invalid comparison ID")?;
        let folder = dir.join("comparisons").join(id);
        let result = &row["comparison"];
        ensure!(
            result["status"] == "verified"
                && result["html_sha256"] == digest(&folder.join("index.html"), 32)?
                && result["report_sha256"] == digest(&folder.join("report.json"), 1)?,
            "comparison evidence changed for {id}"
        );
    }
    Ok(())
}

pub(super) struct Review {
    pub summary: Value,
    pub updates: Option<Value>,
    pub exit: u8,
}

pub(super) fn run(
    dir: &Path,
    report: &Value,
    previous: Option<&Value>,
    sync: &Value,
    mut hosts: BTreeMap<String, Vec<String>>,
) -> Result<Review> {
    let mut items = vec![];
    let mut updates = vec![json!("brc-sync-1")];
    let mut exit = 0;
    let mut compared = 0;
    let mut page = String::from(
        r#"<!doctype html><html lang="en"><meta charset="utf-8">
<title>BRC change review</title><style>body{font:16px/1.5 system-ui;max-width:68rem;margin:3rem auto;padding:0 2rem;color:#1b2931;background:#f8faf9}section{border-top:1px solid #acbdbb;padding:1rem 0}code{overflow-wrap:anywhere}a{color:#00675f}</style>
<h1>Local change review</h1><p>Check source, output and heatmaps before approving a replacement. Placement paths are hints from your local scan. Confirm each existing template and preview the intended hosts in Sync. Apply only after approval.</p>"#,
    );
    let old_sources: BTreeMap<_, _> = previous
        .into_iter()
        .flat_map(|r| r["assets"].as_array().into_iter().flatten())
        .map(|r| (r["path"].as_str().unwrap(), r))
        .collect();
    let mut prior = previous
        .map(|p| p["delivery"]["items"].as_object().unwrap().clone())
        .unwrap_or_default();
    for row in report["assets"].as_array().context("missing assets")? {
        let path = row["path"].as_str().context("missing path")?;
        let id = delivery::sku(path);
        ensure!(
            valid_id(&id) && report["delivery"]["sources"][path] == id,
            "source ID mismatch"
        );
        let entry = &report["delivery"]["items"][&id];
        let old = prior.remove(&id);
        let source_changed = old_sources.get(path).is_none_or(|p| {
            p["source_sha256"] != row["source_sha256"]
                || p["external_images"] != row["external_images"]
        });
        let changed = old.as_ref().is_none_or(|o| o["sha256"] != entry["sha256"]);
        if previous.is_none() || (!changed && !source_changed) {
            continue;
        }
        let folder = dir.join("comparisons").join(&id);
        let source = Path::new(report["input"].as_str().context("missing source root")?).join(path);
        let verdict = match compare(&folder, &source, row, entry) {
            Ok(v) => v,
            Err(e) => json!({"status":"error","reason":format!("{e:#}")}),
        };
        let status = verdict["status"].as_str().unwrap();
        if status != "verified" {
            exit = exit.max(if status == "error" { 2 } else { 1 });
        }
        let placements = hosts.remove(&id).unwrap_or_default();
        let propose = status == "verified" && changed && !placements.is_empty();
        if propose {
            updates.push(
                sync.as_array()
                    .unwrap()
                    .iter()
                    .find(|r| r[0] == id)
                    .context("missing verified Sync row")?
                    .clone(),
            );
        }
        let action = if status != "verified" {
            "Withhold"
        } else if !changed {
            "Keep existing output"
        } else if placements.is_empty() {
            "Check placement mapping"
        } else {
            "Preview in Sync after batch checks"
        };
        write!(
            page,
            "<section><h2>{}</h2><code>{id}</code> · {status} · {action}<p>Output SHA-256 <code>{}</code></p>",
            escape(path),
            entry["sha256"].as_str().context("missing output digest")?
        )?;
        if verdict["html"].is_string() {
            compared += 1;
            write!(
                page,
                r#"<a href="comparisons/{id}/index.html">Five views and heatmaps</a>"#
            )?;
        } else {
            page.push_str(&escape(verdict["reason"].as_str().unwrap_or_default()));
        }
        if !placements.is_empty() {
            write!(
                page,
                "<details><summary>{} placement(s)</summary><ul>",
                placements.len()
            )?;
            for host in &placements {
                write!(page, "<li>{}</li>", escape(host))?;
            }
            page.push_str("</ul></details>");
        }
        page.push_str("</section>");
        items.push(
            json!({"id":id,"path":path,"source_sha256":row["source_sha256"],
            "previous_sha256":old.map(|o|o["sha256"].clone()),"sha256":entry["sha256"],
            "output_changed":changed,"placements":placements,"comparison":verdict}),
        );
    }
    for id in prior.keys() {
        write!(
            page,
            "<section>Removed <code>{}</code>. Check orphaned hosts manually.</section>",
            escape(id)
        )?;
    }
    let status = if previous.is_none() {
        "baseline"
    } else if exit != 0 {
        "blocked"
    } else if compared == 0 {
        "no_comparisons"
    } else {
        "verified"
    };
    let updates = (exit == 0 && updates.len() > 1).then_some(Value::Array(updates));
    write!(
        page,
        "<p>Batch result <strong>{status}</strong> · {compared} comparisons</p>"
    )?;
    if updates.is_some() {
        page.push_str(r#"<p>After a successful run, use <a href="updates.json">updates.json</a> for the proposed hosts only. Nothing has been applied.</p>"#);
    }
    if exit == 0 && sync.as_array().unwrap().len() > 1 {
        page.push_str(r#"<p><a href="sync.json">Full delivery index</a> includes unchanged or unmeasured items.</p>"#);
    }
    page.push_str("</html>");
    let index = dir.join("index.html");
    let path = dir.join("review.json");
    fs::File::create_new(&index)?.write_all(page.as_bytes())?;
    // Host paths can occupy the entire 2 MiB input allowance. Keep them out
    // of the 1 MiB receipt, along with individual comparison diagnostics.
    let details = json!({"schema":"brc.watch-review.v1","status":status,"items":items,
        "removed":prior.keys().collect::<Vec<_>>(),"comparisons":compared});
    serde_json::to_writer(fs::File::create_new(&path)?, &details)?;
    let mut summary = json!({"status":status,"comparisons":compared,"html":index,"report":path,
        "html_sha256":digest(&index,32)?,"report_sha256":digest(&path,8)?});
    if let Some(rows) = &updates {
        summary["proposal"] = json!({"index":dir.join("updates.json"),"ids":rows.as_array().unwrap().len()-1,
            "sha256":hash(&serde_json::to_vec(rows)?),"approval":"Manual preview and apply in BRC Sync"});
    }
    Ok(Review {
        summary,
        updates,
        exit,
    })
}
