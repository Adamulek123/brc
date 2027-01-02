//! Agent operations share the CLI, worker and embedded response envelope.
use super::*;
use serde_json::{Value, json};
use std::io::Read;

mod delivery;
pub(crate) mod local;
mod project;
mod variants;

// Dynamic tool arguments, unlike a derived named struct, would otherwise
// silently take the last value of a repeated path, policy or budget.
pub(super) fn parse(bytes: &[u8]) -> Result<Value> {
    use serde::de::{Error, MapAccess, SeqAccess, Visitor};
    struct Named(Value);
    impl<'de> Deserialize<'de> for Named {
        fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
            d.deserialize_any(ArgsVisitor).map(Named)
        }
    }
    struct ArgsVisitor;
    impl<'de> Visitor<'de> for ArgsVisitor {
        type Value = Value;
        fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            f.write_str("JSON")
        }
        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Value, A::Error> {
            let mut out = serde_json::Map::new();
            while let Some(k) = map.next_key::<String>()? {
                if out.contains_key(&k) {
                    return Err(A::Error::custom(format!("duplicate field {k}")));
                }
                out.insert(k, map.next_value::<Named>()?.0);
            }
            Ok(Value::Object(out))
        }
        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Value, A::Error> {
            let mut out = Vec::new();
            while let Some(v) = seq.next_element::<Named>()? {
                out.push(v.0);
            }
            Ok(Value::Array(out))
        }
        fn visit_bool<E>(self, x: bool) -> Result<Value, E> {
            Ok(x.into())
        }
        fn visit_str<E>(self, x: &str) -> Result<Value, E> {
            Ok(x.into())
        }
        fn visit_unit<E>(self) -> Result<Value, E> {
            Ok(Value::Null)
        }
        fn visit_i64<E>(self, x: i64) -> Result<Value, E> {
            Ok(x.into())
        }
        fn visit_u64<E>(self, x: u64) -> Result<Value, E> {
            Ok(x.into())
        }
        fn visit_f64<E>(self, x: f64) -> Result<Value, E> {
            Ok(x.into())
        }
    }
    Ok(serde_json::from_slice::<Named>(bytes)?.0)
}

