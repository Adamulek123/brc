use super::*;
use crate::{
    automation,
    ops::{Policy, read_policy},
};

#[derive(clap::Args, Serialize)]
pub(crate) struct Audit {
    /// Source folder, brc.studio-audit.v1 report or brc.studio-handoff.v1 export.
    #[arg(value_name = "DIR|REPORT.json", default_value = "Props")]
    subject: PathBuf,
    /// Reconcile the report with this folder using delivery IDs and brc.json bindings.
    #[arg(long, value_name = "DIR")]
    input: Option<PathBuf>,
    /// Inventory the exact budgeted child directories in brc.json.
    #[arg(long)]
    groups: bool,
}

#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub(crate) struct Bindings {
    mesh: BTreeMap<String, String>,
    texture: BTreeMap<String, String>,
}

fn decimal(id: &str) -> bool {
    !id.is_empty() && !id.starts_with('0') && id.bytes().all(|c| c.is_ascii_digit())
}

impl Bindings {
    pub(crate) fn validate(&self) -> Result<()> {
        for (id, name) in self.mesh.iter().chain(&self.texture) {
            let path = Path::new(name);
            local(path)?;
            ensure!(
                decimal(id)
                    && !name.contains('\\')
                    && !name.split('/').any(|s| s.is_empty() || s == ".")
                    && path
                        .extension()
                        .is_some_and(|ext| ext.eq_ignore_ascii_case("glb")),
                "expected decimal ID and relative GLB path in brc.json bindings"
            );
        }
        Ok(())
    }
}

fn inventory(input: &Path, groups: Option<&project::Groups>) -> Result<BTreeMap<String, Value>> {
    local(input)?;
    let models = match groups {
        Some(groups) => project::scan_groups(input, groups, |_, _| Ok(()))?,
        None => project::discover(input)?,
    };
    let mut assets = BTreeMap::new();
    let mut scans = BTreeMap::new();
    let mut ids = BTreeSet::new();
    for (name, path) in models {
        let id = delivery::sku(&name);
        ensure!(ids.insert(id.clone()), "ambiguous delivery ID {id}");
        let mut info = Value::Null;
        let key = project::checked_identity(&path, &mut info)
            .with_context(|| format!("identify {name}"))?
            .with_context(|| format!("manual review required for {name}"))?;
        let scan = match scans.entry(key.clone()) {
            std::collections::btree_map::Entry::Occupied(e) => e.into_mut(),
            std::collections::btree_map::Entry::Vacant(e) => e.insert(
                automation::run(&json!({"op":"inspect","input":path}), None)
                    .with_context(|| format!("inspect {name}"))?,
            ),
        };
        ensure!(
            info["source_sha256"] == scan["source_sha256"],
            "changed source {name}"
        );
        assets.insert(
            name.clone(),
            json!({
                "path":name,"id":id,"sha256":info["source_sha256"],"content_sha256":key,
                "triangles":scan["triangles"],"texture_bytes":scan["textures"]["rgba_bytes"],
                "issues":scan["issues"]
            }),
        );
    }
    Ok(assets)
}

// Keep raw measurements intact, including omitted groups and unavailable counters.
// Validate before attaching any source information to a Studio report.
fn fields(v: &Value, required: &[&str], optional: &[&str]) -> Result<()> {
    ensure!(
        v.as_object()
            .is_some_and(|o| required.iter().all(|k| o.contains_key(*k))
                && o.keys()
                    .all(|k| required.contains(&k.as_str()) || optional.contains(&k.as_str()))),
        "invalid fields, expected {required:?}"
    );
    Ok(())
}

fn count(v: &Value) -> Result<u64> {
    v.as_u64()
        .filter(|n| *n < (1 << 53))
        .context("expected nonnegative safe integer")
}

fn paths(v: &Value, n: u64) -> Result<()> {
    ensure!(
        v.as_array()
            .is_some_and(|a| a.len() as u64 == n.min(2) && a.iter().all(Value::is_string)),
        "invalid audit path samples"
    );
    Ok(())
}

