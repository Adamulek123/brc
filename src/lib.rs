//! Scene compiler, command-line frontend and in-process agent API.
mod agent;
mod asset_report;
mod automation;
mod brief;
mod cache;
mod compiler;
mod diagnosis;
mod fit;
mod focus;
mod mcp;
mod ops;
mod pack;
mod pixels;
mod preview;
mod scene;
mod studio;
#[cfg(test)]
mod tests;

use anyhow::{Context, Result, ensure};
use clap::Parser;
use pixels::{Image, Metrics};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    fs,
    io::{self, BufWriter, Write},
    path::{Path, PathBuf},
    process::ExitCode,
    time::{Instant, SystemTime, UNIX_EPOCH},
};

#[derive(clap::Subcommand)]
enum Command {
    #[command(flatten)]
    Tool(ops::Tool),
    /// Fit a GLB or Blender scene to a mobile budget, checking the first lit view.
    #[command(
        after_help = "Use --json for a machine-readable exit and result envelope. Read selected.decisions.visual_risks for advisory evidence and suggested checks, including in budget-only mode."
    )]
    Fit(fit::Fit),
    /// Expose local GLB fitting as an MCP tool on stdin and stdout.
    Mcp {
        /// Trusted directory containing the inputs and the runs directory.
        #[arg(long)]
        root: PathBuf,
    },
}

/// Fit mobile Roblox modules, convert assets and measure visual regressions.
#[derive(Parser, Default, Deserialize)]
#[command(
    version,
    args_conflicts_with_subcommands = true,
    after_help = "Add --json for one compact worker envelope including errors. Use --worker for JSON Lines."
)]
#[serde(default, deny_unknown_fields)]
struct Args {
    #[command(subcommand)]
    #[serde(skip)]
    command: Option<Command>,
    #[arg(skip)]
    #[serde(default, deserialize_with = "fit::present")]
    fit: Option<fit::Fit>,
    #[arg(skip)]
    #[serde(skip)]
    fit_reference: Option<PathBuf>,
    #[arg(skip)]
    #[serde(skip)]
    fit_baseline: bool,
    #[arg(skip)]
    #[serde(skip)]
    fit_coverage: bool,
    #[arg(skip)]
    #[serde(skip)]
    fit_adaptive: bool,
    #[arg(skip)]
    #[serde(skip)]
    fit_bake_normals: bool,
    #[arg(skip)]
    #[serde(skip)]
    fit_search: bool,
    #[arg(skip)]
    #[serde(skip)]
    fit_compact_uv: bool,
    #[arg(skip)]
    #[serde(skip)]
    fit_format: fit::Format,
    #[arg(skip)]
    #[serde(skip)]
    fit_stage: Option<PathBuf>,
    /// Read one JSON request per line on stdin. All requests bypass artifact reuse.
    #[arg(long, exclusive = true)]
    #[serde(skip)]
    worker: bool,
    /// Run independent jobs (JSON array) or Blender profiles ({"profiles":[...]}).
    #[arg(long, conflicts_with = "no_cache")]
    batch: Option<agent::Batch>,
    /// Validate options and paths without writing files.
    #[arg(long)]
    check: bool,
    /// Return a smaller response while keeping on-disk reports complete.
    #[arg(long)]
    brief: bool,
    #[arg(skip)]
    recover: bool,
    /// Describe the agent protocol without loading a project.
    #[arg(long, exclusive = true)]
    capabilities: bool,
    /// JSONL-only option for headless Blender batches and .blend fits.
    #[arg(skip)]
    keep_blender: bool,
    /// List benchmark cases and frames as machine-readable JSON.
    #[arg(long, exclusive = true)]
    list: bool,
    /// Convert Blender, GLB, glTF or evaluated JSON/BRCMESH without a benchmark manifest.
    #[arg(long)]
    input: Option<PathBuf>,
    /// Inclusive Blender frame range START:END[:STEP].
    #[arg(long, requires = "input")]
    frames: Option<String>,
    /// Assert the native .blend frame rate. Omit to inherit it automatically. Never retimes.
    #[arg(long, requires = "input")]
    fps: Option<f32>,
    /// Select an armature action by name.
    #[arg(long, requires = "input")]
    clip: Option<String>,
    /// Soft triangle target for the finest level (default 18000).
    #[arg(long, requires = "input")]
    budget: Option<usize>,
    /// Number of mesh levels, 1..5.
    #[arg(long, requires = "input")]
    lods: Option<usize>,
    /// Keep a finer mesh when a subsequent LOD reduction loses too much detail.
    #[arg(long, requires = "input")]
    conservative_lods: bool,
    /// Texture atlas side, power of two in 32..1024.
    #[arg(long, requires = "input")]
    atlas_size: Option<usize>,
    /// Bake static combined Cycles shading from the source scene into color.
    #[arg(long, requires = "input")]
    bake_lighting: bool,
    /// Fit a static opaque material under the calibrated two-area studio rig.
    #[arg(long, requires="input", conflicts_with_all=["native_materials_only","bake_lighting"])]
    fit_studio_lighting: bool,
    /// Keep native PBR maps and include animated Blender lights.
    #[arg(long, requires="input", conflicts_with_all=["fit_studio_lighting","bake_lighting"])]
    relightable: bool,
    /// Relightable profile with a smaller texture, mesh and LOD budget.
    #[arg(long, requires="input", conflicts_with_all=["fit_studio_lighting","bake_lighting"])]
    mobile: bool,
    /// Import a supported static GLB directly in Rust, without Blender.
    #[arg(long, requires = "input")]
    direct_glb: bool,
    /// Match Blender bridge image sampling (nearest texel, no occlusion tint).
    #[arg(long, requires = "direct_glb")]
    blender_atlas: bool,
    /// Read a supported uncompressed Blender 4.5 source directly in Rust.
    #[arg(long, requires="input", conflicts_with_all=["direct_glb","clip","bake_lighting","fit_studio_lighting"])]
    direct_blend: bool,
    /// Emit only the insertable game module and its manifest.
    #[arg(long, requires = "input", conflicts_with = "reference")]
    module_only: bool,
    /// Reject oversized module builds using caller-defined JSON limits.
    #[arg(long, requires = "module_only")]
    #[serde(default, deserialize_with = "scene::resources::policy")]
    resource_limits: Option<scene::resources::Limits>,
    /// Reject material graphs that would require non-native shading approximations.
    #[arg(long, requires = "input", conflicts_with = "bake_lighting")]
    native_materials_only: bool,
    /// Score first-frame unlit color against a 256px RGB(A) PNG after compilation.
    #[arg(long, requires = "input")]
    reference: Option<PathBuf>,
    /// Render evaluated snapshots without a Studio packet or place. Optional per-job reference.
    #[arg(long)]
    preview_only: bool,
    /// Score evaluated snapshots or selected scene views without writing artifacts.
    #[arg(long, conflicts_with = "preview_only")]
    verdict_only: bool,
    /// Map scene preview stems to reference PNG paths (inline JSON object).
    #[arg(long, requires = "verdict_only")]
    #[serde(default, deserialize_with = "fit::optional")]
    scene_views: Option<scene::Views>,
    /// Match the Blender sample profile of an evaluated snapshot (default 32).
    #[arg(long)]
    snapshot_samples: Option<u32>,
    /// Explicit RGB(A)8 albedo for a standalone conversion.
    #[arg(long, requires = "input")]
    albedo: Option<PathBuf>,
    /// Limit parallel case generation, e.g. 3 for smaller working sets.
    #[arg(long)]
    jobs: Option<usize>,
    /// Include the larger validation set
    #[arg(long)]
    all: bool,
    /// Select a case or family, including validation cases
    #[arg(long)]
    only: Option<String>,
    /// Recheck exact CASE or CASE/FRAME targets. Repeat to combine them.
    #[arg(long, conflicts_with_all = ["all", "only", "input"])]
    // An explicit null must not silently expand a focused request to the smoke suite.
    #[serde(deserialize_with = "fit::optional")]
    focus: Option<Vec<String>>,
    /// Stable 1-based partition of selected cases, e.g. 2/3
    #[arg(long)]
    shard: Option<String>,
    /// Stop after the first failing case or verdict-only snapshot
    #[arg(long)]
    fail_fast: bool,
    /// Write to a new runs/<name> directory (verdict-only uses name as an ID)
    #[arg(long)]
    name: Option<String>,
    /// Use real Studio screenshots at DIR/<case>/<frame>-<packet_sha256>.png
    #[arg(long)]
    captures: Option<PathBuf>,
    /// Compare to a trusted score file, rejecting per-frame regressions
    #[arg(long)]
    against: Option<PathBuf>,
    /// Force a full conversion and rasterization, bypassing preview reuse.
    #[arg(long)]
    no_cache: bool,
    /// Score fresh benchmark frames and write only scores.json and report.json.
    #[arg(long, conflicts_with = "input")]
    scores_only: bool,
}

