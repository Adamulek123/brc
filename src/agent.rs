//! Read-only request planning and host discovery. Conversion never reads
//! a previous plan and still claims each output directory exclusively.
use crate::{Args, pixels::Image, safe, scene};
use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use serde_json::{Value, json, value::RawValue};
use std::{
    ffi::OsString,
    fs,
    path::{Path, PathBuf},
};

mod decision;
pub(super) use decision::summarize;

// Keep inline batches as JSON until the ordinary batch parser runs. This
// preserves duplicate-key rejection and avoids a recursive Args tree or DOM.
#[derive(Clone)]
pub(super) enum Batch {
    File(PathBuf),
    Inline(Box<RawValue>),
}
impl From<OsString> for Batch {
    fn from(path: OsString) -> Self {
        Self::File(path.into())
    }
}
impl<'de> Deserialize<'de> for Batch {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        let raw = Box::<RawValue>::deserialize(d)?;
        match raw.get().as_bytes().first() {
            Some(b'"') => serde_json::from_str(raw.get())
                .map(Self::File)
                .map_err(serde::de::Error::custom),
            Some(b'[' | b'{') => Ok(Self::Inline(raw)),
            _ => Err(serde::de::Error::custom(
                "expected a batch path, array or object",
            )),
        }
    }
}
impl Batch {
    pub fn bytes(self) -> Result<Vec<u8>> {
        match self {
            Self::File(path) => fs::read(&path).with_context(|| path.display().to_string()),
            Self::Inline(raw) => Ok(Box::<str>::from(raw).into_string().into_bytes()),
        }
    }
}

pub(super) const MAX_JOBS: usize = 64;
pub(super) const MAX_BLENDER: usize = 8;

// Bound expansion of short JSON elements into full compiler argument structs.
// The combined limit is checked again after parsing both lists.
#[derive(Default)]
pub(super) struct Jobs<T = Args>(pub Vec<T>);

impl<'de, T: Deserialize<'de>> Deserialize<'de> for Jobs<T> {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        struct Limit<T>(std::marker::PhantomData<T>);
        impl<'de, T: Deserialize<'de>> serde::de::Visitor<'de> for Limit<T> {
            type Value = Jobs<T>;
            fn expecting(&self, out: &mut std::fmt::Formatter) -> std::fmt::Result {
                out.write_str("batch job array")
            }
            fn visit_seq<S: serde::de::SeqAccess<'de>>(
                self,
                mut seq: S,
            ) -> std::result::Result<Jobs<T>, S::Error> {
                let mut jobs = Vec::new();
                while let Some(job) = seq.next_element()? {
                    if jobs.len() == MAX_JOBS {
                        return Err(serde::de::Error::custom("expected 1..64 batch jobs"));
                    }
                    jobs.push(job);
                }
                Ok(Jobs(jobs))
            }
        }
        d.deserialize_seq(Limit(std::marker::PhantomData))
    }
}

/// Expand explicit sample IDs in caller order, without scanning directories.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Sequence {
    directory: PathBuf,
    prefix: String,
    frames: Jobs<u32>,
    albedo: Option<PathBuf>,
    format: Option<String>,
    references: Option<PathBuf>,
}

impl Sequence {
    pub fn expand(self) -> Result<Vec<Args>> {
        ensure!(safe(&self.prefix), "invalid sequence prefix");
        let extension = self.format.as_deref().unwrap_or("json");
        ensure!(
            matches!(extension, "json" | "brcmesh"),
            "expected json or brcmesh sequence format"
        );
        ensure!(
            !self.directory.as_os_str().is_empty(),
            "empty sequence directory"
        );
        ensure!(
            self.references
                .as_ref()
                .is_none_or(|p| !p.as_os_str().is_empty()),
            "empty sequence references directory"
        );
        // Do not multiply a large untrusted request string by MAX_JOBS.
        let width = self.directory.as_os_str().len()
            + self.prefix.len()
            + self.references.as_ref().map_or(0, |p| p.as_os_str().len())
            + self.albedo.as_ref().map_or(0, |p| p.as_os_str().len());
        ensure!(width <= 64 * 1024, "sequence paths too long");
        Ok(self
            .frames
            .0
            .into_iter()
            .map(|frame| Args {
                input: Some(self.directory.join(format!("{frame}.{extension}"))),
                name: Some(format!("{}-{frame}", self.prefix)),
                albedo: self.albedo.clone(),
                reference: self
                    .references
                    .as_ref()
                    .map(|dir| dir.join(format!("{frame}.png"))),
                ..Default::default()
            })
            .collect())
    }
}

/// Attached only on an opted-in batch execution error. The error text
/// remains the same as for an ordinary request.
#[derive(Debug)]
pub(super) struct Interrupted {
    pub index: usize,
    pub input: PathBuf,
    pub name: String,
    pub total: usize,
    pub completed: Vec<Value>,
}

impl std::fmt::Display for Interrupted {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(out, "job {} ({})", self.index, self.input.display())
    }
}