fn bucket(v: &Value) -> Result<u64> {
    fields(v, &["count", "paths"], &[])?;
    let n = count(&v["count"])?;
    paths(&v["paths"], n)?;
    Ok(n)
}

// Count decimal labels after this ordinal in Studio's string order, one digit
// length at a time. For "12", the ranges start at 2, 13, 120, 1200, ...
fn later_objects(ordinal: &str, objects: u64) -> u64 {
    let mut digits = ordinal.bytes();
    let (mut prefix, mut end, mut later) = (0, 1, 0);
    while end <= objects {
        end *= 10;
        prefix *= 10;
        let first = if let Some(digit) = digits.next() {
            prefix += u64::from(digit - b'0');
            prefix + 1
        } else {
            prefix
        };
        later += end.min(objects + 1).saturating_sub(first);
    }
    later
}

fn groups(v: &Value, mesh: bool) -> Result<&[Value]> {
    fields(
        v,
        &[
            "ids",
            "objects",
            "placements",
            "references",
            "repeated",
            "omitted",
            "groups",
            "unresolved",
        ],
        &[],
    )?;
    bucket(&v["unresolved"])?;
    let rows = v["groups"].as_array().context("missing groups")?;
    let ids = count(&v["ids"])?;
    let objects = count(&v["objects"])?;
    let omitted = count(&v["omitted"])?;
    ensure!(
        rows.len() <= 100 && rows.len() as u64 + omitted == ids + objects,
        "invalid audit group count"
    );
    let mut seen = BTreeSet::new();
    let (mut referenced, mut placed, mut repeated, mut bound) = (0, 0, 0, 0);
    let mut last = None;
    for row in rows {
        fields(
            row,
            &["id", "placements", "references", "paths"],
            &["faces", "width", "height", "collisionCandidates"],
        )?;
        let id = row["id"].as_str().context("expected string ID")?;
        let object = id.strip_prefix("object:");
        ensure!(
            decimal(object.unwrap_or(id)) && seen.insert(id),
            "invalid or repeated group ID"
        );
        if let Some(ordinal) = object {
            ensure!(
                ordinal.parse::<u64>().is_ok_and(|n| n <= objects),
                "object ID exceeds audit object count"
            );
        }
        let p = count(&row["placements"])?;
        let r = count(&row["references"])?;
        ensure!(r >= p && p > 0, "invalid placement count");
        let rank = (p, r, std::cmp::Reverse(id));
        ensure!(last.is_none_or(|prev| prev > rank), "unsorted audit groups");
        last = Some(rank);
        paths(&row["paths"], p)?;
        if let Some(n) = row.get("collisionCandidates") {
            ensure!(
                mesh && (1..=p).contains(&count(n)?),
                "invalid collision candidates"
            );
        }
        if let Some(n) = row.get("faces") {
            ensure!(mesh && object.is_some(), "faces require a bound mesh");
            count(n)?;
        }
        if row.get("width").is_some() || row.get("height").is_some() {
            ensure!(
                !mesh
                    && object.is_some()
                    && count(&row["width"])? > 0
                    && count(&row["height"])? > 0,
                "dimensions require a bound image"
            );
        }
        placed += p;
        referenced += r;
        repeated += u64::from(p > 1);
        bound += u64::from(object.is_some());
    }
    let total = count(&v["placements"])?;
    let refs = count(&v["references"])?;
    let repeats = count(&v["repeated"])?;
    ensure!(
        bound <= objects
            && rows.len() as u64 - bound <= ids
            && (repeated..=repeated + omitted).contains(&repeats)
            && total >= placed + omitted + (repeats - repeated)
            && refs >= referenced + (total - placed)
            && (omitted != 0 || (total == placed && refs == referenced)),
        "inconsistent audit totals"
    );
    if omitted != 0 {
        let (p, r, std::cmp::Reverse(id)) = last.context("missing visible audit groups")?;
        let hidden = total - placed;
        let repeats = repeats - repeated;
        let repeated_placements = hidden - (omitted - repeats);
        // Studio keeps the highest-ranked groups. Each omitted singleton contributes
        // one placement, and no omitted repeat can exceed the last visible group.
        ensure!(
            repeated_placements <= repeats.saturating_mul(p),
            "omitted audit groups exceed placement limit"
        );
        // Count unavoidable ties on both fields. If all placement counts tie,
        // each reference above the (r - 1) ceiling forces another tie.
        let ties = if hidden == omitted.saturating_mul(p) {
            let hidden_refs = refs - referenced;
            ensure!(
                hidden_refs <= omitted.saturating_mul(r),
                "omitted audit groups exceed reference limit"
            );
            hidden_refs.saturating_sub(omitted.saturating_mul(r - 1))
        } else if p == r {
            // A repeat reaching p placements cannot use fewer than p references.
            repeated_placements.saturating_sub(repeats.saturating_mul(p - 1))
        } else {
            // A lower-placement group can absorb any surplus references.
            0
        };
        if let Some(ordinal) = id.strip_prefix("object:") {
            // Numeric asset IDs sort before every object. Visible IDs cannot be reused.
            let used = seen.iter().filter(|&&other| other > id).count() as u64;
            ensure!(
                ties + used <= later_objects(ordinal, objects),
                "omitted audit groups exceed available object IDs"
            );
        }
    }
    Ok(rows)
}