#[derive(Deserialize, Serialize)]
struct Case {
    id: String,
    group: String,
    frames: Vec<u32>,
    #[serde(default)]
    smoke: bool,
    #[serde(default)]
    samples: Option<u32>,
    // Target -> immediate predecessor when that predecessor was omitted.
    #[serde(skip)]
    context: BTreeMap<u32, u32>,
}
#[derive(Serialize, Deserialize)]
struct Record {
    fixture: String,
    packet: String,
    metrics: Metrics,
}
#[derive(Default, Serialize, Deserialize)]
struct Scores {
    #[serde(skip)]
    pinned_legacy: bool,
    backend: String,
    frames: BTreeMap<String, Record>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    context: BTreeMap<String, focus::Dependency>,
}
#[derive(Serialize)]
struct Outcome {
    case: String,
    status: String,
    worst: Metrics,
    relative_motion: BTreeMap<u32, Option<f64>>,
    first_failure: Option<u32>,
    regressions: Vec<u32>,
    ms: u128,
}
const LIMIT: Metrics = Metrics {
    iou: 0.91,
    color: 0.06,
    motion: 0.08,
};
fn hash(data: &[u8]) -> String {
    hex(&Sha256::digest(data))
}
fn serialize_packet<const RETAIN: bool>(
    path: Option<&Path>,
    packet: &compiler::Packet<'_>,
) -> Result<(String, Option<Vec<u8>>)> {
    struct Sink {
        file: Option<fs::File>,
        digest: Sha256,
        streamed: bool,
    }
    impl Write for Sink {
        fn write(&mut self, data: &[u8]) -> io::Result<usize> {
            // Score checks hash exactly the bytes a full run sends to Studio.
            let n = match self.file.as_mut() {
                Some(file) => file.write(data)?,
                None => data.len(),
            };
            self.digest.update(&data[..n]);
            self.streamed |= n != 0;
            Ok(n)
        }
        fn flush(&mut self) -> io::Result<()> {
            self.file.as_mut().map_or(Ok(()), Write::flush)
        }
    }
    let mut sink = Sink {
        file: path.map(fs::File::create).transpose()?,
        digest: Sha256::new(),
        streamed: false,
    };
    let capacity = if RETAIN { 3 * 1024 * 1024 } else { 128 * 1024 };
    let mut writer = BufWriter::with_capacity(capacity, &mut sink);
    if RETAIN {
        compiler::write_packet_json(&mut writer, packet)?;
    } else {
        serde_json::to_writer(&mut writer, packet)?;
    }
    // Only the standalone place can reuse the buffer. Any earlier write
    // means it holds just a suffix, so package that packet from disk.
    if RETAIN && !writer.get_ref().streamed {
        let (_, bytes) = writer.into_parts();
        let bytes = bytes.expect("serialization completed without panicking");
        let mut file = sink.file.context("retained packet needs an output file")?;
        let (write, digest) = rayon::join(
            || file.write_all(&bytes).and_then(|_| file.flush()),
            || hash(&bytes),
        );
        write?;
        return Ok((digest, Some(bytes)));
    }
    writer.flush()?;
    drop(writer);
    Ok((hex(&sink.digest.finalize()), None))
}
fn hex(data: &[u8]) -> String {
    use std::fmt::Write;
    let mut s = String::with_capacity(64);
    for byte in data {
        write!(s, "{byte:02x}").unwrap();
    }
    s
}
fn srgb(x: f32) -> f32 {
    if x <= 0.0031308 {
        12.92 * x
    } else {
        1.055 * x.powf(1. / 2.4) - 0.055
    }
}

fn safe(s: &str) -> bool {
    !s.is_empty()
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_')
}
fn select(args: &Args, cases: Vec<Case>) -> Result<Vec<Case>> {
    let (n, d) = if let Some(s) = &args.shard {
        let (n, d) = s.split_once('/').context("use --shard N/D")?;
        (n.parse::<usize>()?, d.parse::<usize>()?)
    } else {
        (1, 1)
    };
    ensure!(n > 0 && n <= d, "invalid shard");
    let cases = match &args.focus {
        Some(targets) => focus::select(cases, targets)?,
        None => cases,
    };
    let result: Vec<_> = cases
        .into_iter()
        .filter(|c| match &args.only {
            Some(id) => id == &c.id || id == &c.group,
            None => args.focus.is_some() || args.all || c.smoke,
        })
        .enumerate()
        .filter(|(i, _)| i % d == n - 1)
        .map(|(_, c)| c)
        .collect();
    ensure!(!result.is_empty(), "no cases matched");
    Ok(result)
}
fn regressed(new: Metrics, old: Metrics) -> bool {
    const EPS: f64 = 0.00001;
    new.iou + EPS < old.iou || new.color > old.color + EPS || new.motion > old.motion + EPS
}
struct Evaluation<'a> {
    dir: &'a Path,
    captures: Option<&'a Path>,
    base: Option<&'a Scores>,
    ready: Option<&'a std::sync::mpsc::Sender<(String, String)>>,
    parallel: bool,
    scores_only: bool,
}

fn fixture_id(content: &str, samples: u32, texture: Option<&Image>) -> String {
    let (w, h) = texture.map_or((0, 0), |image| (image.w, image.h));
    hash(format!("{content}:{samples}:{w}:{h}").as_bytes())
}

// The original pinned scores predate sample and shape metadata. All their
// textures were square. Use the shipped profile only for reading those scores.
fn legacy_profile(case: &Case, texture: Option<&Image>) -> bool {
    static CATALOG: std::sync::LazyLock<Vec<Case>> = std::sync::LazyLock::new(|| {
        serde_json::from_str(include_str!("../cases.json")).expect("shipped benchmark catalog")
    });
    texture.is_none_or(|image| image.w == image.h)
        && CATALOG
            .iter()
            .any(|c| c.id == case.id && c.samples.unwrap_or(4) == case.samples.unwrap_or(4))
}