#[derive(clap::Subcommand, Serialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub(super) enum Tool {
    /// Experimental: build static GLB tiers and an opt-in client quality switcher.
    Variants(variants::Options),
    /// Check the working directory and optional Blender setup. Add --probe to test conversion.
    #[command(
        after_help = "Run brc doctor --probe --json for an offline conversion and verification check. Blender is optional. Exit 1 means a required check failed."
    )]
    Doctor {
        /// Convert a built-in GLB and verify the module offline in temporary storage.
        #[arg(long)]
        probe: bool,
    },
    /// Inspect a GLB before conversion without writing files.
    Inspect { input: PathBuf },
    /// Read the timeline of a trusted .blend without exporting or running its scripts.
    Timeline { input: PathBuf },
    /// Write a conservative repair to a new GLB next to the original.
    Repair {
        input: PathBuf,
        #[arg(long)]
        output: PathBuf,
    },
    /// Verify a Roblox module or exported GLB and optionally compare its SHA-256.
    /// For a manifest of approved files, use brc handoff instead.
    Verify {
        input: PathBuf,
        #[arg(long)]
        #[serde(skip_serializing_if = "Option::is_none")]
        sha256: Option<String>,
    },
    /// Verify a scene or pack and create a new local Studio place without opening Studio.
    #[command(
        after_help = "For a static GLB, run brc optimize prop.glb --format module --json first. On success, use result.selected.module as INPUT. No Studio import or upload is needed."
    )]
    Preview {
        input: PathBuf,
        /// New .rbxlx file (defaults to the module with extension replaced).
        #[arg(long)]
        output: Option<PathBuf>,
        /// Freeze static meshes in scene previews. Unsupported for packs.
        #[arg(long)]
        freeze_static: bool,
    },
    /// Batch verify SKU paths and SHA-256 hashes, save verdicts or recover approved files.
    #[command(
        after_help = "Audit: brc handoff MANIFEST --verdicts-out REPORT.json --json\nRecover: brc handoff MANIFEST --search DIR --stage DEST --json\nExit 1 includes per-SKU verdicts. Inspect the result before retrying."
    )]
    Handoff(automation::handoff::Options),
    /// Compare two PNGs, or two static GLBs in five CPU views with --out DIR.
    Compare {
        input: PathBuf,
        other: PathBuf,
        /// New directory for GLB report.json and standalone index.html.
        #[arg(long, value_name = "DIR")]
        #[serde(skip)]
        out: Option<PathBuf>,
        #[command(flatten)]
        #[serde(skip)]
        limits: scene::compare::Options,
    },
    /// Diagnose a receipt, including measured fit failures. Does not retry or verify.
    Explain { input: PathBuf },
    /// Build a packed scene. Use --against OLD.json to check changes in a revision.
    Pack {
        input: PathBuf,
        /// Preview resolved placements without building.
        #[arg(long)]
        plan: bool,
        /// Compare placements with the previous specification, with or without --plan.
        #[arg(long)]
        against: Option<PathBuf>,
    },
    /// Create an editable brc.json policy in this directory.
    Init {
        /// Preview the policy without creating brc.json.
        #[arg(long, alias = "dry-run")]
        plan: bool,
    },
    /// Inventory static GLBs or reconcile a Studio audit JSON with local sources.
    Audit(local::Audit),
    /// Verify a local handoff and prepare an index for manual preview in BRC Sync.
    Sync(local::Sync),
    /// Build changed props into new local revisions. Never contacts Studio.
    Watch(local::Watch),
    /// List project budgets or brc init defaults and the available optimize targets.
    Profiles,
    /// Fit a GLB, saved Blender frame or directory of static GLBs. Directories share one profile by default.
    #[command(
        after_help = "Read selected.decisions.visual_risks for advisory evidence and suggested checks, including with --fast."
    )]
    Optimize {
        #[arg(value_name = "FILE.glb|FILE.blend|DIR")]
        input: PathBuf,
        /// Default: auto prefers a static GLB per model and reports format_reason
        /// on module fallback. Pin glb or module to require that format.
        /// Use --format module with brc preview for a local place without uploads.
        #[arg(long)]
        #[serde(skip_serializing_if = "Option::is_none")]
        format: Option<fit::Format>,
        /// Keep GLB nodes, local pivots and mesh links. Requires --format glb.
        #[arg(long)]
        preserve_structure: bool,
        /// Copy verified final selections and a handoff manifest to a new project folder.
        /// Plain scored optimize DIR defaults to the first unused Import1, Import2, ...
        /// Use --out with --json to include delivery and the folder report.
        #[arg(long, value_name = "DIR", conflicts_with = "fast")]
        #[serde(skip_serializing_if = "Option::is_none")]
        out: Option<PathBuf>,
        /// Reuse verified folder fits in this project. Keep runs/ for evidence.
        #[arg(long, value_name = "PATH", conflicts_with = "fast")]
        #[serde(skip_serializing_if = "Option::is_none")]
        cache_dir: Option<PathBuf>,
        /// Apply brc.json groups to direct child directories under one input root.
        #[arg(long, conflicts_with_all = ["combined", "fast"])]
        groups: bool,
        /// Compare grouped output hashes and list visual checks for new or changed IDs.
        #[arg(long, value_name = "HANDOFF.json", requires_all = ["groups", "out"])]
        #[serde(skip_serializing_if = "Option::is_none")]
        against: Option<PathBuf>,
        /// For a successful folder export, save the detailed result as report.json
        /// in --out and return a compact list of assets and review warnings.
        #[arg(long, requires = "out")]
        compact_reply: bool,
        /// Directory totals JSON (triangles, parts, texture_bytes, packet_bytes, optional path weights).
        #[arg(long, value_name = "FILE")]
        #[serde(skip_serializing_if = "Option::is_none")]
        combined: Option<PathBuf>,
        /// Profile in brc.json (default: standard).
        #[arg(long)]
        #[serde(skip_serializing_if = "Option::is_none")]
        profile: Option<String>,
        /// Choose a budget. Auto tries increasing triangle ceilings until the visual checks pass.
        #[arg(long, conflicts_with = "profile", value_parser = TARGETS)]
        #[serde(skip_serializing_if = "Option::is_none")]
        target: Option<String>,
        #[arg(long)]
        plan: bool,
        /// On GLB refusal, probe up to eight lower-detail candidates without writing a module.
        #[arg(long)]
        probe_recovery: bool,
        /// Draft the first budget-compliant asset without visual scoring or normal transfer.
        #[arg(long)]
        fast: bool,
        /// Require five additional opaque silhouette and base-color checks for a static GLB.
        #[arg(long, conflicts_with_all = ["fast", "reference"])]
        multi_angle: bool,
        #[arg(long)]
        brief: bool,
        #[arg(long)]
        #[serde(skip_serializing_if = "Option::is_none")]
        reference: Option<PathBuf>,
    },
    /// Estimate per-map costs and fit search limits without creating files.
    Estimate {
        input: PathBuf,
        #[arg(long, default_value = "standard")]
        profile: String,
    },
    /// List old rejected fit manifests. --apply requires the digest of that exact list.
    Clean {
        #[arg(long, default_value_t = 7)]
        days: u64,
        #[arg(long)]
        apply: Option<String>,
    },
}

