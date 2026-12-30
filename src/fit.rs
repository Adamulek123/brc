//! A deterministic, bounded search for a mobile module or static GLB.
use super::*;
pub(crate) mod recovery;
use serde_json::{Value, json};

pub(super) const STEPS: [usize; 4] = [1500, 6000, 10000, 16000];

#[derive(Clone, Copy, Default, PartialEq, Eq, clap::ValueEnum, Deserialize, Serialize)]
#[serde(rename_all = "lowercase", try_from = "String")]
pub(super) enum Format {
    #[default]
    Module,
    Glb,
    Auto,
}

// Match the CLI and the string-only JSON schema. Serde's default enum
// decoder would also accept {"glb":null} and start writing files.
impl TryFrom<String> for Format {
    type Error = String;

    fn try_from(value: String) -> Result<Self, Self::Error> {
        <Self as clap::ValueEnum>::from_str(&value, false)
    }
}

pub(super) fn structure_schema() -> Value {
    json!({"type":"boolean","default":false,"description":"Preserve nodes, local pivots and linked meshes. Requires a single static GLB and explicit format glb. Uses standard layout without normal transfer."})
}

pub(super) fn format_schema(default: Format) -> Value {
    json!({"type":"string","enum":["module","glb","auto"],"default":default,
        "description":"auto prefers an opaque static GLB and reports format_reason for a module fallback. glb requires static export. A .blend fit captures only the saved frame."})
}

#[derive(Clone, clap::Args, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Fit {
    /// Static GLB or a Blender scene evaluated at its saved frame.
    pub input: PathBuf,
    /// Output a Roblox module (default), require a static GLB, or prefer one with auto.
    #[arg(long)]
    #[serde(
        default,
        deserialize_with = "optional",
        skip_serializing_if = "Option::is_none"
    )]
    format: Option<Format>,
    /// Keep GLB nodes, local pivots and mesh links. Requires --format glb.
    #[arg(long)]
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    preserve_structure: bool,
    /// Maximum triangles in the resulting asset (16 to 6000).
    #[arg(long)]
    triangles: usize,
    /// Maximum bytes in decoded RGBA maps.
    #[arg(long)]
    texture_bytes: u64,
    /// Maximum bytes in the serialized scene packet.
    #[arg(long)]
    packet_bytes: u64,
    /// Maximum number of runtime mesh chunks.
    #[arg(long)]
    #[serde(
        default,
        deserialize_with = "optional",
        skip_serializing_if = "Option::is_none"
    )]
    parts: Option<u64>,
    /// Independent first lit view (opaque 256 x 256 PNG), replacing the 512px atlas control.
    #[arg(long, conflicts_with = "budget_only")]
    #[serde(
        default,
        deserialize_with = "optional",
        skip_serializing_if = "Option::is_none"
    )]
    pub reference: Option<PathBuf>,
    /// Explicitly skip visual scoring.
    #[arg(long)]
    #[serde(default)]
    budget_only: bool,
    /// Compare geometric sample coverage in the generated lit control. Also report brightness-based metrics.
    #[arg(long, conflicts_with_all = ["budget_only", "reference"])]
    #[serde(default)]
    coverage_control: bool,
    /// Also compare five opaque silhouette and base-color views against the decoded GLB.
    #[arg(long, conflicts_with_all = ["budget_only", "reference"])]
    #[serde(default)]
    multi_angle: bool,
    /// Redistribute texture space and preserve attached details for native GLBs.
    #[arg(long)]
    #[serde(default)]
    adaptive: bool,
    /// Transfer source shading to reduced surfaces with unique UVs (requires --adaptive).
    #[arg(long)]
    #[serde(default)]
    bake_normals: bool,
    #[arg(skip)]
    #[serde(skip)]
    automatic: bool,
    #[arg(skip)]
    #[serde(skip)]
    ascending: bool,
    /// On GLB refusal, test up to eight lower-detail candidates without writing a module.
    #[arg(long)]
    #[serde(default)]
    probe_recovery: bool,
    /// Check inputs and describe the search without loading Blender or writing files.
    #[arg(long)]
    #[serde(default)]
    pub plan: bool,
    /// Omit per-candidate issue detail.
    #[arg(long)]
    #[serde(skip)]
    pub brief: bool,
}