fn evaluate(
    case: &Case,
    scores: &mut Scores,
    mut cache: Option<&mut cache::Cache>,
    evaluation: &Evaluation<'_>,
) -> Result<Outcome> {
    let Evaluation {
        dir,
        captures,
        base,
        ready,
        parallel,
        scores_only,
    } = *evaluation;
    let start = Instant::now();
    let src = Path::new("fixtures").join(&case.id);
    let dst = dir.join(&case.id);
    if !scores_only {
        fs::create_dir(&dst)?;
    }
    let tex = src.join("albedo.png");
    let texture = if tex.try_exists()? {
        Some(Image::read(&tex)?)
    } else {
        None
    };
    let texture_hash = texture
        .as_ref()
        .map(|x| hash(x.data.as_flattened()))
        .unwrap_or_default();
    let samples = case.samples.unwrap_or(4);
    // Four-sample previews are cheap enough that extra raster scratch
    // outweighs the time saved. Keep their original single-lane path.
    let parallel = parallel && samples > 4;
    let mut previous = None;
    let mut worst = Metrics {
        iou: 1.,
        ..Default::default()
    };
    let mut first_failure = None;
    let mut relative_motion = BTreeMap::new();
    let mut regressions = vec![];
    for (frame, context) in focus::steps(case) {
        // A gap starts a new pair. Release the previous pair before decoding.
        if context {
            previous = None;
        }
        let emit = !scores_only && !context;
        let key = format!("{}/{frame}", case.id);
        let source = fs::read(src.join(format!("{frame}.json")))?;
        let expected = Image::reference(&src.join(format!("{frame}.png")))?;
        let content = hash(
            format!(
                "{}:{}:{}",
                hash(&source),
                hash(expected.data.as_flattened()),
                texture_hash
            )
            .as_bytes(),
        );
        let fixture = fixture_id(&content, samples, texture.as_ref());
        let prior = base.and_then(|b| b.frames.get(&key));
        if let Some(b) = base {
            let old = prior
                .map(|r| &r.fixture)
                .or_else(|| b.context.get(&key).map(|r| &r.fixture))
                .with_context(|| format!("baseline missing {key}"))?;
            ensure!(
                *old == fixture
                    || (b.pinned_legacy
                        && *old == content
                        && legacy_profile(case, texture.as_ref())),
                "fixture changed for {key}"
            );
        }
        let stem = dst.join(frame.to_string());
        let slot = cache
            .as_ref()
            .filter(|_| emit)
            .map(|c| c.slot(&key, &fixture, samples, texture.as_ref()));
        let hit = slot.as_ref().and_then(|s| s.load(&stem));
        let notify = |digest: &str| {
            if !context && let Some(tx) = ready {
                // Only announce a packet once the file has been flushed and
                // closed. Writer failures are reported at the thread join.
                let _ = tx.send((key.clone(), digest.to_owned()));
            }
        };
        let (actual, digest, pending) = if let Some(hit) = hit {
            drop(source);
            let (actual, digest) = hit.render(&stem)?;
            cache.as_mut().unwrap().hits += 1;
            (actual, digest, false)
        } else {
            let mesh = serde_json::from_slice(&source)?;
            drop(source);
            let packet = compiler::compile(mesh, texture.as_ref())?;
            let write = || {
                let path = emit.then(|| stem.with_extension("json"));
                serialize_packet::<false>(path.as_deref(), &packet).map(|p| p.0)
            };
            let (digest, preview) = if parallel {
                let (digest, image) = rayon::join(write, || preview::snapshot(&packet, samples));
                (digest?, Some(image?))
            } else {
                let digest = write()?;
                notify(&digest);
                let image = captures
                    .is_none()
                    .then(|| preview::render(&packet, expected.w, samples))
                    .transpose()?;
                (digest, image)
            };
            drop(packet);
            let actual = if let Some(folder) = captures {
                let path = folder.join(format!("{key}-{digest}.png"));
                let img = Image::capture(&path)?;
                if emit {
                    fs::copy(path, dst.join(format!("{frame}-raw.png")))?;
                }
                let resolved = img.resolve(expected.w, samples)?;
                ensure!(
                    resolved.data.iter().any(|p| p.iter().any(|&v| v >= 48)),
                    "empty Studio viewport for {key}"
                );
                resolved
            } else {
                preview.unwrap()
            };
            (actual, digest, emit)
        };
        if context {
            ensure!(
                expected.data.iter().any(|p| p.iter().any(|&v| v >= 48)),
                "empty reference for {key}"
            );
            scores.context.insert(
                key,
                focus::Dependency {
                    fixture,
                    packet: digest,
                },
            );
            previous = Some((expected, actual));
            continue;
        }
        let (m, panel, relative) = if pending {
            pixels::compare_motion::<true>(&expected, &actual, previous.as_ref())?
        } else {
            pixels::compare_motion::<false>(&expected, &actual, previous.as_ref())?
        };
        relative_motion.insert(frame, relative);
        drop(previous);
        if pending {
            let (comparison, image) = if parallel {
                let (comparison, image) = rayon::join(move || panel.encode(), || actual.encode());
                (comparison?, image?)
            } else {
                let comparison = panel.encode()?;
                drop(panel);
                (comparison, actual.encode()?)
            };
            fs::write(dst.join(format!("{frame}-compare.png")), &comparison)?;
            fs::write(stem.with_extension("png"), &image)?;
            if let Some(entry) = slot
                && let Err(error) =
                    entry.store(&stem.with_extension("json"), &digest, &image, &comparison)
            {
                eprintln!("Skipping cache write for {key}: {error}");
            }
        }
        worst.worst(m);
        if !m.passes(LIMIT) {
            first_failure.get_or_insert(frame);
        }
        if prior.is_some_and(|old| regressed(m, old.metrics)) {
            regressions.push(frame);
        }
        scores.frames.insert(
            key,
            Record {
                fixture,
                packet: digest,
                metrics: m,
            },
        );
        previous = Some((expected, actual));
    }
    let status = if !regressions.is_empty() {
        "REGRESSION"
    } else if first_failure.is_some() {
        "FAIL"
    } else {
        "PASS"
    };
    Ok(Outcome {
        case: case.id.clone(),
        status: status.into(),
        worst,
        relative_motion,
        first_failure,
        regressions,
        ms: start.elapsed().as_millis(),
    })
}
fn run_path(name: &str) -> Result<PathBuf> {
    ensure!(
        safe(name),
        "use letters, digits, hyphens or underscores for run names"
    );
    Ok(Path::new("runs").join(name))
}

fn output_dir(name: Option<String>) -> Result<PathBuf> {
    let named = name.as_deref().map(run_path).transpose()?;
    fs::create_dir_all("runs")?;
    if let Some(dir) = named {
        fs::create_dir(&dir).context("use a fresh run name")?;
        return Ok(dir);
    }
    let now = SystemTime::now().duration_since(UNIX_EPOCH)?.as_nanos();
    reserve_run(Path::new("runs"), now)
}

fn reserve_run(root: &Path, mut stamp: u128) -> Result<PathBuf> {
    loop {
        let dir = root.join(format!("{stamp}-{}", std::process::id()));
        match fs::create_dir(&dir) {
            Ok(()) => return Ok(dir),
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => stamp += 1,
            Err(error) => return Err(error.into()),
        }
    }
}

fn standalone(args: &Args) -> Result<()> {
    ensure!(
        !args.all
            && !args.list
            && args.only.is_none()
            && args.focus.is_none()
            && args.shard.is_none()
            && !args.fail_fast
            && !args.scores_only
            && args.against.is_none()
            && args.captures.is_none()
            && args.jobs.is_none(),
        "standalone input cannot use benchmark options"
    );
    Ok(())
}

const MAX_BINARY: u64 = 64 * 1024 * 1024;

fn binary_pose(input: &Path) -> bool {
    input
        .extension()
        .is_some_and(|s| s.eq_ignore_ascii_case("brcmesh"))
}

fn evaluated_pose(input: &Path) -> bool {
    binary_pose(input)
        || input
            .extension()
            .is_some_and(|s| s.eq_ignore_ascii_case("json"))
}

fn standalone_pose(input: &Path) -> bool {
    input.extension().is_none() || evaluated_pose(input)
}

fn convert(args: Args, input: &Path) -> Result<serde_json::Value> {
    standalone(&args)?;
    if !standalone_pose(input) {
        return scene::convert(args, input);
    }
    scene::check_legacy(&args)?;
    Ok(deliver(&args, read_pose(input, args.albedo.as_deref())?, None)?.0)
}

struct Pose {
    mesh: compiler::Source,
    texture: Option<Image>,
    source_sha256: String,
}

fn read_pose(input: &Path, albedo: Option<&Path>) -> Result<Pose> {
    let binary = binary_pose(input);
    let source = if binary {
        use std::io::Read;
        let file = fs::File::open(input).with_context(|| input.display().to_string())?;
        let size = file.metadata()?.len();
        ensure!(size <= MAX_BINARY, "binary snapshot exceeds 64 MiB");
        let mut bytes = Vec::with_capacity(size as usize + 1);
        file.take(MAX_BINARY + 1).read_to_end(&mut bytes)?;
        bytes
    } else {
        fs::read(input).with_context(|| input.display().to_string())?
    };
    decode_pose(source, binary, || albedo.map(Image::read).transpose())
}