impl Interrupted {
    pub fn progress(&self) -> Value {
        let completed: Vec<_> = self
            .completed
            .iter()
            .map(|row| {
                if row["preview_only"] == true || row["verdict_only"] == true {
                    let mut result = row.clone();
                    crate::brief::project(&mut result);
                    return result;
                }
                json!({
                    "evidence":row["evidence"], "studio_key":row["studio_key"]
                })
            })
            .collect();
        json!({"completed":completed, "total":self.total,
               "failed":{"index":self.index,"input":self.input,"name":self.name},
               "next":(self.index+1 < self.total).then_some(self.index+1)})
    }
}

pub(super) fn capabilities(worker: bool) -> Value {
    let mut caps = json!({
        "protocol":1, "version":env!("CARGO_PKG_VERSION"),
        "requests":["input","batch","fit","list","capabilities","op"],
        "operations":["doctor","inspect","timeline","repair","verify","handoff","compare","explain","pack","init","optimize","estimate"],
        "project":{"file":"brc.json","version":1,"default_profile":"standard"},
        "pack":crate::pack::schema(),
        "fit":{"inputs":["glb","blend"],"schema":crate::fit::schema(false),
            "recovery":crate::fit::recovery::capabilities(),
            "keep_blender_jsonl":worker,
            "array":{"max_jobs":MAX_JOBS,"inputs":["glb"],"brief":true,"plan":false,"share":"adjacent_exact_paths"},
            "visual_default":"first_lit_vs_512px_compiler_preview","min_iou":crate::scene::FIT_IOU,"max_color":crate::scene::FIT_COLOR},
        "cli_json":true,"json_stdin":{"args":["--json","-"],"max_bytes":8388608},
        "mcp":{"transport":"stdio","tool":"brc_fit","inputs":["glb"],"tools":crate::mcp::tool_names().collect::<Vec<_>>()},
        "catalog":{"bundled":true,"fixtures_required_for_execution":true},
        "relative_motion_diagnostic":true,
        "batch":["path","array","object"],"batch_inputs":["evaluated_json","brcmesh","direct_glb","blend"],
        "options":["brief","check"],"snapshot_sequence":true,"snapshot_recovery":true,
        "snapshot_verdict_only":true, "snapshot_fail_fast":true, "sequence_references":true,
        "scene_views":{"inputs":["direct_glb","direct_blend","brcstage"],"max_views":MAX_JOBS,
             "verdict_only":true,"fail_fast":true,"recover":true},
        "snapshot_preview_only":true, "snapshot_reference":true,
        "snapshot_samples":{"default":32,"minimum":4},
        "max_jobs":MAX_JOBS,"max_blender_jobs":MAX_BLENDER,
        "inputs":["json","brcmesh","blend","glb","gltf","brcstage"],
        "brcmesh":{"version":1,"max_bytes":crate::MAX_BINARY},
        "native_flags":["direct_blend","direct_glb"],"resource_limits":true,
        "direct_glb_materials":{"occlusion":true,"emission":true,"blender_atlas":true,
            "texture_transform":true,"textured_alpha":true,"default_variant_only":true,
            "approximations":["emissive_strength","transmission","diffuse_transmission",
                "volume_attenuation","sheen","clearcoat"]},
        "conservative_lods":true, "direct_glb_decode_plan":true,
        "benchmark_suites":worker,"scores_only":worker,"keep_blender":worker,
        "focus":worker,
        "exits":{"0":"success","1":"failed quality, resource or doctor check","2":"error"}
    });
    caps["compare_glb"] = crate::scene::compare::capabilities();
    caps["operations"]
        .as_array_mut()
        .expect("operation list")
        .push(json!("profiles"));
    caps["project"]["list"] = json!({"op":"profiles"});
    caps["project"]["local_cli"] = json!({
        "audit":"brc audit DIR|REPORT.json [--input DIR] [--groups] --json",
        "sync":"brc sync MANIFEST --out DIR [--plan] [--against MANIFEST] --json",
        "watch":"brc watch DIR --out HISTORY [--groups | --combined FILE] [--cache-dir DIR] [--compare] [--audit REPORT.json] [--plan | --once] --json",
        "audit_max_bytes":2 << 20,
        "watch_reconcile_seconds":crate::ops::local::RECONCILE_SECONDS,
        "studio":"manual preview and apply only"
    });
    caps["doctor"] = json!({"probe_cli":crate::automation::doctor::PROBE_CLI,
        "read_only_default":true,"probe_default":false,"probe_cli_only":true,
        "probe_steps":["generate_glb","optimize_roblox_mobile","verify","cleanup"],
        "blender_required":false});
    caps["preview_cli"] =
        json!("brc preview Scene.rbxmx [--output Preview.rbxlx] [--freeze-static] --json");
    caps["blend_timing"] =
        json!({"frames":"START:END[:STEP]","fps":"optional native rate assertion, no retiming"});
    caps["handoff_cli"] = json!(
        "brc handoff MANIFEST [--against PREVIOUS.json] [--glb-bytes LIMIT] [--verdicts-out REPORT.json | --search DIR ... --stage DIR] --json"
    );
    caps["pack_preview_cli"] = json!("brc pack SPEC [--plan] [--against PREVIOUS_SPEC] --json");

    caps["optimize"] = crate::ops::optimize_capabilities();
    caps["start_here"] = json!({
        "operation":"optimize","mcp":"brc_optimize",
        "plan":{"op":"optimize","input":"prop.glb","plan":true},
        "build":{"op":"optimize","input":"prop.glb","out":"Import1"},
        "input":"Trusted static GLB, saved Blender frame or GLB folder. Use a fresh out directory.",
        "budget":"Project standard or built-in mobile. Use fit for explicit caps.",
        "decision":"Read result.decision.next. For fits read each row's result.decision.",
        "scope":"Local files only. No Studio import, device test or release approval."
    });
    if !worker {
        caps["optimize"]["directory"]
            .as_object_mut()
            .expect("directory capabilities")
            .remove("cache_dir");
    }
    caps["variants"] = json!({"cli":"brc variants INPUT --json","experimental":true,"format":"glb","tiers":{"Low":"compact","Medium":"tight","High":"standard"},"profiles":"brc.json","folder":"static GLBs, up to 64 models","plan":true});
    caps["visual_risks"] = json!({
        "operations":["fit","optimize"],"path":"selected.decisions.visual_risks",
        "mcp_summary":"decision.visual_risks","advisory_only":true,"includes_fast":true,
        "codes":["material_transparency","shared_emission_tint","small_components","fine_texture_detail"],
        "fields":["code","evidence","uncertainty","check"]
    });
    caps
}