fn validate(v: &Value) -> Result<()> {
    fields(
        v,
        &[
            "schema",
            "root",
            "visited",
            "parts",
            "mesh",
            "texture",
            "operations",
            "review",
            "collidableCandidates",
            "fullyTransparent",
            "viewport",
        ],
        &[],
    )?;
    let visited = count(&v["visited"])?;
    let parts = count(&v["parts"])?;
    ensure!(
        v["schema"] == "brc.studio-audit.v1"
            && v["root"].is_string()
            && visited > 0
            && parts <= visited,
        "invalid Studio audit v1"
    );
    let review = &v["review"];
    let keys = [
        "defaultCollision",
        "preciseCollision",
        "unknownCollision",
        "partialTransparency",
        "alphaMode",
    ];
    fields(review, &keys, &[])?;
    let collisions = bucket(&review[keys[0]])? + bucket(&review[keys[1]])?;
    ensure!(
        count(&v["collidableCandidates"])? <= collisions
            && collisions + bucket(&review[keys[2]])? <= parts
            && count(&v["fullyTransparent"])?
                + bucket(&review[keys[3]])?
                + bucket(&review[keys[4]])?
                <= visited,
        "invalid review counts"
    );
    let ops = &v["operations"];
    fields(
        ops,
        &["placements", "measured", "knownTriangles"],
        &["largest"],
    )?;
    let measured = count(&ops["measured"])?;
    let total = count(&ops["knownTriangles"])?;
    ensure!(
        measured <= count(&ops["placements"])? && count(&ops["placements"])? <= parts,
        "invalid operation counts"
    );
    if measured == 0 {
        ensure!(
            total == 0 && ops.get("largest").is_none(),
            "unexpected triangle evidence"
        );
    } else {
        let largest = &ops["largest"];
        fields(largest, &["triangles", "path"], &[])?;
        let n = count(&largest["triangles"])?;
        ensure!(
            largest["path"].is_string() && n <= total && total <= n.saturating_mul(measured),
            "invalid largest operation"
        );
    }
    let view = &v["viewport"];
    if view["status"] == "measured" {
        fields(view, &["status", "passes", "triangles", "drawCalls"], &[])?;
        count(&view["triangles"])?;
        count(&view["drawCalls"])?;
        for pass in view["passes"]
            .as_array()
            .context("missing viewport passes")?
        {
            fields(pass, &["name", "triangles", "drawCalls"], &[])?;
            ensure!(pass["name"].is_string(), "expected pass name");
            count(&pass["triangles"])?;
            count(&pass["drawCalls"])?;
        }
    } else {
        fields(view, &["status"], &[])?;
        ensure!(
            view["status"] == "skipped" || view["status"] == "unavailable",
            "invalid viewport status"
        );
    }
    Ok(())
}