fn decode_pose(
    source: Vec<u8>,
    binary: bool,
    read_texture: impl FnOnce() -> Result<Option<Image>> + Send,
) -> Result<Pose> {
    let (mesh, (texture, source_sha256)) = rayon::join(
        || {
            if binary {
                compiler::binary::decode(&source).context("invalid BRCMESH snapshot")
            } else {
                serde_json::from_slice(&source).context("expected evaluated scene JSON")
            }
        },
        || rayon::join(read_texture, || hash(&source)),
    );
    drop(source);
    let texture = texture?;
    let mesh = mesh?;
    Ok(Pose {
        mesh,
        texture,
        source_sha256,
    })
}

fn deliver(
    job: &Args,
    pose: Pose,
    next: Option<&Args>,
) -> Result<(serde_json::Value, Option<Pose>)> {
    let Pose {
        mesh,
        texture,
        source_sha256,
    } = pose;
    let packet = compiler::compile(mesh, texture.as_ref())?;
    let samples = job.snapshot_samples.unwrap_or(32);
    let reserve = || -> Result<_> {
        let dir = output_dir(job.name.clone())?;
        fs::create_dir(dir.join("model"))?;
        Ok(dir)
    };
    if job.preview_only || job.verdict_only {
        // Hide filesystem latency behind the render. Scored jobs still
        // validate their reference before consuming the run name.
        let (image, reserved) = rayon::join(
            || preview::snapshot(&packet, samples),
            || (!job.verdict_only && job.reference.is_none()).then(reserve),
        );
        let image = image?;
        let vertices = packet.vertices.len();
        let triangles = packet.faces.len();
        let texture_size = texture.as_ref().map(|t| [t.w, t.h]);
        drop(packet);
        drop(texture);
        let finish = || -> Result<_> {
            // Reference bytes are available only after compilation and rendering.
            let (encoded, expected) = rayon::join(
                || (!job.verdict_only).then(|| image.encode()).transpose(),
                || job.reference.as_deref().map(agent::reference).transpose(),
            );
            let expected = expected?;
            let encoded = encoded?;
            let mut manifest = serde_json::json!({
                "snapshot_samples":samples,"source_sha256":source_sha256, "vertices":vertices,
                "triangles":triangles, "texture_size":texture_size, "scored":expected.is_some()
            });
            if let Some(expected) = expected {
                let (metrics, _, _) = pixels::compare_motion::<false>(&expected, &image, None)?;
                let passed = metrics.passes(LIMIT);
                manifest["gate_passed"] = passed.into();
                manifest["comparison"] = serde_json::json!({
                    "reference":job.reference,"passed":passed, "metrics":{"iou":metrics.iou,"color":metrics.color},
                    "limits":{"iou":LIMIT.iou,"color":LIMIT.color}
                });
            }
            let Some(png) = encoded else {
                manifest["verdict_only"] = true.into();
                manifest["name"] = serde_json::json!(job.name);
                manifest["rgb_sha256"] = hash(image.data.as_flattened()).into();
                return Ok(manifest);
            };
            let dir = reserved.unwrap_or_else(reserve)?;
            let path = dir.join("model/1.png");
            manifest["preview_only"] = true.into();
            manifest["preview"] = serde_json::json!(path);
            manifest["preview_sha256"] = hash(&png).into();
            manifest["evidence"] = serde_json::json!(dir);
            fs::write(path, png)?;
            fs::write(
                dir.join("manifest.json"),
                serde_json::to_vec_pretty(&manifest)?,
            )?;
            Ok(manifest)
        };
        return finish_pose(finish, next);
    }
    let (png, packaged) = rayon::join(
        || preview::snapshot(&packet, samples)?.encode(),
        || -> Result<_> {
            let dir = reserve()?;
            let (digest, bytes) =
                serialize_packet::<true>(Some(&dir.join("model/1.json")), &packet)?;
            if let Some(data) = bytes {
                studio::scene_preview(
                    &dir,
                    include_str!("../studio/Benchmark.luau"),
                    &digest,
                    &data,
                )?;
            } else {
                studio::write(&dir, [("model/1", digest.as_str())])?;
            }
            Ok((dir, digest))
        },
    );
    let (dir, digest) = packaged?;
    let png = png?;
    let mut manifest = serde_json::json!({
        "evidence":dir, "source_sha256":source_sha256, "packet_sha256":digest,
        "vertices":packet.vertices.len(),"triangles":packet.faces.len(),
        "texture_size":texture.as_ref().map(|t|[t.w,t.h]),
        "studio_key":format!("model/1-{digest}"), "scored":false
    });
    if job.snapshot_samples.is_some() {
        manifest["snapshot_samples"] = samples.into();
    }
    drop(packet);
    drop(texture);
    let finish = || -> Result<serde_json::Value> {
        fs::write(dir.join("model/1.png"), png)?;
        fs::write(
            dir.join("manifest.json"),
            serde_json::to_vec_pretty(&manifest)?,
        )?;
        Ok(manifest)
    };
    finish_pose(finish, next)
}

fn finish_pose(
    finish: impl FnOnce() -> Result<serde_json::Value> + Send,
    next: Option<&Args>,
) -> Result<(serde_json::Value, Option<Pose>)> {
    Ok(match next {
        Some(job) => {
            let (result, prepared) = rayon::join(finish, || ahead(job));
            (result?, prepared)
        }
        None => (finish()?, None),
    })
}

// Speculatively prepare one small local input. No output reservation,
// validation result or I/O error from a later job can pass an earlier job.
fn ahead(job: &Args) -> Option<Pose> {
    use std::io::Read;
    fn small(path: &Path, max: usize) -> Option<Vec<u8>> {
        let metadata = path.metadata().ok()?;
        if !metadata.is_file() || metadata.len() > max as u64 {
            return None;
        }
        let mut bytes = Vec::with_capacity(metadata.len() as usize + 1);
        fs::File::open(path)
            .ok()?
            .take((max + 1) as u64)
            .read_to_end(&mut bytes)
            .ok()?;
        (bytes.len() <= max).then_some(bytes)
    }
    let albedo = if let Some(path) = &job.albedo {
        let bytes = small(path, 512 * 1024)?;
        let mut reader = png::Decoder::new(std::io::Cursor::new(&bytes));
        let info = reader.read_header_info().ok()?;
        if info.width > 512 || info.height > 512 {
            return None;
        }
        Some(bytes)
    } else {
        None
    };
    let path = job.input.as_deref()?;
    let binary = binary_pose(path);
    let bytes = small(path, if binary { 512 * 1024 } else { 2 * 1024 * 1024 })?;
    decode_pose(bytes, binary, || {
        albedo
            .map(|png| Image::decode(std::io::Cursor::new(png)))
            .transpose()
    })
    .ok()
}

