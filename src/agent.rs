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
pub(super) struct Jobs(pub Vec<Args>);

impl<'de> Deserialize<'de> for Jobs {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        struct Limit;
        impl<'de> serde::de::Visitor<'de> for Limit {
            type Value = Jobs;
            fn expecting(&self, out: &mut std::fmt::Formatter) -> std::fmt::Result {
                out.write_str("batch job array")
            }
            fn visit_seq<S: serde::de::SeqAccess<'de>>(
                self,
                mut seq: S,
            ) -> std::result::Result<Jobs, S::Error> {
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
        d.deserialize_seq(Limit)
    }
}

pub(super) fn capabilities(worker: bool) -> Value {
    json!({
        "protocol":1, "version":env!("CARGO_PKG_VERSION"),
        "requests":["input","batch","list","capabilities"],
        "batch":["path","array","object"],"batch_inputs":["evaluated_json","direct_glb","blend"],
        "options":["brief","check"],
        "max_jobs":MAX_JOBS,"max_blender_jobs":MAX_BLENDER,
        "inputs":["json","blend","glb","gltf","brcstage"],
        "native_flags":["direct_blend","direct_glb"],
        "benchmark_suites":worker,"scores_only":worker,"keep_blender":worker,
        "focus":worker,
        "exits":{"0":"success","1":"quality","2":"error"}
    })
}

pub(super) fn preflight<'a>(
    jobs: impl IntoIterator<Item = &'a Args>,
    shared: bool,
) -> Result<Value> {
    let mut plans = Vec::new();
    for (i, job) in jobs.into_iter().enumerate() {
        plans.push(
            plan(job)
                .with_context(|| format!("job {i} ({})", job.name.as_deref().unwrap_or("auto")))?,
        );
    }
    Ok(
        json!({"checked":true,"scope":"options_paths_images","shared_evaluation":shared,"jobs":plans}),
    )
}
fn plan(job: &Args) -> Result<Value> {
    let input = job.input.as_deref().context("missing input")?;
    let evaluated = input
        .extension()
        .is_none_or(|e| e.eq_ignore_ascii_case("json"));
    let mut row = if evaluated {
        scene::check_legacy(job)?;
        json!({"route":"evaluated_json","module_only":false})
    } else {
        scene::plan(job, input)?
    };
    let metadata = fs::metadata(input).with_context(|| input.display().to_string())?;
    if job.direct_blend {
        scene::check_blend_size(metadata.len())?;
    }
    ensure!(
        metadata.is_file(),
        "expected source file {}",
        input.display()
    );
    fs::File::open(input).with_context(|| input.display().to_string())?;
    if let Some(texture) = &job.albedo {
        Image::read(texture).context("invalid albedo")?;
    }
    if let Some(reference) = &job.reference {
        let image = Image::read(reference).context("invalid reference")?;
        ensure!(
            (image.w, image.h) == (256, 256),
            "reference resolution mismatch"
        );
        ensure!(
            image.data.iter().any(|p| p.iter().any(|&v| v >= 48)),
            "empty reference"
        );
    }
    if let Some(name) = &job.name {
        ensure!(
            safe(name),
            "use letters, digits, hyphens or underscores for run names"
        );
        let dir = Path::new("runs").join(name);
        ensure!(!dir.try_exists()?, "use a fresh run name");
        row["evidence"] = json!(dir);
    }
    row["input"] = json!(input);
    row["source_bytes"] = json!(metadata.len());
    Ok(row)
}