fn read(path: &Path) -> Result<Vec<u8>> {
    let file = fs::File::open(path).with_context(|| format!("open {}", path.display()))?;
    ensure!(file.metadata()?.is_file(), "expected regular file");
    let mut bytes = Vec::new();
    file.take(65537).read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= 65536, "maximum 64 KiB");
    Ok(bytes)
}
pub(super) fn pack_spec(input: &Path) -> Result<Value> {
    let mut req = parse(&read(input)?)?;
    ensure!(
        req.is_object() && req.get("op").is_none_or(|v| v == "pack"),
        "expected a pack specification"
    );
    req["op"] = json!("pack");
    Ok(req)
}

impl Tool {
    pub(super) fn execute_folder(self, pending: &mut asset_report::Pending) -> Result<Value> {
        let mut request = serde_json::to_value(self)?;
        if request.get("out").is_none() {
            request["out"] = json!(project::review::destination()?);
        }
        policy(&request, Some(pending))
    }

    pub fn execute(self) -> Result<Value> {
        match self {
            // Only the CLI can safely re-run current_exe(). Embedded hosts and MCP stay read-only.
            Self::Doctor { probe } => Ok(automation::doctor::run(probe)),
            Self::Preview {
                input,
                output,
                freeze_static,
            } => automation::preview(&input, output, freeze_static),
            Self::Handoff(options) => options.run(),
            Self::Variants(options) => options.run(),
            Self::Compare {
                ref input,
                ref other,
                ref out,
                ref limits,
            } => {
                if let Some(dir) = out {
                    return scene::compare::run(input, other, dir, limits);
                }
                ensure!(
                    ![input, other]
                        .iter()
                        .any(|p| p.extension().is_some_and(|s| s.eq_ignore_ascii_case("glb"))),
                    "GLB comparison requires two .glb files and --out DIR"
                );
                run(&serde_json::to_value(self)?)
            }
            Self::Pack {
                input,
                plan,
                against,
            } => {
                let mut req = pack_spec(&input)?;
                if plan {
                    req["plan"] = json!(true);
                }
                let Some(path) = against else {
                    return pack::run(&req);
                };
                // Validate both specifications before any build writes files.
                let mut before = pack_spec(&path)?;
                before["plan"] = json!(true);
                let old = pack::run(&before)?;
                let preview = req["plan"] == true;
                let mut planned = req.clone();
                planned["plan"] = json!(true);
                let mut result = pack::run(&planned)?;
                let diff = pack::diff(&old, &result);
                if preview {
                    result["plan"]["diff"] = diff;
                } else {
                    result = pack::run(&req)?;
                    result["diff"] = diff;
                }
                Ok(result)
            }
            Self::Clean { days, apply } => clean(days, apply),
            Self::Init { plan: true } => Ok(json!({
                "status":"planned","config":"brc.json","policy":initial_policy()
            })),
            Self::Init { plan: false } => init(),
            Self::Audit(options) => options.run(),
            Self::Sync(options) => options.run(),
            Self::Watch(options) => options.run(),
            _ => run(&serde_json::to_value(self)?),
        }
    }
}