fn snapshots(jobs: Vec<Args>, recover: bool, fail_fast: bool) -> Result<Vec<serde_json::Value>> {
    let total = jobs.len();
    let mut results = Vec::with_capacity(total);
    let mut jobs = jobs.into_iter().enumerate().peekable();
    let mut prepared = None;
    while let Some((index, job)) = jobs.next() {
        let input = job.input.clone().context("missing evaluated JSON")?;
        let name = job.name.clone().context("missing evaluated run name")?;
        let pose = match prepared.take() {
            Some(data) => Ok(data),
            None => read_pose(&input, job.albedo.as_deref()),
        };
        // A skipped job must not even open its source or texture.
        let next = if fail_fast {
            None
        } else {
            jobs.peek().map(|(_, j)| j)
        };
        let result = pose.and_then(|pose| {
            // A textured packet can fill most of the retained buffer.
            // Release its mesh and RGB data before decoding another pose.
            if pose.texture.is_some() || next.is_none() {
                return deliver(&job, pose, next);
            }
            let (current, future) =
                rayon::join(|| deliver(&job, pose, None), || next.and_then(ahead));
            Ok((current?.0, future))
        });
        match result {
            Ok((row, future)) => {
                prepared = future;
                let stop = fail_fast && row["gate_passed"] == false;
                results.push(row);
                if stop {
                    break;
                }
            }
            Err(error) if recover => {
                return Err(error.context(agent::Interrupted {
                    index,
                    input,
                    name,
                    total,
                    completed: results,
                }));
            }
            Err(error) => return Err(error.context(format!("job {index} ({})", input.display()))),
        }
    }
    Ok(results)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Profiles {
    sequence: Option<agent::Sequence>,
    #[serde(default)]
    profiles: agent::Jobs,
    #[serde(default)]
    direct_glbs: agent::Jobs,
}

fn direct_batch(mut jobs: Vec<Args>, share: bool) -> Result<Vec<serde_json::Value>> {
    use rayon::prelude::*;
    // Two jobs can rasterize four bands each. Embedded calls already
    // have a dedicated batch pool. Keep CLI previews on the smaller pool.
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get().min(8));
    let paired = jobs.len() > 1;
    let mut convert = move || -> Result<Vec<_>> {
        let mut results = Vec::with_capacity(jobs.len());
        let sources = if share {
            scene::decode_sources(&jobs)
        } else {
            (0..jobs.len()).collect()
        };
        let mut groups = jobs.chunks_mut(2).enumerate().peekable();
        let mut decoded = None;
        while let Some((index, group)) = groups.next() {
            let i = index * 2;
            if group.len() == 1
                && let Some(source) = decoded.take()
            {
                results.push(scene::direct_last(std::mem::take(&mut group[0]), source)?);
                continue;
            }
            if sources.get(i + 1) == Some(&sources[i]) {
                let reuse = sources.get(i + 2) == Some(&sources[i]);
                let next = groups
                    .peek()
                    .filter(|(_, p)| p.len() == 2 && sources[i + 2] == sources[i + 3])
                    .map(|(_, p)| &p[..]);
                let (rows, ready) = scene::direct_pair(group, decoded.take(), next, reuse)?;
                results.extend(rows);
                decoded = ready;
                continue;
            }
            let rows = group
                .par_iter_mut()
                .map(|j| run(std::mem::take(j), None))
                .collect::<Result<Vec<_>>>()?;
            results.extend(rows);
        }
        Ok(results)
    };
    if paired && threads > rayon::current_num_threads() {
        rayon::ThreadPoolBuilder::new()
            .num_threads(threads)
            .build()?
            .install(convert)
    } else {
        convert()
    }
}

// A worker can mix persistent fits and ordinary exports. Release its retained
// scene before a one-shot launch so two Blender processes never overlap.
fn blender_session(
    session: Option<&mut scene::Blender>,
    keep: bool,
) -> Option<&mut scene::Blender> {
    if keep {
        return session;
    }
    if let Some(slot) = session {
        *slot = scene::Blender::default();
    }
    None
}