// Accept an omitted field with serde(default), but reject an explicit null.
pub(crate) fn optional<'de, D: serde::Deserializer<'de>, T: Deserialize<'de>>(
    d: D,
) -> Result<Option<T>, D::Error> {
    T::deserialize(d).map(Some)
}

pub(super) fn present<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<Fit>, D::Error> {
    let raw = <&serde_json::value::RawValue>::deserialize(d)?;
    if !raw.get().starts_with('{') {
        return Err(serde::de::Error::custom("fit requires an object"));
    }
    serde_json::from_str(raw.get())
        .map(Some)
        .map_err(serde::de::Error::custom)
}

pub(super) fn schema(mcp: bool) -> Value {
    let source = if mcp {
        "Relative path to a static GLB under the server root"
    } else {
        "Path to a static GLB or .blend scene"
    };
    json!({"type":"object","additionalProperties":false,
    "required":["input","triangles","texture_bytes","packet_bytes"],
    "properties":{
        "input":{"type":"string","description":source},
        "format":format_schema(Format::default()),
        "preserve_structure":structure_schema(),
        "triangles":{"type":"integer","minimum":16,"maximum":6000},
        "texture_bytes":{"type":"integer","minimum":0,"description":"Total decoded RGBA map bytes"},
        "packet_bytes":{"type":"integer","minimum":0,"description":"Scene JSON packet bytes"},
        "parts":{"type":"integer","minimum":0,"description":"Runtime mesh chunk count"},
        "reference":{"type":"string","description":"Optional opaque 256px first lit PNG, replaces internal comparison"},
        "budget_only":{"type":"boolean","default":false,"description":"Disable visual scoring. Incompatible with reference."},
        "coverage_control":{"type":"boolean","default":false,"description":"Use raster coverage and lit RGB for automatic comparison of dark surfaces. Incompatible with reference and budget_only."},
        "multi_angle":{"type":"boolean","default":false,"description":"Also check five opaque GLB views. Requires a generated control and conflicts with reference and budget_only."},
        "adaptive":{"type":"boolean","default":false,"description":"Use detail-aware allocation for static GLBs."},
        "bake_normals":{"type":"boolean","default":false,"description":"Transfer source normals on eligible reduced surfaces. Requires adaptive. Can increase texture bytes."},
        "probe_recovery":{"type":"boolean","default":false,"description":"On GLB rejection, measure up to eight alternatives under the original caps and scoring mode without module output."},
        "plan":{"type":"boolean","default":false,"description":"Validate only, no writes or measured verdict"}
    }})
}

impl Fit {
    fn has_extension(&self, ext: &str) -> bool {
        self.input
            .extension()
            .is_some_and(|s| s.eq_ignore_ascii_case(ext))
    }

    fn validate(&self) -> Result<bool> {
        ensure!(self.input.to_str().is_some(), "input path must be UTF-8");
        let direct = self.has_extension("glb");
        ensure!(
            !self.preserve_structure
                || (direct && self.format == Some(Format::Glb) && !self.adaptive),
            "preserve_structure requires a static .glb input, --format glb and standard layout (omit adaptive and bake_normals)"
        );
        ensure!(
            !self.multi_angle || (direct && !self.budget_only && self.reference.is_none()),
            "multi_angle requires a static GLB and generated control (no fast, budget_only or reference)"
        );
        ensure!(
            !self.bake_normals || self.adaptive,
            "bake_normals requires adaptive"
        );
        ensure!(
            direct || !self.adaptive,
            "adaptive allocation requires a static GLB"
        );
        ensure!(
            direct || self.has_extension("blend"),
            "fit expects .glb or .blend, got {:?}. Export a static binary glTF (.glb) with embedded assets or save the Blender scene as .blend",
            self.input
        );
        ensure!(
            direct || !self.probe_recovery,
            "probe_recovery requires a static GLB"
        );
        let maximum = if self.automatic { 16000 } else { 6000 };
        ensure!(
            (16..=maximum).contains(&self.triangles),
            "triangles must be in 16..{maximum}"
        );
        ensure!(
            !self.budget_only || self.reference.is_none(),
            "budget_only conflicts with reference"
        );
        ensure!(
            !self.coverage_control || (!self.budget_only && self.reference.is_none()),
            "coverage_control requires an automatic control"
        );
        Ok(direct)
    }