pub(super) const TARGETS: [&str; 5] = [
    "roblox-compact",
    "roblox-mobile",
    "roblox-detailed",
    "roblox-hero",
    "roblox-auto",
];
const COMPACT: Budget = Budget {
    triangles: 1500,
    texture_bytes: 98304,
    parts: 12,
    packet_bytes: 800000,
};
const DETAILED: Budget = Budget {
    triangles: 10000,
    packet_bytes: 4800000,
    ..STANDARD
};
const HERO: Budget = Budget {
    triangles: 16000,
    packet_bytes: 6400000,
    ..STANDARD
};
fn target_policy(target: &str) -> Result<(&'static str, Budget)> {
    Ok(match target {
        "roblox-compact" => ("compact", COMPACT),
        "roblox-mobile" => ("standard", STANDARD),
        "roblox-detailed" => ("detailed", DETAILED),
        "roblox-hero" => ("hero", HERO),
        // An existing project's standard limits always bound the automatic search.
        "roblox-auto" => ("standard", HERO),
        _ => anyhow::bail!("unknown optimize target"),
    })
}
const STANDARD: Budget = Budget {
    triangles: 6000,
    texture_bytes: 1310720,
    parts: 24,
    packet_bytes: 3200000,
};

pub(super) const OPTIMIZE_FORMAT: fit::Format = fit::Format::Auto;

pub(super) fn optimize_capabilities() -> Value {
    let targets: BTreeMap<_, _> = TARGETS
        .into_iter()
        .map(|name| {
            let (profile, fallback) = target_policy(name).expect("known target");
            (name, json!({"profile":profile,"fallback":fallback}))
        })
        .collect();
    json!({"compact_reply":{"requires":"optimize DIR with out","on_success":"delivery.report contains the detailed result"},"out":{"path":"new relative directory","requires":"scored optimize","manifest":"delivery.manifest"},"directory":project::capabilities(),"targets":targets,
        "format":fit::format_schema(OPTIMIZE_FORMAT),
        "preserve_structure":fit::structure_schema(),
        "single_file_cli":{"command":"brc optimize FILE","format":OPTIMIZE_FORMAT,"profile":"standard",
            "fallback":"roblox-mobile","with_target_or_profile":OPTIMIZE_FORMAT},
        "glb":{"inputs":["glb","blend"],"scope":"opaque static props","output":"selected.glb","digest":"selected.glb_sha256","bytes":"selected.glb_bytes","packet_bytes":"equivalent BRC packet, not GLB size"},"auto":{"target":"roblox-auto","triangle_steps":fit::STEPS,"multi_angle":"automatic on GLB without a supplied reference","conflicts":["fast"]},
        "recovery":fit::recovery::capabilities(),
        "automatic":["coverage_control","adaptive_glb","normal_transfer_with_retry"],
        "fast":{"visual":"disabled","normal_transfer":false,"requires":"optimize","conflicts":["reference","multi_angle"]},
        "multi_angle":crate::scene::angles::policy(),
        "conflicts":["target","profile"]})
}

fn initial_policy() -> Value {
    json!({"version":1,"profiles":{
        "compact":COMPACT,"detailed":DETAILED,"hero":HERO,
        "tight":{"triangles":3000,"texture_bytes":524288,"parts":12,"packet_bytes":1600000},
        "standard":STANDARD
    }})
}

