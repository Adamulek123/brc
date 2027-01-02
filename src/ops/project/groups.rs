//! One common identity space, independent deployment budgets, one delivery.
use super::*;
use std::collections::BTreeSet;

pub(super) const MAX_GROUPS: usize = 8;

pub(in crate::ops) fn validate_groups(raw: &Value) -> Result<()> {
    let groups = raw
        .as_object()
        .context("expected groups object in brc.json")?;
    ensure!(
        (1..=MAX_GROUPS).contains(&groups.len()),
        "expected 1..={MAX_GROUPS} groups"
    );
    let mut names = BTreeSet::new();
    for (name, budget) in groups {
        ensure!(
            crate::safe(name)
                && name.len() <= 64
                && !name.eq_ignore_ascii_case("runs")
                && names.insert(name.to_ascii_lowercase()),
            "unsafe or ambiguous group {name:?}"
        );
        // Serde also accepts positional arrays for structs.
        ensure!(budget.is_object(), "expected named limits for group {name}");
    }
    Ok(())
}

pub(in crate::ops) fn grouped_path(path: &Path) -> Result<()> {
    for component in path.components() {
        if component == Component::CurDir {
            continue;
        }
        let Component::Normal(name) = component else {
            anyhow::bail!("expected project-relative grouped path without traversal");
        };
        let name = name.to_str().context("expected UTF-8 grouped path")?;
        ensure!(
            !name.contains([':', '\\'])
                && !name.ends_with([' ', '.'])
                && !name.chars().any(char::is_control)
                && !name.eq_ignore_ascii_case(".git"),
            "unsafe grouped path {}",
            path.display()
        );
    }
    Ok(())
}

pub(in crate::ops) fn scan_groups(
    root: &Path,
    groups: &Groups,
    mut visit: impl FnMut(&Path, &fs::Metadata) -> Result<()>,
) -> Result<BTreeMap<String, PathBuf>> {
    ensure!(
        (1..=MAX_GROUPS).contains(&groups.len()),
        "define groups in brc.json"
    );
    grouped_path(root)?;
    check_path(root)?;
    // Enumerate the actual names even on case-insensitive filesystems. Never
    // construct filesystem paths from policy keys or silently skip a child.
    let mut children = BTreeMap::new();
    for entry in fs::read_dir(root)? {
        let entry = entry?;
        let name = entry
            .file_name()
            .into_string()
            .map_err(|_| anyhow::anyhow!("expected UTF-8 group"))?;
        ensure!(
            groups.contains_key(&name) && regular(&entry.path())?.is_dir(),
            "expected only configured child directories, found {name:?}"
        );
        children.insert(name, entry.path());
    }
    ensure!(
        children.keys().eq(groups.keys()),
        "missing configured group in {}",
        root.display()
    );
    let mut count = children.len();
    let mut all = BTreeMap::new();
    for (name, dir) in children {
        let models = scan_counted(&dir, &mut count, true, |path, meta| {
            ensure!(
                path.extension()
                    .is_some_and(|ext| ["glb", "png", "jpg", "jpeg"]
                        .iter()
                        .any(|s| ext.eq_ignore_ascii_case(s))),
                "expected static GLBs and local images, found {}",
                path.display()
            );
            grouped_path(path)?;
            visit(path, meta)
        })
        .with_context(|| format!("group {name}"))?;
        for (relative, path) in models {
            all.insert(format!("{name}/{relative}"), path);
        }
    }
    Ok(all)
}

fn gate(reports: &BTreeMap<String, Value>, field: &str) -> Value {
    if reports.values().any(|r| r[field] == false) {
        false.into()
    } else if reports.values().all(|r| r[field] == true) {
        true.into()
    } else {
        Value::Null
    }
}

pub(super) fn run(
    job: &Job,
    limits: Budget,
    mut policy: Value,
    groups: &Groups,
    mut review: Option<&mut review::Gallery>,
) -> Result<Value> {
    let start = Instant::now();
    let models = super::scan_groups(&job.input, groups, |_, _| Ok(()))?;
    let mut partitions = BTreeMap::<_, BTreeMap<_, _>>::new();
    for (path, file) in models {
        let (group, _) = path.split_once('/').context("missing group prefix")?;
        partitions
            .entry(group.to_owned())
            .or_default()
            .insert(path, file);
    }
    policy["groups"] = json!(groups);
    let mut disk = cache::Cache::open(job, &policy, limits)?;
    let mut reports = BTreeMap::new();
    let mut assets = Vec::new();
    let mut calls = 0;
    let mut exit = 0;
    let mut diagnosis = Value::Null;
    for (name, models) in partitions {
        let mut report = fit_folder(
            job,
            limits,
            &models,
            groups[&name],
            &BTreeMap::new(),
            &mut disk,
            review.as_deref_mut(),
        )?;
        let code = crate::quality_exit(&report);
        if code > exit {
            exit = code;
            diagnosis = report["diagnosis"].clone();
            diagnosis["group"] = json!(name);
            if let Some(i) = diagnosis["asset"].as_u64() {
                diagnosis["asset"] = json!(assets.len() as u64 + i);
            }
        }
        calls += report["fit_calls"].as_u64().context("missing fit count")?;
        let object = report.as_object_mut().context("missing group report")?;
        object.remove("plan");
        let mut rows = object.remove("assets").context("missing group assets")?;
        assets.append(rows.as_array_mut().context("expected group assets")?);
        reports.insert(name, report);
    }
    let status = if exit != 0 {
        "blocked"
    } else if job.plan {
        "planned"
    } else {
        "ready"
    };
    let count = |s: &str| assets.iter().filter(|row| row["status"] == s).count();
    let mut result = json!({"project":true,"project_exit":exit,"status":status,"input":job.input,
        "requested_format":job.format,"limits":limits,"policy":policy,"fit_calls":calls,
        "resource_passed":gate(&reports,"resource_passed"),"gate_passed":gate(&reports,"gate_passed"),
        "summary":{"ready":count("ready"),"planned":count("planned"),"failed":count("failed"),
                   "manual_review":count("manual_review"),"draft":0},
        "plan":job.plan.then(capabilities),"ms":(!job.plan).then(|| start.elapsed().as_millis())});
    if exit != 0 {
        result["diagnosis"] = diagnosis;
    }
    if let Some(disk) = disk {
        result["cache"] = disk.summary();
    }
    result["groups"] = Value::Object(reports.into_iter().collect());
    result["assets"] = Value::Array(assets);
    Ok(result)
}