fn run(mut args: Args, blender: Option<&mut scene::Blender>) -> Result<serde_json::Value> {
    let started = Instant::now();
    if let Some(mut fit) = args.fit.take() {
        standalone(&args)?;
        scene::check_legacy(&args)?;
        ensure!(
            args.batch.is_none()
                && args.input.is_none()
                && args.albedo.is_none()
                && args.name.is_none()
                && !args.recover
                && !args.capabilities
                && !args.preview_only
                && !args.verdict_only
                && args.snapshot_samples.is_none(),
            "fit is exclusive"
        );
        fit.plan |= args.check;
        let blend = fit
            .input
            .extension()
            .is_some_and(|s| s.eq_ignore_ascii_case("blend"));
        ensure!(
            !args.keep_blender || (blender.is_some() && blend),
            "fit keep_blender requires a .blend input on the JSON Lines worker"
        );
        if !blend || fit.plan {
            return fit.run(args.brief);
        }
        return fit.execute(
            args.brief,
            blender_session(blender, args.keep_blender),
            &mut scene::FitGroup::default(),
        );
    }
    ensure!(
        !args.recover || (args.batch.is_some() && !args.check),
        "recover requires a snapshot or scene verdict batch build"
    );
    if args.verdict_only {
        ensure!(
            !args.preview_only
                && match args.batch {
                    Some(_) => args.reference.is_none() && !(args.check && args.fail_fast),
                    None => args
                        .input
                        .as_deref()
                        .is_some_and(|p| if standalone_pose(p) {
                            args.reference.is_some()
                        } else {
                            args.scene_views.is_some()
                        }),
                },
            "verdict_only requires snapshot references or scene_views, without preview_only or fail_fast preflight"
        );
        ensure!(
            args.name.as_deref().is_none_or(safe),
            "invalid verdict name"
        );
    }
    ensure!(
        !args.preview_only
            || (args.batch.is_some() && args.reference.is_none())
            || args.input.as_deref().is_some_and(standalone_pose),
        "preview_only requires evaluated snapshots and per-input references"
    );
    if let Some(samples) = args.snapshot_samples {
        ensure!(
            samples >= 4
                && (args.batch.is_some() || args.input.as_deref().is_some_and(standalone_pose)),
            "snapshot_samples requires evaluated snapshots and at least 4 samples"
        );
    }
    if args.focus.is_some() {
        ensure!(
            !args.list
                && !args.capabilities
                && !args.all
                && args.only.is_none()
                && args.input.is_none()
                && args.batch.is_none(),
            "focus requires an exclusive benchmark selection"
        );
        args.no_cache = true;
    }
    if args.scores_only {
        ensure!(
            !args.list && !args.capabilities && args.batch.is_none() && args.input.is_none(),
            "scores_only requires a benchmark"
        );
        args.no_cache = true;
    }
    ensure!(
        !args.keep_blender || (blender.is_some() && args.batch.is_some()),
        "keep_blender requires a worker batch"
    );
    if args.capabilities {
        standalone(&args)?;
        scene::check_legacy(&args)?;
        ensure!(
            args.batch.is_none()
                && args.input.is_none()
                && args.albedo.is_none()
                && args.name.is_none()
                && !args.brief
                && !args.check,
            "capabilities is exclusive"
        );
        return Ok(agent::capabilities(blender.is_some()));
    }
    ensure!(
        !args.check || ((args.input.is_some() || args.batch.is_some()) && !args.brief),
        "check requires input or batch without brief"
    );
    ensure!(!args.list || !args.brief, "list cannot use brief");
    if let Some(batch) = args.batch.take() {
        scene::check_legacy(&args)?;
        ensure!(
            args.input.is_none()
                && !args.all
                && !args.list
                && args.name.is_none()
                && args.albedo.is_none()
                && args.against.is_none()
                && args.only.is_none()
                && args.shard.is_none()
                && args.captures.is_none()
                && args.jobs.is_none()
                && (!args.fail_fast || args.verdict_only),
            "batch is exclusive"
        );
        let data = batch.bytes()?;
        // Deserialize arrays directly so an invalid job still reports
        // the failing field and position to the worker client.
        let mut object = data.trim_ascii_start().starts_with(b"{");
        let (mut jobs, native): (Vec<Args>, Vec<Args>) = if object {
            let batch = serde_json::from_slice::<Profiles>(&data)?;
            if let Some(sequence) = batch.sequence {
                ensure!(
                    batch.profiles.0.is_empty() && batch.direct_glbs.0.is_empty(),
                    "sequence requires a separate batch"
                );
                object = false;
                (sequence.expand()?, vec![])
            } else {
                (batch.profiles.0, batch.direct_glbs.0)
            }
        } else {
            (serde_json::from_slice::<agent::Jobs>(&data)?.0, vec![])
        };
        drop(data);
        ensure!(
            (1..=agent::MAX_JOBS).contains(&(jobs.len() + native.len())),
            "expected 1..64 batch jobs"
        );
        let evaluated = !object && jobs[0].input.as_deref().is_some_and(evaluated_pose);
        let scenes = !object && !evaluated && args.verdict_only;
        ensure!(
            !args.recover || evaluated || scenes,
            "recover requires a snapshot or scene verdict batch"
        );
        ensure!(
            (!args.verdict_only && !args.preview_only && args.snapshot_samples.is_none())
                || evaluated
                || (scenes && args.snapshot_samples.is_none()),
            "expected evaluated snapshots or a verdict_only array of scene jobs without snapshot_samples"
        );
        let mut names = std::collections::HashSet::new();
        let direct = jobs.first().is_some_and(|job| job.direct_glb);
        let shared = object && !jobs.is_empty();
        for (index, (job, direct)) in jobs
            .iter()
            .map(|j| (j, direct))
            .chain(native.iter().map(|j| (j, true)))
            .enumerate()
        {
            standalone(job).with_context(|| format!("job {index}"))?;
            ensure!(
                (scenes || job.direct_glb == direct)
                    && !job.keep_blender
                    && job.batch.is_none()
                    && !job.check
                    && !job.brief
                    && !job.preview_only
                    && !job.verdict_only
                    && job.snapshot_samples.is_none_or(|n| evaluated && n >= 4)
                    && !job.recover
                    && !job.capabilities
                    && job.fit.is_none()
                    && job.input.as_deref().is_some_and(|path| if scenes {
                        job.scene_views.is_some() && !standalone_pose(path)
                    } else if evaluated {
                        evaluated_pose(path)
                    } else {
                        path.extension().is_some_and(|ext| {
                            ext.eq_ignore_ascii_case(if direct { "glb" } else { "blend" })
                        })
                    })
                    && job
                        .name
                        .as_ref()
                        .is_some_and(|id| safe(id) && names.insert(id.to_ascii_lowercase())),
                "job {index}: expected uniquely named evaluated snapshots, direct GLBs or a Blender scene batch"
            );
        }
        if evaluated || scenes {
            for (index, job) in jobs.iter_mut().enumerate() {
                ensure!(
                    !args.verdict_only || scenes || job.reference.is_some(),
                    "job {index}: verdict_only requires a reference"
                );
                job.verdict_only = args.verdict_only;
                job.preview_only = args.preview_only;
                job.snapshot_samples = job.snapshot_samples.or(args.snapshot_samples);
            }
        }
        if shared {
            let first = &jobs[0];
            ensure!(
                !direct
                    && (2..=agent::MAX_BLENDER).contains(&jobs.len())
                    && jobs
                        .iter()
                        .all(|job| job.input.as_deref().map(Path::as_os_str)
                            == first.input.as_deref().map(Path::as_os_str)
                            && job.frames == first.frames
                            && job.clip == first.clip),
                "profiles require 2..8 Blender jobs with identical input, frames and clip"
            );
        }
        let direct_blend = jobs.first().is_some_and(|job| job.direct_blend);
        ensure!(
            scenes || jobs.iter().all(|job| job.direct_blend == direct_blend),
            "use the same .blend importer throughout a batch"
        );
        ensure!(
            !direct_blend || !args.keep_blender,
            "direct Blender import does not launch a worker"
        );
        ensure!(
            !args.keep_blender || (!scenes && !evaluated && !direct && !jobs.is_empty()),
            "keep_blender requires Blender inputs"
        );
        ensure!(
            scenes || evaluated || direct || jobs.len() <= agent::MAX_BLENDER,
            "at most eight Blender jobs"
        );
        for (index, job) in jobs.iter().chain(&native).enumerate() {
            let valid = if evaluated {
                scene::check_legacy(job)
            } else {
                scene::check_batch_job(job)
            };
            valid.with_context(|| {
                format!("job {index} ({})", job.name.as_deref().unwrap_or_default())
            })?;
        }
        if args.check {
            let mut plan = agent::preflight(jobs.iter().chain(&native), shared)?;
            for (i, source) in scene::decode_sources(&native).into_iter().enumerate() {
                plan["jobs"][jobs.len() + i]["decode_job"] = (jobs.len() + source).into();
            }
            return Ok(plan);
        }
        let selected = jobs.len();
        let results = if scenes {
            scene::verdicts(jobs, args.recover, args.fail_fast)?
        } else if evaluated {
            snapshots(jobs, args.recover, args.fail_fast)?
        } else if jobs.is_empty() {
            direct_batch(native, true)?
        } else if direct {
            direct_batch(jobs, false)?
        } else {
            let session = if direct_blend {
                None
            } else {
                blender_session(blender, args.keep_blender)
            };
            let extract = || scene::extract_batch(jobs, started, session, shared);
            if native.is_empty() {
                scene::compile_batch(extract()?)?
            } else {
                // Block on Blender outside Rayon. Join both sides before
                // compiling the extracted stages or accepting another request.
                let (prepared, extra) = std::thread::scope(|scope| -> Result<_> {
                    let child = std::thread::Builder::new().spawn_scoped(scope, extract)?;
                    let extra = direct_batch(native, true);
                    let prepared = child
                        .join()
                        .map_err(|_| anyhow::anyhow!("Blender extraction panicked"))??;
                    Ok((prepared, extra?))
                })?;
                let mut results = scene::compile_batch(prepared)?;
                results.extend(extra);
                results
            }
        };
        let failure = results.iter().position(|r| r["gate_passed"] == false);
        let passed = (args.preview_only || args.verdict_only)
            && results.iter().all(|r| r["gate_passed"] == true);
        // Move the per-job reports into the reply without walking every
        // diagnostic and animation frame through the serializer again.
        let mut batch = serde_json::json!({"shared_evaluation":shared,"ms":started.elapsed().as_millis(),"gate_passed":if failure.is_some(){Some(false)}else{passed.then_some(true)}});
        if args.verdict_only {
            batch["verdict_only"] = true.into();
            batch["selected"] = selected.into();
            batch["completed"] = results.len().into();
            batch["first_failure"] = failure.into();
        }
        if results.iter().any(|r| r.get("resources").is_some()) {
            batch["resource_passed"] = results
                .iter()
                .all(|r| r["resources"]["passed"] != false)
                .into();
        }
        batch["jobs"] = serde_json::Value::Array(results);
        return Ok(batch);
    }
    if args.check {
        standalone(&args)?;
        return agent::preflight([&args], false);
    }
    if let Some(input) = args.input.take() {
        if !args.direct_glb
            && !args.direct_blend
            && input.extension().is_some_and(|ext| {
                ["glb", "blend", "gltf"]
                    .iter()
                    .any(|name| ext.eq_ignore_ascii_case(name))
            })
        {
            blender_session(blender, false);
        }
        return convert(args, &input);
    }
    ensure!(args.albedo.is_none(), "albedo requires input");
    scene::check_legacy(&args)?;
    let manifest: Vec<Case> = match fs::read("cases.json") {
        Ok(bytes) => serde_json::from_slice(&bytes)?,
        Err(e) if args.list && e.kind() == io::ErrorKind::NotFound => {
            serde_json::from_str(include_str!("../cases.json"))?
        }
        Err(e) => {
            return Err(e)
                .context("benchmark requires cases.json and fixtures in working directory");
        }
    };
    if args.list {
        return Ok(serde_json::json!({"cases":manifest}));
    }
    let cases = select(&args, manifest)?;
    let mut ids = std::collections::HashSet::new();
    for c in &cases {
        ensure!(
            safe(&c.id)
                && c.samples.is_none_or(|n| n >= 4)
                && !c.frames.is_empty()
                && c.frames.windows(2).all(|p| p[0] < p[1]),
            "bad manifest"
        );
        ensure!(
            ids.insert(c.id.to_ascii_lowercase()),
            "duplicate case id {}",
            c.id
        );
    }
    ensure!(
        args.jobs.is_none_or(|n| (1..=12).contains(&n)),
        "jobs must be between 1 and 12"
    );
    let mut scores = Scores {
        backend: if args.captures.is_some() {
            "studio"
        } else {
            "preview"
        }
        .into(),
        ..Default::default()
    };
    let base: Option<Scores> = args
        .against
        .map(|p| -> Result<_> {
            let data = fs::read(&p).with_context(|| p.display().to_string())?;
            let mut scores: Scores = serde_json::from_slice(&data)
                .with_context(|| format!("bad baseline {}", p.display()))?;
            // Only these two archived files have a known sampling profile.
            // Other old runs cannot prove their sample count or texture shape.
            scores.pinned_legacy = matches!(
                hash(&data).as_str(),
                "6b46133c7ee5ed5334e70b4700038d74021f3f0397fe61a6727bafd7f821f6bb"
                    | "071d64a19b38877834ac7a2cd47a16b0705a24075fb383758291358f662de7b6"
            ) && hash(include_bytes!("../cases.json"))
                == "3c7812a12c3d7cdb9b6f95159307577fd13e29bf372d0313a4b04569e82fb76f";
            Ok(scores)
        })
        .transpose()?;
    if let Some(b) = &base {
        ensure!(b.backend == scores.backend, "backend mismatch");
        let mut count = 0;
        for case in &cases {
            for frame in &case.frames {
                let key = format!("{}/{frame}", case.id);
                ensure!(b.frames.contains_key(&key), "baseline missing {key}");
                count += 1;
            }
            focus::check_baseline(case, b)?;
        }
        if args.all && args.only.is_none() && args.shard.is_none() {
            ensure!(
                count == b.frames.len() && b.context.is_empty(),
                "full suite differs from baseline"
            );
        }
    }
    let dir = output_dir(args.name)?;
    if !args.worker {
        println!("Evidence: {}", dir.display());
    }
    let cache = if !args.no_cache && args.captures.is_none() {
        Some(cache::Cache::new(PathBuf::from(".local/preview"))?)
    } else {
        None
    };
    let jobs = if args.captures.is_some()
        || args.fail_fast
        || (args.focus.is_some() && args.jobs.is_none())
    {
        1
    } else {
        std::thread::available_parallelism()
            .map_or(1, |n| {
                n.get()
                    .min(args.jobs.unwrap_or(if args.no_cache { 9 } else { 3 }))
            })
            .min(cases.len())
    };
    let mut tasks: Vec<_> = cases.iter().enumerate().collect();
    let pipelined = jobs > 1 && args.no_cache && !args.scores_only;
    if jobs > 1 {
        tasks.sort_by_cached_key(|(_, c)| {
            let folder = Path::new("fixtures").join(&c.id);
            let size =
                fs::metadata(folder.join(format!("{}.json", c.frames[0]))).map_or(0, |m| m.len());
            let lighting = if c.group == "lighting" { 1_200_000 } else { 0 };
            let texture = if folder.join("albedo.png").is_file() {
                500_000
            } else {
                0
            };
            // Avoid scheduling all the largest albedo and JSON allocations at once.
            std::cmp::Reverse(
                (size.min(400_000) + 200_000 + lighting + texture) * c.frames.len() as u64,
            )
        });
        if pipelined {
            // Alternate heavy work with the next file needed by the place writer.
            // Leave short sequences at the end so workers finish together.
            let heavy = tasks.split_off(jobs);
            let mut ordered: BTreeMap<_, _> =
                heavy.iter().map(|&task| (&task.1.id, task)).collect();
            let mut ranked = heavy.iter();
            while let Some((_, task)) = ordered.pop_first() {
                tasks.push(task);
                if let Some(task) = ranked.find_map(|(_, c)| ordered.remove(&c.id)) {
                    tasks.push(task);
                }
            }
        }
    }
    let next = std::sync::atomic::AtomicUsize::new(0);
    let process = |ready: Option<&std::sync::mpsc::Sender<(String, String)>>| -> Result<_> {
        let mut local = Scores {
            backend: scores.backend.clone(),
            ..Default::default()
        };
        let mut memo = cache.clone();
        let evaluation = Evaluation {
            dir: &dir,
            captures: args.captures.as_deref(),
            base: base.as_ref(),
            ready,
            parallel: jobs == 1 && args.jobs.is_none() && args.no_cache && args.captures.is_none(),
            scores_only: args.scores_only,
        };
        let mut results = vec![];
        while let Some(&(index, c)) =
            tasks.get(next.fetch_add(1, std::sync::atomic::Ordering::Relaxed))
        {
            let outcome = evaluate(c, &mut local, memo.as_mut(), &evaluation)
                .with_context(|| format!("case {}", c.id))?;
            let stop = args.fail_fast && outcome.status != "PASS";
            results.push((index, outcome));
            if stop {
                break;
            }
        }
        Ok((results, local, memo.map_or(0, |m| m.hits)))
    };
    let mut combined = vec![];
    let mut hits = 0;
    std::thread::scope(|scope| -> Result<()> {
        let (tx, rx) = std::sync::mpsc::channel();
        let writer = pipelined.then(|| scope.spawn(|| studio::pipeline(&dir, &cases, rx)));
        let output = std::thread::scope(|scope| -> Result<()> {
            let run_lane = || process(pipelined.then_some(&tx));
            let workers = (1..jobs).map(|_| scope.spawn(run_lane)).collect::<Vec<_>>();
            let results = run_lane()?;
            for (rows, local, n) in std::iter::once(results).chain(
                workers
                    .into_iter()
                    .map(|w| w.join().unwrap())
                    .collect::<Result<Vec<_>>>()?,
            ) {
                combined.extend(rows);
                scores.frames.extend(local.frames);
                scores.context.extend(local.context);
                hits += n;
            }
            Ok(())
        });
        drop(tx);
        output?;
        if let Some(writer) = writer {
            writer.join().unwrap()?;
        }
        Ok(())
    })?;
    combined.sort_by_key(|(index, _)| *index);
    let mut outcomes = vec![];
    let mut failed = false;
    for (index, result) in combined {
        let c = &cases[index];
        let m = result.worst;
        if !args.worker {
            println!(
                "{:10} {:10} IoU {:.4}  color {:.4}  motion {:.4}  {} ms  first {:?}  regressions {:?}",
                c.id,
                result.status,
                m.iou,
                m.color,
                m.motion,
                result.ms,
                result.first_failure,
                result.regressions
            );
        }
        // A better baseline must never pardon a quality miss.
        failed |= result.status != "PASS";
        outcomes.push(result);
    }
    if args.captures.is_none() && !pipelined && !args.scores_only {
        studio::write(
            &dir,
            scores
                .frames
                .iter()
                .map(|(key, record)| (key.as_str(), record.packet.as_str())),
        )?;
    }
    fs::write(dir.join("scores.json"), serde_json::to_vec_pretty(&scores)?)?;
    let elapsed = started.elapsed().as_millis();
    if !args.worker {
        println!(
            "{hits} of {} previews reused, every frame scored",
            scores.frames.len()
        );
    }
    let mut report = serde_json::json!({
        "frames":scores.frames.len(), "evidence":dir,
        "reused":hits,
        "backend":scores.backend,"limits":LIMIT,"selected":cases.len(),
        "completed":outcomes.len(),"cases":outcomes,"ms":elapsed,
        "baseline_gate":base.is_some(),"gate_passed":!failed
    });
    if args.focus.is_some() {
        report["focused"] = true.into();
        report["context_frames"] = scores.context.len().into();
        for (index, case) in outcomes.iter().enumerate() {
            if let Some(frame) = case.first_failure.iter().chain(&case.regressions).min() {
                let key = format!("{}/{frame}", case.case);
                report["cases"][index]["first_mismatch"] = serde_json::json!({
                    "target": key,
                    "actual": scores.frames[&key].metrics,
                    "baseline": base.as_ref().map(|b| b.frames[&key].metrics),
                    "limits": LIMIT
                });
            }
        }
    }
    if args.scores_only {
        report["scores_only"] = true.into();
    } else {
        let page = include_str!("../report.html")
            .replace("/*REPORT*/", &report.to_string())
            .replace("/*FRAMES*/", &serde_json::to_string(&scores.frames)?);
        fs::write(dir.join("index.html"), page)?;
    }
    fs::write(dir.join("report.json"), serde_json::to_vec_pretty(&report)?)?;
    if !args.worker {
        println!(
            "{} frames in {elapsed} ms, {} gate {}",
            scores.frames.len(),
            if base.is_some() {
                "regression"
            } else {
                "quality"
            },
            if failed { "failed" } else { "passed" }
        );
    }
    Ok(report)
}