pub(super) fn preflight<'a>(
    jobs: impl IntoIterator<Item = &'a Args>,
    shared: bool,
) -> Result<Value> {
    let mut plans = Vec::new();
    let mut fit_input = None;
    for (i, job) in jobs.into_iter().enumerate() {
        plans.push(
            plan(job, &mut fit_input)
                .with_context(|| format!("job {i} ({})", job.name.as_deref().unwrap_or("auto")))?,
        );
    }
    Ok(
        json!({"checked":true,"scope":"options_paths_images","shared_evaluation":shared,"jobs":plans}),
    )
}
fn plan<'a>(job: &'a Args, fit_input: &mut Option<(&'a Path, u64)>) -> Result<Value> {
    let input = job.input.as_deref().context("missing input")?;
    let binary = crate::binary_pose(input);
    let mut row = if crate::standalone_pose(input) {
        scene::check_legacy(job)?;
        json!({"route":if binary {"brcmesh"} else {"evaluated_json"},"module_only":false,
            "snapshot_samples":job.snapshot_samples.unwrap_or(32)})
    } else {
        scene::plan(job, input)?
    };
    if let Some(limits) = &job.resource_limits {
        row["resource_limits"] = json!(limits);
    }
    // Generated fit profiles differ in budget and atlas size, never source.
    // Still validate every profile's settings and output path independently.
    let bytes = if job.fit_search
        && let Some((path, bytes)) = *fit_input
        && input.as_os_str() == path.as_os_str()
    {
        bytes
    } else {
        let input_error = || {
            if job.fit_search {
                format!(
                    "Cannot read input {input:?}. Check the path from the project directory and file permissions"
                )
            } else {
                input.display().to_string()
            }
        };
        let metadata = fs::metadata(input).with_context(input_error)?;
        if binary {
            ensure!(
                metadata.len() <= crate::MAX_BINARY,
                "binary snapshot exceeds 64 MiB"
            );
        }
        if job.direct_blend {
            scene::check_blend_size(metadata.len())?;
        }
        ensure!(
            metadata.is_file(),
            "expected source file {}",
            input.display()
        );
        fs::File::open(input).with_context(input_error)?;
        if job.fit_search {
            *fit_input = Some((input, metadata.len()));
        }
        metadata.len()
    };
    if let Some(texture) = &job.albedo {
        Image::read(texture).context("invalid albedo")?;
        row["albedo"] = json!(texture);
    }
    if let Some(reference) = &job.reference {
        self::reference(reference)?;
    }
    if job.preview_only {
        row["preview_only"] = json!(true);
        row["reference"] = json!(job.reference);
    }
    if job.verdict_only {
        row["verdict_only"] = json!(true);
        if job.scene_views.is_none() {
            row["reference"] = json!(job.reference);
        }
        row["name"] = json!(job.name);
    } else if let Some(name) = &job.name {
        let dir = crate::run_path(name)?;
        ensure!(!dir.try_exists()?, "use a fresh run name");
        row["evidence"] = json!(dir);
    }
    row["input"] = json!(input);
    row["source_bytes"] = json!(bytes);
    Ok(row)
}

pub(super) fn reference(path: &Path) -> Result<Image> {
    ensure!(path.to_str().is_some(), "reference path must be UTF-8");
    let image = Image::reference(path).context("invalid reference")?;
    ensure!(
        image.data.iter().any(|p| p.iter().any(|&v| v >= 48)),
        "empty reference"
    );
    Ok(image)
}