impl Audit {
    pub(crate) fn run(self) -> Result<Value> {
        self.checked(None)
    }

    fn checked(self, expected: Option<&str>) -> Result<Value> {
        local(&self.subject)?;
        project::check_path(&self.subject)?;
        let (input, reports, placements) = if self.subject.is_dir() {
            ensure!(self.input.is_none(), "--input requires a Studio report");
            (Some(self.subject), vec![], vec![])
        } else {
            let mut raw = checked_json(&self.subject, 2, expected)?;
            if raw["schema"] == "brc.studio-handoff.v1" {
                fields(&raw, &["schema", "reports", "placements"], &[])?;
                let reports: Vec<Value> = serde_json::from_value(raw["reports"].take())?;
                ensure!(!reports.is_empty(), "expected Studio audit reports");
                (
                    self.input,
                    reports,
                    serde_json::from_value(raw["placements"].take())?,
                )
            } else {
                (self.input, vec![raw], vec![])
            }
        };
        ensure!(
            !self.groups || input.is_some(),
            "--groups requires an inventory folder or --input DIR"
        );
        let (bindings, limits) = if Path::new("brc.json")
            .symlink_metadata()
            .is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound)
        {
            (Bindings::default(), project::Groups::new())
        } else {
            let policy = Policy::parse(&read_policy(Path::new("brc.json"))?)?;
            (policy.bindings, policy.groups)
        };
        let assets = input
            .as_deref()
            .map(|dir| inventory(dir, self.groups.then_some(&limits)))
            .transpose()?
            .unwrap_or_default();
        let mut matches = vec![];
        for (i, report) in reports.iter().enumerate() {
            validate(report)?;
            let mesh = groups(&report["mesh"], true)?;
            let texture = groups(&report["texture"], false)?;
            let limit = mesh.len().max(texture.len());
            for (kind, map, rows) in [
                ("mesh", &bindings.mesh, mesh),
                ("texture", &bindings.texture, texture),
            ] {
                ensure!(
                    rows.len() == limit || report[kind]["omitted"] == 0,
                    "inconsistent Studio audit group limits"
                );
                for row in rows {
                    let id = row["id"].as_str().unwrap();
                    let name = map.get(id);
                    let source = name.and_then(|n| assets.get(n));
                    matches.push(json!({"report":i,"kind":kind,"group":id,"binding":name,
                        "id":source.map(|a| &a["id"]),"placements":row["placements"],"paths":row["paths"]}));
                }
            }
        }
        let by_id: BTreeMap<_, _> = assets
            .iter()
            .map(|(name, a)| (a["id"].as_str().unwrap(), name))
            .collect();
        let mut seen = BTreeSet::new();
        let mut hosts = vec![];
        for host in &placements {
            fields(host, &["id", "path"], &[])?;
            let id = host["id"].as_str().context("expected placement ID")?;
            let path = host["path"].as_str().context("expected placement path")?;
            ensure!(
                valid_id(id) && !path.is_empty() && seen.insert(path),
                "invalid placement or duplicate host path"
            );
            hosts.push(json!({"id":id,"path":path,"source":by_id.get(id)}));
        }
        Ok(
            json!({"schema":"brc.project-audit.v1","input":input,"assets":assets.into_values().collect::<Vec<_>>(),
            "reports":reports,"groups":matches,"placements":hosts}),
        )
    }
}

pub(super) fn placements(path: &Path, expected: &str) -> Result<BTreeMap<String, Vec<String>>> {
    let result = Audit {
        subject: path.to_owned(),
        input: None,
        groups: false,
    }
    .checked(Some(expected))?;
    let mut hosts = BTreeMap::<String, Vec<String>>::new();
    for row in result["placements"]
        .as_array()
        .context("missing placements")?
    {
        hosts
            .entry(row["id"].as_str().context("missing placement ID")?.into())
            .or_default()
            .push(
                row["path"]
                    .as_str()
                    .context("missing placement path")?
                    .into(),
            );
    }
    Ok(hosts)
}