enum JsonHost<'a> {
    Worker(&'a mut scene::Blender),
    Single,
    Embedded,
}

fn dispatch(line: &str, host: JsonHost<'_>) -> Result<serde_json::Value> {
    if line.trim_start().starts_with('[') {
        return fit::many(line);
    }
    let mut args: Args = match serde_json::from_str(line) {
        Ok(args) => args,
        Err(e) => {
            if line.len() <= 1024 * 1024
                && let Ok(value) = ops::parse(line.as_bytes())
                && value.get("op").is_some()
            {
                // In a shared library current_exe identifies the host, not this compiler.
                ensure!(
                    !matches!(host, JsonHost::Embedded)
                        || value["op"] != "optimize"
                        || value.get("cache_dir").is_none(),
                    "cache_dir requires the CLI or JSON Lines worker"
                );
                if value["op"] == "optimize"
                    && value["plan"] != true
                    && value["input"].as_str().is_some_and(|s| {
                        Path::new(s)
                            .extension()
                            .is_some_and(|x| x.eq_ignore_ascii_case("blend"))
                    })
                    && let JsonHost::Worker(session) = host
                {
                    *session = scene::Blender::default();
                }
                return ops::run(&value);
            }
            return Err(e.into());
        }
    };
    // Single-request stdin already supports the CLI's batch and benchmark
    // options, but cannot preserve a session across fit requests.
    let mut temporary = scene::Blender::default();
    let blender = match host {
        JsonHost::Worker(session) => Some(session),
        JsonHost::Single => {
            ensure!(
                !(args.keep_blender && args.fit.is_some()),
                "fit keep_blender requires the JSON Lines worker"
            );
            Some(&mut temporary)
        }
        JsonHost::Embedded => None,
    };
    ensure!(
        blender.is_some()
            || args.batch.is_some()
            || args.input.is_some()
            || args.list
            || args.capabilities
            || args.fit.is_some(),
        "use the CLI worker for benchmark suites"
    );
    args.worker = true;
    args.no_cache = true;
    run_request(args, blender)
}

