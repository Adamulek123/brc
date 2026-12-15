//! Fit jobs share only this request's decoded GLB or evaluated Blender stages.
use super::*;
use std::path::PathBuf;

pub(crate) fn fit_profiles(
    jobs: Vec<Args>,
    input: &Path,
    report: &mut Value,
    brief: bool,
) -> Result<()> {
    let mut stages = std::collections::BTreeMap::new();
    let mut batch_ms = 0;
    let mut digest = None;
    let source = if jobs[0].direct_glb {
        Some(direct::decode(input, 512).context(
            "static GLB import failed, try Blender evaluation with --input or save as .blend",
        )?)
    } else {
        // Evaluate once and paint each atlas once, independent of geometry targets.
        let mut seen = std::collections::BTreeSet::new();
        let requests = jobs
            .iter()
            .filter(|j| seen.insert(j.atlas_size))
            .map(|job| Args {
                input: job.input.clone(),
                atlas_size: job.atlas_size,
                fit_search: true,
                module_only: true,
                name: Some(format!("{}-extract", job.name.as_ref().unwrap())),
                ..Default::default()
            })
            .collect();
        let before = digest_file(input)?;
        let batch = extract_batch(requests, Instant::now(), None, true)?;
        ensure!(
            before == digest_file(input)?,
            "Blender source changed during evaluation"
        );
        digest = Some(before);
        batch_ms = batch.ms;
        for (job, _, dir) in batch.jobs {
            stages.insert(job.atlas_size.unwrap(), dir.join("stage"));
        }
        report["extraction_stages"] = json!(stages);
        None
    };
    let mut reference = report["reference"].as_str().map(PathBuf::from);
    let mut candidates = vec![];
    let mut selected = Value::Null;
    let mut eligible = false;
    for mut job in jobs {
        let size = job.atlas_size.unwrap();
        let budget = job.budget.unwrap();
        let baseline = job.fit_baseline;
        let mut row = json!({"atlas_size":size,"budget":budget});
        let too_small = if let Some(source) = &source {
            source.scene.check_size(size).is_err()
        } else {
            stages[&size].join("atlas-too-small").try_exists()?
        };
        if too_small {
            ensure!(
                !baseline,
                "too many materials for the control atlas, consolidate materials first"
            );
            row["violations"] = json!(["atlas_too_small"]);
            candidates.push(row);
            continue;
        }
        let dir = output_dir(job.name.clone())?;
        let prepared = if let Some(source) = &source {
            Prepared::Direct(dir, Box::new(source.clone()), Instant::now())
        } else {
            job.fit_stage = Some(stages[&size].clone());
            Prepared::Blender(dir, batch_ms, None, digest.clone())
        };
        job.fit_reference = reference.clone();
        let mut result = compile_scene(job, input, prepared)?;
        if baseline {
            let path = PathBuf::from(result["reference"].as_str().context("missing control")?);
            crate::agent::reference(&path).context(
                "control view is blank, supply a reference or explicitly choose budget_only",
            )?;
            reference = Some(path);
            report["control"] = result;
            continue;
        }
        eligible |= result["resources"]["passed"] == true;
        row["actual"] = result["resources"]["actual"].take();
        row["violations"] = result["resources"]["violations"].take();
        row["visual_passed"] = result["gate_passed"].take();
        row["metrics"] = result["comparison"]["metrics"].clone();
        row["module"] = result["game_module"].clone();
        row["evidence"] = result["evidence"].take();
        row["source_triangles"] = result["source_triangles"].take();
        if brief {
            crate::brief::project(&mut result);
        }
        for key in [
            "issues",
            "issue_counts",
            "material_blocker_count",
            "material_blockers",
        ] {
            if let Some(v) = result.get(key) {
                row[key] = v.clone();
            }
        }
        if row["module"].is_string() {
            selected = row;
            if !brief {
                candidates.push(selected.clone());
            }
            break;
        }
        candidates.push(row);
    }
    report["resource_passed"] = eligible.into();
    if eligible && reference.is_some() {
        report["gate_passed"] = (!selected.is_null()).into();
    }
    if selected.is_null() {
        report["next"] = json!(if eligible {
            "Inspect failed comparisons in the candidate manifests. Try a higher budget or split the asset."
        } else {
            "Inspect violations. Consolidate materials or split the mesh before increasing limits."
        });
    }
    report["selected"] = selected;
    report["candidates"] = Value::Array(candidates);
    Ok(())
}