    pub fn optimize(self, brief: bool, fast: bool, ascending: bool) -> Result<Value> {
        let fit = self.optimized(fast, ascending);
        if fit.plan {
            return fit.run(brief);
        }
        let mut result = fit
            .run(brief)
            .with_context(|| format!("optimize {:?}", fit.input))?;
        if result["selected"].is_null() {
            result["diagnosis"] = diagnosis::rejected(&result);
        }
        Ok(result)
    }

    pub(super) fn optimized(mut self, fast: bool, ascending: bool) -> Self {
        self.automatic = true;
        self.ascending = ascending;
        self.multi_angle |= ascending && self.has_extension("glb") && self.reference.is_none();
        self.budget_only = fast;
        self.coverage_control = !fast && self.reference.is_none();
        self.adaptive = !self.preserve_structure && !fast && self.has_extension("glb");
        self.bake_normals = self.adaptive;
        self
    }

    pub fn run(&self, brief: bool) -> Result<Value> {
        self.execute(brief, None, &mut scene::FitGroup::default())
    }

    pub(super) fn execute(
        &self,
        brief: bool,
        blender: Option<&mut scene::Blender>,
        group: &mut scene::FitGroup,
    ) -> Result<Value> {
        let start = Instant::now();
        let mut report = self.search(brief, blender, group, false)?;
        if !self.plan {
            if report["selected"].is_null() {
                self.diagnose(&mut report, group);
            }
            report["ms"] = json!((start.elapsed() + group.take_preparation()).as_millis());
        }
        Ok(report)
    }