fn run_request(args: Args, blender: Option<&mut scene::Blender>) -> Result<serde_json::Value> {
    let compact = args.brief;
    let mut report = run(args, blender)?;
    if compact {
        brief::project(&mut report);
    }
    Ok(report)
}

fn envelope(result: Result<serde_json::Value>) -> serde_json::Value {
    match result {
        Ok(mut report) => {
            agent::summarize(&mut report);
            let mut reply = serde_json::json!({"exit":quality_exit(&report)});
            reply["result"] = report;
            reply
        }
        Err(err) => {
            let mut reply = serde_json::json!({"exit":2,"error":format!("{err:#}")});
            if let Some(interrupted) = err.downcast_ref::<agent::Interrupted>() {
                reply["progress"] = interrupted.progress();
            }
            reply
        }
    }
}

fn threads() -> usize {
    std::thread::available_parallelism().map_or(1, |n| n.get().min(4))
}

/// An in-process JSON worker for trusted agent requests. The caller owns the
/// working directory and must keep it fixed until all operations complete.
/// Use the CLI worker when process isolation or persistent Blender is needed.
pub struct Compiler {
    pool: rayon::ThreadPool,
}

impl Compiler {
    /// Start a bounded pool without initializing the caller's global Rayon pool.
    pub fn new() -> Result<Self> {
        Ok(Self {
            pool: rayon::ThreadPoolBuilder::new()
                .num_threads(std::thread::available_parallelism().map_or(1, |n| n.get().min(8)))
                .build()?,
        })
    }

    /// Run one fresh input, batch or list request synchronously. Invalid inputs return exit 2.
    /// No generated data or loaded Blender scene is kept between requests.
    pub fn request(&mut self, line: &str) -> serde_json::Value {
        self.pool
            .install(|| envelope(dispatch(line, JsonHost::Embedded)))
    }
}

fn worker() -> Result<()> {
    use std::io::BufRead;
    let mut blender = scene::Blender::default();
    let mut out = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        let response = envelope(dispatch(&line?, JsonHost::Worker(&mut blender)));
        serde_json::to_writer(&mut out, &response)?;
        writeln!(out)?;
        out.flush()?;
    }
    Ok(())
}

fn execute(
    mut args: Args,
    json: bool,
    report: &mut asset_report::Pending,
) -> Result<serde_json::Value> {
    if args.capabilities {
        return Ok(agent::capabilities(true));
    }
    rayon::ThreadPoolBuilder::new()
        .num_threads(threads())
        .build_global()?;
    if args.worker {
        ensure!(!json, "--worker already uses JSON Lines");
        worker()?;
        return Ok(serde_json::Value::Null);
    }
    match args.command.take() {
        Some(Command::Tool(tool)) => {
            if matches!(&tool, ops::Tool::Optimize { input, out, plan: false, fast: false, .. }
                if input.is_dir() && (!json || out.is_some()))
            {
                return tool.execute_folder(report);
            }
            if matches!(&tool, ops::Tool::Optimize { input, plan: false, .. } if !input.is_dir()) {
                return report.optimize(|| tool.execute());
            }
            return tool.execute();
        }
        Some(Command::Fit(fit)) => return fit.run(fit.brief),
        Some(Command::Mcp { root }) => {
            ensure!(!json, "mcp already uses JSON-RPC");
            mcp::serve(&root)?;
            return Ok(serde_json::Value::Null);
        }
        None => (),
    }
    args.worker = json || args.brief;
    run_request(args, None)
}

fn quality_exit(report: &serde_json::Value) -> u8 {
    if let Some(code) = report["project_exit"].as_u64() {
        return code as u8;
    }
    if let Some(rows) = report["fits"].as_array() {
        return rows
            .iter()
            .map(|row| row["exit"].as_u64().unwrap_or(2) as u8)
            .max()
            .unwrap_or(2);
    }
    u8::from(
        report["gate_passed"] == false
            || report["resources"]["passed"] == false
            || report["resource_passed"] == false,
    )
}

/// Parses process arguments and initializes the global Rayon pool once per process.
pub fn cli() -> ExitCode {
    let mut argv: Vec<_> = std::env::args_os().collect();
    let json = argv
        .iter()
        .take_while(|a| *a != "--")
        .position(|a| a == "--json")
        .is_some_and(|i| {
            argv.remove(i);
            true
        });
    let mut print = json;
    let mut report = asset_report::Pending::default();
    let result = if json && argv.len() == 2 && argv[1] == "-" {
        // Skip the command-line parser entirely for a single wire request.
        use std::io::Read;
        (|| -> Result<_> {
            rayon::ThreadPoolBuilder::new()
                .num_threads(threads())
                .build_global()?;
            let mut line = String::new();
            io::stdin()
                .lock()
                .take(8 * 1024 * 1024 + 1)
                .read_to_string(&mut line)?;
            ensure!(line.len() <= 8 * 1024 * 1024, "request exceeds 8 MiB");
            let args = line.strip_prefix('\u{feff}').unwrap_or(&line);
            dispatch(args, JsonHost::Single)
        })()
    } else {
        match Args::try_parse_from(argv) {
            Err(e) if !json || !e.use_stderr() => e.exit(),
            Err(e) => Err(anyhow::anyhow!("{e}")),
            Ok(args) => {
                print |= args.capabilities
                    || args.list
                    || args.input.is_some()
                    || args.batch.is_some()
                    || args.brief
                    || matches!(args.command, Some(Command::Fit(_) | Command::Tool(_)));
                execute(args, json, &mut report)
            }
        }
    };
    let (code, value) = if json {
        let reply = envelope(result);
        (reply["exit"].as_u64().unwrap() as u8, reply)
    } else {
        match result {
            Ok(mut report) => {
                agent::summarize(&mut report);
                if let Some(message) = diagnosis::message(&report) {
                    // A broken diagnostic sink must not discard the stdout report.
                    let _ = writeln!(io::stderr().lock(), "{message}");
                }
                (quality_exit(&report), report)
            }
            Err(error) => {
                let _ = writeln!(io::stderr().lock(), "ERROR: {error:#}");
                return ExitCode::from(2);
            }
        }
    };
    if print {
        let mut out = BufWriter::new(io::stdout().lock());
        if serde_json::to_writer(&mut out, &value).is_err()
            || writeln!(out).and_then(|_| out.flush()).is_err()
        {
            report.discard();
            return ExitCode::from(2);
        }
        if !json && let Some(message) = value["folder_review"]["message"].as_str() {
            let _ = writeln!(io::stderr().lock(), "{message}");
        }
    }
    ExitCode::from(code)
}