fn init() -> Result<Value> {
    let path = Path::new("brc.json");
    let config = initial_policy();
    let mut file = fs::File::create_new(path)
        .context("cannot create brc.json, existing policies are never replaced")?;
    serde_json::to_writer_pretty(&mut file, &config)?;
    writeln!(file)?;
    file.flush()?;
    Ok(json!({"config":path,"policy":config}))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Policy {
    version: u32,
    #[serde(default)]
    groups: project::Groups,
    profiles: BTreeMap<String, Budget>,
    #[serde(default)]
    bindings: local::Bindings,
}
#[derive(Clone, Copy, Deserialize, Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
struct Budget {
    triangles: u32,
    texture_bytes: u64,
    packet_bytes: u64,
    parts: u64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Job {
    op: String,
    input: PathBuf,
    profile: Option<String>,
    target: Option<String>,
    combined: Option<PathBuf>,
    out: Option<PathBuf>,
    cache_dir: Option<PathBuf>,
    #[serde(default)]
    groups: bool,
    against: Option<PathBuf>,
    #[serde(default)]
    compact_reply: bool,
    format: Option<fit::Format>,
    #[serde(default)]
    preserve_structure: bool,
    #[serde(default)]
    plan: bool,
    #[serde(default)]
    brief: bool,
    #[serde(default)]
    fast: bool,
    #[serde(default)]
    probe_recovery: bool,
    #[serde(default)]
    multi_angle: bool,
    reference: Option<PathBuf>,
}

impl Policy {
    fn parse(bytes: &[u8]) -> Result<Self> {
        let raw = parse(bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(bytes))
            .context("invalid JSON in brc.json")?;
        ensure!(
            raw["profiles"].as_object().is_some_and(|p| !p.is_empty()
                && p.iter()
                    .all(|(name, v)| !name.trim().is_empty() && v.is_object())),
            "expected named profiles in brc.json"
        );
        if let Some(groups) = raw.get("groups") {
            project::validate_groups(groups)?;
        }
        ensure!(
            raw.get("bindings").is_none_or(Value::is_object),
            "expected bindings object in brc.json"
        );
        let cfg: Self = serde_json::from_value(raw).context("invalid policy in brc.json")?;
        ensure!(cfg.version == 1, "unsupported brc.json version");
        cfg.bindings.validate()?;
        for (name, budget) in &cfg.profiles {
            ensure!(
                (16..=HERO.triangles).contains(&budget.triangles),
                "profile {name:?} in brc.json requires triangles in 16..=16000"
            );
        }
        Ok(cfg)
    }

    fn limits(&self, profile: &str, ceiling: Option<Budget>) -> Result<Budget> {
        let &limits = self.profiles.get(profile).with_context(|| {
            format!("unknown profile {profile:?} in brc.json. Run brc profiles --json to list available profiles")
        })?;
        if let Some(ceiling) = ceiling {
            ensure!(
                limits.triangles <= ceiling.triangles,
                "profile {profile} exceeds this target's {} triangle ceiling, use --profile {profile} explicitly or lower its limit",
                ceiling.triangles
            );
        }
        Ok(limits)
    }
}

fn profile_report(bytes: Option<&[u8]>) -> Result<Value> {
    let cfg = match bytes {
        Some(data) => Policy::parse(data)?,
        None => serde_json::from_value(initial_policy())?,
    };
    let mut targets = BTreeMap::new();
    for target in TARGETS {
        let (profile, fallback) = target_policy(target)?;
        if bytes.is_none() {
            // Auto uses hero limits until a project supplies its own standard.
            targets.insert(target, json!({"limits":fallback}));
        } else if let Ok(limits) = cfg.limits(profile, Some(fallback)) {
            // A missing or over-ceiling project profile blocks just this target.
            targets.insert(target, json!({"profile":profile,"limits":limits}));
        }
    }
    let mut report = json!({"op":"profiles","version":cfg.version,"profiles":cfg.profiles,"targets":targets,
        "requires_init_for_profile":bytes.is_none()});
    if let Some(data) = bytes {
        report["source"] = json!("brc.json");
        report["sha256"] = json!(hash(data));
    } else {
        report["source"] = json!("builtin");
        report["next"] = json!(
            "Run brc init before using --profile NAME or brc estimate. You can use --target without brc.json."
        );
    }
    Ok(report)
}

pub(super) fn profiles() -> Result<Value> {
    let path = Path::new("brc.json");
    if path
        .symlink_metadata()
        .is_err_and(|e| e.kind() == io::ErrorKind::NotFound)
    {
        return profile_report(None);
    }
    profile_report(Some(&read_policy(path)?))
}

fn read_policy(path: &Path) -> Result<Vec<u8>> {
    ensure!(
        project::regular(path).context("check brc.json")?.is_file(),
        "expected a regular brc.json file"
    );
    read(path).context("read brc.json")
}

fn resolve_policy(job: &Job) -> Result<(Budget, Value, project::Groups)> {
    let path = Path::new("brc.json");
    let preset = job.target.as_deref().map(target_policy).transpose()?;
    let profile = preset
        .as_ref()
        .map(|(name, _)| *name)
        .or(job.profile.as_deref())
        .unwrap_or("standard");
    let mut policy = json!({"profile":profile});
    if let Some(target) = &job.target {
        ensure!(job.op == "optimize", "target requires optimize");
        ensure!(job.profile.is_none(), "target conflicts with profile");
        policy["target"] = json!(target);
    }
    // Format never changes the budget. A named profile always needs a policy.
    if job.op == "optimize" && job.profile.is_none() {
        // A broken link or unreadable project must not bypass the user's limits.
        match path.symlink_metadata() {
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                policy["source"] = json!("builtin");
                return Ok((
                    preset.map_or(STANDARD, |(_, budget)| budget),
                    policy,
                    BTreeMap::new(),
                ));
            }
            Err(e) => return Err(e).context("check brc.json"),
            Ok(_) => policy["source"] = json!("brc.json"),
        }
    }
    let bytes = read_policy(path).with_context(|| {
        if path.symlink_metadata().is_err_and(|e| e.kind() == io::ErrorKind::NotFound) {
            "No brc.json in this directory. Run from the project directory or run brc init and define the requested profile"
        } else {
            "Check that brc.json is a readable policy file"
        }
    })?;
    let cfg = Policy::parse(&bytes)?;
    let limits = cfg.limits(profile, preset.map(|(_, ceiling)| ceiling))?;
    policy["sha256"] = json!(hash(&bytes));
    Ok((limits, policy, cfg.groups))
}

impl Job {
    fn fit(&self, input: &Path, budget: Budget) -> Result<Value> {
        let mut spec = serde_json::to_value(budget)?;
        spec["input"] = json!(input);
        spec["preserve_structure"] = json!(self.preserve_structure);
        if let Some(format) = self.format {
            spec["format"] = json!(format);
        }
        spec["plan"] = json!(self.op == "estimate" || self.plan);
        spec["probe_recovery"] = json!(self.probe_recovery);
        spec["multi_angle"] = json!(self.multi_angle);
        if let Some(path) = &self.reference {
            spec["reference"] = json!(path);
        }
        serde_json::from_value::<fit::Fit>(spec)?.optimize(
            self.brief,
            self.fast,
            self.target.as_deref() == Some("roblox-auto"),
        )
    }
}

fn policy(request: &Value, pending: Option<&mut asset_report::Pending>) -> Result<Value> {
    ensure!(
        !request.as_object().unwrap().values().any(Value::is_null),
        "omit unused options instead of passing null"
    );
    let mut job: Job = serde_json::from_value(request.clone())?;
    ensure!(
        job.op == "optimize" || request.get("preserve_structure").is_none(),
        "preserve_structure requires optimize"
    );
    if job.groups {
        for path in job.out.iter().chain(&job.against) {
            project::grouped_path(path)?;
        }
    }
    if let Some(out) = &job.out {
        delivery::check(&job, out)?;
    }
    let directory = job.op == "optimize" && job.input.is_dir();
    ensure!(
        !job.groups || directory && job.combined.is_none() && !job.fast,
        "groups requires scored optimize DIR without combined"
    );
    ensure!(
        job.against.is_none() || job.groups && job.out.is_some(),
        "against requires groups and out"
    );
    ensure!(
        job.cache_dir.is_none() || directory && !job.fast,
        "cache_dir requires scored optimize DIR"
    );
    ensure!(
        !directory || !job.preserve_structure,
        "preserve_structure requires a single .glb file"
    );
    ensure!(
        !job.compact_reply || directory && job.out.is_some(),
        "compact_reply requires optimize DIR with out"
    );
    if job.op == "optimize" {
        job.format.get_or_insert(OPTIMIZE_FORMAT);
    } else {
        ensure!(job.format.is_none(), "format requires optimize");
    }
    ensure!(
        directory || job.combined.is_none(),
        "combined requires optimize DIR"
    );
    if directory && Path::new("brc.json").symlink_metadata().is_ok() {
        project::regular(Path::new("brc.json"))?;
    }
    let (limits, policy, groups) = resolve_policy(&job)?;
    let estimate = job.op == "estimate";
    ensure!(
        !estimate || !request.as_object().unwrap().contains_key("fast"),
        "fast requires optimize"
    );
    ensure!(
        !job.fast || job.reference.is_none(),
        "fast conflicts with reference. Remove --fast to score the supplied reference"
    );
    ensure!(
        !estimate || request.get("multi_angle").is_none(),
        "multi_angle requires optimize"
    );
    ensure!(
        !estimate || request.get("probe_recovery").is_none(),
        "probe_recovery requires optimize"
    );
    let auto = job.target.as_deref() == Some("roblox-auto");
    ensure!(
        !auto || !job.fast,
        "roblox-auto requires visual checks, omit fast or choose a fixed target"
    );
    if directory {
        ensure!(
            !job.fast || !job.multi_angle,
            "fast conflicts with multi_angle"
        );
        let previous = job.against.as_deref().map(delivery::previous).transpose()?;
        let mut review = pending
            .as_ref()
            .map(|_| project::review::Gallery::default());
        let mut result = project::run(&job, limits, policy, &groups, review.as_mut())?;
        // Compact delivery replaces the fit rows. Retain only the measurements
        // needed for review and wait for verification before claiming success.
        let review = review.map(|gallery| gallery.prepare(&result));
        delivery::publish(&job, &mut result, previous)?;
        if let (Some(review), Some(pending)) = (review, pending) {
            review.finish(&mut result, pending);
        }
        return Ok(result);
    }
    let mut result = job.fit(&job.input, limits)?;
    if estimate {
        result["estimates"]=json!([256u64,128,64,32].map(|size|{
            let bytes=4*size*size;
            json!({"atlas_size":size,"rgba_bytes_per_full_map":bytes,"max_full_maps":(limits.texture_bytes/bytes).min(5),
                "base64_bytes_per_full_map":4*bytes.div_ceil(3)})
        }));
    }
    result["policy"] = policy;
    delivery::publish(&job, &mut result, None)?;
    Ok(result)
}
pub(super) fn run(request: &Value) -> Result<Value> {
    match request["op"].as_str() {
        Some("pack") => pack::run(request),
        Some("handoff") => {
            let mut args = request.clone();
            args.as_object_mut()
                .context("expected a handoff object")?
                .remove("op");
            automation::handoff::request(None, &args)
        }
        Some("init") => {
            ensure!(
                request.as_object().unwrap().len() == 1,
                "init takes no arguments"
            );
            init()
        }
        Some("optimize" | "estimate") => policy(request, None),
        _ => automation::run(request, None),
    }
}

// Delete only a rejected mobile fit manifest in an otherwise empty directory.
// Never follow a redirected run directory or recursively delete a tree.
fn clean(days: u64, apply: Option<String>) -> Result<Value> {
    let age = std::time::Duration::from_secs(days.checked_mul(86400).context("invalid age")?);
    let root = std::env::current_dir()?.canonicalize()?.join("runs");
    let mut files = BTreeMap::new();
    if root.try_exists()? {
        ensure!(
            root.symlink_metadata()?.is_dir() && root.canonicalize()? == root,
            "runs must be a local directory"
        );
        for entry in fs::read_dir(&root)? {
            let item = entry?;
            let dir = item.path();
            let name = item.file_name();
            let Some(name) = name.to_str() else { continue };
            let Some(tail) = name.strip_prefix("fit-") else {
                continue;
            };
            if tail.split('-').count() != 4
                || !tail.split('-').all(|n| n.parse::<u64>().is_ok())
                || !item.file_type()?.is_dir()
                || dir.canonicalize()? != dir
            {
                continue;
            }
            let path = dir.join("manifest.json");
            if !path.try_exists()?
                || !path.symlink_metadata()?.is_file()
                || path.canonicalize()? != path
                || path.metadata()?.modified()?.elapsed().unwrap_or_default() < age
                || fs::read_dir(&dir)?.count() != 1
            {
                continue;
            }
            let Ok(bytes) = read(&path) else { continue };
            let Ok(report) = parse(&bytes) else {
                continue;
            };
            if report["module_only"] == true
                && report["profile"] == "mobile"
                && report.get("game_module").is_none()
                && report.get("glb").is_none()
                && report["evidence"] == json!(Path::new("runs").join(name))
                && (report["gate_passed"] == false || report["resources"]["passed"] == false)
            {
                files.insert(name.to_owned(), (hash(&bytes), bytes.len()));
            }
        }
    }
    let digest = hash(&serde_json::to_vec(&(&root, &files))?);
    if let Some(approval) = &apply {
        ensure!(
            approval == &digest,
            "cleanup plan changed, review a fresh dry run"
        );
        for (dir, (sha, _)) in &files {
            let d = root.join(dir);
            let f = d.join("manifest.json");
            ensure!(
                d.canonicalize()? == d && f.canonicalize()? == f && hash(&read(&f)?) == *sha,
                "changed manifest"
            );
            fs::remove_file(f)?;
            fs::remove_dir(d)?;
        }
    }
    Ok(
        json!({"days":days,"count":files.len(),"bytes":files.values().map(|x|x.1).sum::<usize>(),
        "directories":files.keys().collect::<Vec<_>>(),"digest":digest,"applied":apply.is_some()}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn auto_switches_from_hero_to_standard_after_init() -> Result<()> {
        let builtin = profile_report(None)?;
        let bytes = serde_json::to_vec(&initial_policy())?;
        let local = profile_report(Some(&bytes))?;
        assert_eq!(builtin["profiles"], local["profiles"]);
        assert_eq!(builtin["targets"]["roblox-auto"], json!({"limits":HERO}));
        assert_eq!(
            local["targets"]["roblox-auto"],
            json!({"profile":"standard","limits":STANDARD})
        );
        Ok(())
    }

    #[test]
    fn targets_require_their_project_profile_within_the_ceiling() -> Result<()> {
        let config = json!({"version":1,"profiles":{"standard":DETAILED,"prop":COMPACT}});
        let report = profile_report(Some(&serde_json::to_vec(&config)?))?;
        assert_eq!(report["profiles"], config["profiles"]);
        assert_eq!(
            report["targets"],
            json!({"roblox-auto":{"profile":"standard","limits":DETAILED}})
        );
        Ok(())
    }

    #[test]
    fn listing_rejects_duplicate_names_and_out_of_range_budgets() {
        let duplicate = br#"{"version":1,"profiles":{"p":{},"p":{}}}"#;
        let error = profile_report(Some(duplicate)).unwrap_err();
        assert!(format!("{error:#}").contains("duplicate field p"));
        for triangles in [15, 16001] {
            let mut cfg = initial_policy();
            cfg["profiles"]["tight"]["triangles"] = json!(triangles);
            assert!(profile_report(Some(cfg.to_string().as_bytes())).is_err());
        }
    }
}