    fn search(
        &self,
        brief: bool,
        blender: Option<&mut scene::Blender>,
        group: &mut scene::FitGroup,
        probe: bool,
    ) -> Result<Value> {
        let direct = self.validate()?;
        // Recovery captures an in-memory packet. Its retry carries the requested format.
        let format = if probe {
            Format::Module
        } else {
            self.format.unwrap_or_default()
        };
        if let Some(path) = &self.reference {
            agent::reference(path)?;
        }

        let limits = scene::resources::Limits::mobile(
            self.triangles,
            self.texture_bytes,
            self.packet_bytes,
            self.parts,
        );
        // A coarse system clock can give concurrent fits the same timestamp.
        use std::sync::atomic::{AtomicU64, Ordering};
        static LAST: AtomicU64 = AtomicU64::new(0);
        let now = u64::try_from(SystemTime::now().duration_since(UNIX_EPOCH)?.as_nanos())?;
        let old = LAST
            .fetch_update(Ordering::Relaxed, Ordering::Relaxed, |x| {
                Some(now.max(x + 1))
            })
            .unwrap();
        let prefix = format!("fit-{}-{}", std::process::id(), now.max(old + 1));
        let control = !self.budget_only && self.reference.is_none();
        let mut jobs = vec![];
        if control {
            jobs.push(Args {
                input: Some(self.input.clone()),
                name: Some(format!("{prefix}-control")),
                direct_glb: direct,
                atlas_size: Some(512),
                budget: Some(2_000_000),
                lods: Some(1),
                fit_baseline: true,
                fit_adaptive: self.adaptive,
                fit_search: true,
                module_only: true,
                relightable: true,
                ..Default::default()
            });
        }
        let mut budgets = [
            self.triangles,
            (self.triangles / 2).max(16),
            (self.triangles / 4).max(16),
        ]
        .to_vec();
        if self.ascending {
            budgets = STEPS.map(|step| step.min(self.triangles)).to_vec();
        }
        budgets.dedup();
        if probe {
            budgets.truncate(1);
        }
        for &budget in &budgets {
            // Gate the measured geometry at each step, including indivisible pieces.
            let step_limits = if self.ascending {
                scene::resources::Limits::mobile(
                    budget,
                    self.texture_bytes,
                    self.packet_bytes,
                    self.parts,
                )
            } else {
                limits.clone()
            };
            for size in [256, 128, 64, 32] {
                // Retry a rejected transfer at the same resolution before dropping detail.
                for retry in 0..=usize::from(self.automatic && self.bake_normals) {
                    let suffix = if retry == 0 { "" } else { "-original" };
                    jobs.push(Args {
                        input: Some(self.input.clone()),
                        name: Some(format!("{prefix}-{budget}-{size}{suffix}")),
                        direct_glb: direct,
                        atlas_size: Some(size),
                        budget: Some(budget),
                        mobile: true,
                        module_only: true,
                        resource_limits: Some(step_limits.clone()),
                        fit_coverage: self.coverage_control,
                        fit_format: format,
                        fit_adaptive: self.adaptive,
                        fit_bake_normals: self.bake_normals && retry == 0,
                        fit_search: true,
                        ..Default::default()
                    });
                }
            }
        }
        let plan = agent::preflight(&jobs, !direct)?;
        let mut report = json!({"fit":true,"limits":limits,"input":self.input,
            "visual":if self.coverage_control {"coverage_control"} else if control {"compiler_control"} else if self.budget_only {"disabled"} else {"provided_reference"},
            "reference":self.reference,"gate_passed":null,"resource_passed":null,
            "thresholds":{"iou":scene::FIT_IOU,"color":scene::FIT_COLOR}});
        if self.preserve_structure {
            report["preserve_structure"] = true.into();
        }
        if format != Format::Module || (self.automatic && self.format.is_some()) {
            report["format"] = json!(format);
        }
        if format == Format::Auto {
            report["requested_format"] = json!("auto");
        }
        if self.multi_angle {
            report["multi_angle"] = scene::angles::policy();
        }
        if self.automatic {
            report["optimization"] = json!({
                "layout": if self.adaptive {"adaptive"} else if direct {"standard"} else {"blender"},
                "normals": if self.bake_normals {"transfer_if_reduced_and_unique"} else {"source"},
                "retry_without_transfer": self.bake_normals,
                "control": report["visual"],
            });
            if self.ascending {
                report["optimization"]["triangle_steps"] = json!(budgets);
            }
            if self.budget_only {
                report["optimization"]["fast"] = true.into();
            }
        }
        if self.adaptive {
            report["adaptive"] = true.into();
        }
        if self.bake_normals {
            report["bake_normals"] = true.into();
        }
        let packet_refit = (self.automatic
            && !self.ascending
            && self.adaptive
            && self.coverage_control
            && self.packet_bytes <= 3_200_000
            && self.triangles >= 64
            && self.texture_bytes >= 65_536)
            .then_some(self.packet_bytes);
        if self.plan {
            report["plan"] = plan;
            if self.probe_recovery {
                report["plan"]["recovery"] = recovery::capabilities();
            }
            if packet_refit.is_some() {
                report["plan"]["packet_refit"] =
                    json!({"max_extra_trials":1,"min_triangle_fraction":0.75,"min_atlas_size":128});
            }
            report["plan"]["source_evaluations"] = json!(1);
            report["plan"]["control"] = json!(control);
            if self.automatic && self.bake_normals {
                for retry in report["plan"]["jobs"]
                    .as_array_mut()
                    .context("missing planned jobs")?
                    .iter_mut()
                    .skip(usize::from(control) + 1)
                    .step_by(2)
                {
                    retry["when"] = json!("previous_transfer_rejected");
                }
            }
            if control {
                report["plan"]["jobs"][0]["role"] = json!("control");
            }
            return Ok(report);
        }
        scene::fit_profiles(
            jobs,
            &self.input,
            &mut report,
            brief,
            blender,
            group,
            packet_refit,
        )?;
        Ok(report)
    }
}

// A top-level array contains the same named arguments as brc_fit.
// Validate every policy first. Per-file failures keep their original index.
pub(super) fn many(line: &str) -> Result<Value> {
    let started = Instant::now();
    let raw: agent::Jobs<&serde_json::value::RawValue> = serde_json::from_str(line)?;
    ensure!(!raw.0.is_empty(), "expected 1..64 fit jobs");
    let jobs = raw.0.iter().enumerate().map(|(i, row)| -> Result<Fit> {
        ensure!(row.get().starts_with('{'), "fit {i} requires an object");
        serde_json::from_str(row.get()).with_context(|| format!("fit {i}"))
    });
    run_batch(jobs, started)
}

pub(super) fn run_batch(
    jobs: impl Iterator<Item = Result<Fit>>,
    started: Instant,
) -> Result<Value> {
    let jobs = jobs
        .enumerate()
        .map(|(i, job)| {
            let fit = job?;
            ensure!(
                fit.validate().with_context(|| format!("fit {i}"))? && !fit.plan,
                "fit {i} requires a GLB build"
            );
            Ok(fit)
        })
        .collect::<Result<Vec<_>>>()?;
    // Keep the scheduling boundaries: regrouping can change which small
    // files use the paired renderer, even for an unrelated later input.
    let same_source = |x: &Fit, y: &Fit| {
        x.input.as_os_str() == y.input.as_os_str()
            && x.adaptive == y.adaptive
            && x.preserve_structure == y.preserve_structure
    };
    let mut groups = jobs.chunk_by(|x, y| same_source(x, y) && x.bake_normals == y.bake_normals);
    let mut rows = Vec::with_capacity(jobs.len());
    let run = |jobs: &[Fit], mut group: scene::FitGroup| {
        jobs.iter()
            .map(|job| {
                let reply = envelope(job.execute(true, None, &mut group));
                if reply["exit"] == 2 {
                    group.reset();
                }
                reply
            })
            .collect::<Vec<_>>()
    };
    while let Some(left) = groups.next() {
        let mut a = scene::FitGroup::default();
        let Some(right) = groups.next() else {
            rows.extend(run(left, a));
            break;
        };
        let mut b = scene::FitGroup::default();
        let pair = &jobs[rows.len()..][..left.len() + right.len()];
        if rayon::current_num_threads() > 1
            && pair
                .iter()
                .all(|job| job.reference.is_none() && !job.budget_only && !job.preserve_structure)
            && a.prepare_small(&left[0].input)
            && b.prepare_small(&right[0].input)
        {
            a.pair(&mut b);
            let (x, y) = rayon::join(|| run(left, a), || run(right, b));
            rows.extend(x);
            rows.extend(y);
        } else if b.prepared() {
            // The second small file expanded into a large model. Release it
            // before starting the first (bounded) fit, preserving reply order.
            let y = run(right, b);
            rows.extend(run(left, a));
            rows.extend(y);
        } else if same_source(&left[0], &right[0]) {
            // Serial fits can share the control and pre-bake geometry.
            // Normal transfer is per candidate and baked atlases aren't retained.
            rows.extend(run(pair, a));
        } else {
            rows.extend(run(left, a));
            rows.extend(run(right, b));
        }
    }
    let mut result = json!({"ms":started.elapsed().as_millis()});
    result["fits"] = Value::Array(rows);
    Ok(result)
}
