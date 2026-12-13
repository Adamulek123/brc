mod cache;
mod compiler;
mod pixels;
mod preview;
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

/// Evaluate the Rust compiler against pinned Blender fixtures from the repository root.
#[derive(Parser)]
struct Args {
    /// Include the larger validation set
    #[arg(long)]
    all: bool,
    /// Select a case or family, including validation cases
    #[arg(long)]
    only: Option<String>,
    /// Stable 1-based partition of selected cases, e.g. 2/3
    #[arg(long)]
    shard: Option<String>,
    /// Stop after the first failing case
    #[arg(long)]
    fail_fast: bool,
    /// Write to a new runs/<name> directory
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
}

#[derive(Deserialize)]
struct Case {
    id: String,
    group: String,
    frames: Vec<u32>,
    #[serde(default)]
    smoke: bool,
    #[serde(default)]
    samples: Option<u32>,
}
#[derive(Serialize, Deserialize)]
struct Record {
    fixture: String,
    packet: String,
    metrics: Metrics,
}
#[derive(Serialize, Deserialize)]
struct Scores {
    backend: String,
    frames: BTreeMap<String, Record>,
}
#[derive(Serialize)]
struct Outcome {
    case: String,
    status: String,
    worst: Metrics,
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
fn write_packet(path: &Path, packet: &compiler::Packet<'_>) -> Result<String> {
    struct Sink(fs::File, Sha256);
    impl Write for Sink {
        fn write(&mut self, data: &[u8]) -> io::Result<usize> {
            let n = self.0.write(data)?;
            self.1.update(&data[..n]);
            Ok(n)
        }
        fn flush(&mut self) -> io::Result<()> {
            self.0.flush()
        }
    }
    let mut sink = Sink(fs::File::create(path)?, Sha256::new());
    let mut writer = BufWriter::with_capacity(128 * 1024, &mut sink);
    serde_json::to_writer(&mut writer, packet)?;
    writer.flush()?;
    drop(writer);
    Ok(hex(&sink.1.finalize()))
}
fn hex(data: &[u8]) -> String {
    use std::fmt::Write;
    let mut s = String::with_capacity(64);
    for byte in data {
        write!(s, "{byte:02x}").unwrap();
    }
    s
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
    let result: Vec<_> = cases
        .into_iter()
        .filter(|c| match &args.only {
            Some(id) => id == &c.id || id == &c.group,
            None => args.all || c.smoke,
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
fn evaluate(
    case: &Case,
    dir: &Path,
    captures: Option<&Path>,
    scores: &mut Scores,
    base: Option<&Scores>,
    mut cache: Option<&mut cache::Cache>,
) -> Result<Outcome> {
    let start = Instant::now();
    ensure!(
        safe(&case.id) && !case.frames.is_empty() && case.frames.windows(2).all(|p| p[0] < p[1]),
        "bad manifest"
    );
    let src = Path::new("fixtures").join(&case.id);
    let dst = dir.join(&case.id);
    fs::create_dir(&dst)?;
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
    let mut previous = None;
    let mut worst = Metrics {
        iou: 1.,
        ..Default::default()
    };
    let mut first_failure = None;
    let mut regressions = vec![];
    for &frame in &case.frames {
        let key = format!("{}/{frame}", case.id);
        let source = fs::read(src.join(format!("{frame}.json")))?;
        let expected = Image::read(&src.join(format!("{frame}.png")))?;
        ensure!(
            expected.w == 256 && expected.h == 256,
            "expected a 256px square reference"
        );
        let fixture = hash(
            format!(
                "{}:{}:{}",
                hash(&source),
                hash(expected.data.as_flattened()),
                texture_hash
            )
            .as_bytes(),
        );
        let stem = dst.join(frame.to_string());
        let slot = cache
            .as_ref()
            .map(|c| c.slot(&key, &fixture, samples, texture.as_ref()));
        let hit = slot.as_ref().and_then(|s| s.load(&stem));
        let (actual, digest, pending) = if let Some(hit) = hit {
            drop(source);
            let (actual, digest) = hit.render(&stem)?;
            cache.as_mut().unwrap().hits += 1;
            (actual, digest, false)
        } else {
            let mesh = serde_json::from_slice(&source)?;
            drop(source);
            let packet = compiler::compile(mesh, texture.as_ref())?;
            let preview = if captures.is_none() {
                Some(preview::render(&packet, expected.w, samples)?)
            } else {
                None
            };
            let digest = write_packet(&stem.with_extension("json"), &packet)?;
            drop(packet);
            let actual = if let Some(folder) = captures {
                let path = folder.join(format!("{key}-{digest}.png"));
                let img = Image::read(&path)?;
                fs::copy(path, dst.join(format!("{frame}-raw.png")))?;
                let resolved = img.resolve(expected.w, samples)?;
                ensure!(
                    resolved.data.iter().any(|p| p.iter().any(|&v| v >= 48)),
                    "empty Studio viewport for {key}"
                );
                resolved
            } else {
                preview.unwrap()
            };
            (actual, digest, true)
        };
        let (m, panel) = if pending {
            pixels::compare::<true>(&expected, &actual, previous.as_ref())?
        } else {
            pixels::compare::<false>(&expected, &actual, previous.as_ref())?
        };
        drop(previous);
        if pending {
            let comparison = panel.encode()?;
            drop(panel);
            let image = actual.encode()?;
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
        if let Some(b) = base {
            let old = b
                .frames
                .get(&key)
                .with_context(|| format!("baseline missing {key}"))?;
            ensure!(old.fixture == fixture, "fixture changed for {key}");
            if regressed(m, old.metrics) {
                regressions.push(frame);
            }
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
        first_failure,
        regressions,
        ms: start.elapsed().as_millis(),
    })
}
fn run(args: Args) -> Result<ExitCode> {
    let started = Instant::now();
    let cases = select(
        &args,
        serde_json::from_slice(&fs::read("cases.json").context("run from project root")?)?,
    )?;
    let name = args.name.unwrap_or_else(|| {
        format!(
            "{}-{}",
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap()
                .as_millis(),
            std::process::id()
        )
    });
    ensure!(
        safe(&name),
        "use letters, digits, hyphens or underscores for run names"
    );
    let dir = Path::new("runs").join(name);
    fs::create_dir_all("runs")?;
    fs::create_dir(&dir).context("use a fresh run name")?;
    println!("Evidence: {}", dir.display());
    let mut scores = Scores {
        backend: if args.captures.is_some() {
            "studio"
        } else {
            "preview"
        }
        .into(),
        frames: BTreeMap::new(),
    };
    let base: Option<Scores> = args
        .against
        .map(|p| -> Result<_> { Ok(serde_json::from_slice(&fs::read(p)?)?) })
        .transpose()?;
    if let Some(b) = &base {
        ensure!(b.backend == scores.backend, "backend mismatch");
    }
    let cache = if !args.no_cache && args.captures.is_none() {
        Some(cache::Cache::new(PathBuf::from(".local/preview"))?)
    } else {
        None
    };
    // Keep each sequence ordered. Give textures a single lane to avoid
    // simultaneously expanding multiple atlases. Studio and fail-fast stay serial.
    let jobs = if args.captures.is_some() || args.fail_fast {
        1
    } else {
        std::thread::available_parallelism()
            .map_or(1, |n| n.get().min(3))
            .min(cases.len())
    };
    let mut lanes = vec![Vec::new(); jobs];
    let textured: Vec<_> = cases
        .iter()
        .map(|c| {
            Path::new("fixtures")
                .join(&c.id)
                .join("albedo.png")
                .is_file()
        })
        .collect();
    let first_plain = usize::from(jobs > 1 && textured.contains(&true));
    let mut loads = vec![0; jobs];
    for (index, c) in cases.iter().enumerate() {
        let lane = if textured[index] {
            0
        } else {
            (first_plain..jobs).min_by_key(|&j| loads[j]).unwrap()
        };
        loads[lane] += c.frames.len();
        lanes[lane].push((index, c));
    }
    let process = |lane: Vec<(usize, &Case)>| -> Result<_> {
        let mut local = Scores {
            backend: scores.backend.clone(),
            frames: BTreeMap::new(),
        };
        let mut memo = cache.clone();
        let mut results = vec![];
        for (index, c) in lane {
            let outcome = evaluate(
                c,
                &dir,
                args.captures.as_deref(),
                &mut local,
                base.as_ref(),
                memo.as_mut(),
            )
            .with_context(|| format!("case {}", c.id))?;
            let stop = args.fail_fast && outcome.status != "PASS";
            results.push((index, outcome));
            if stop {
                break;
            }
        }
        Ok((results, local.frames, memo.map_or(0, |m| m.hits)))
    };
    let mut combined = vec![];
    let mut hits = 0;
    std::thread::scope(|scope| -> Result<()> {
        let mut lanes = lanes.into_iter();
        let first = lanes.next().unwrap();
        let workers = lanes
            .map(|lane| scope.spawn(|| process(lane)))
            .collect::<Vec<_>>();
        let results = process(first)?;
        for (rows, frames, n) in std::iter::once(results).chain(
            workers
                .into_iter()
                .map(|w| w.join().unwrap())
                .collect::<Result<Vec<_>>>()?,
        ) {
            combined.extend(rows);
            scores.frames.extend(frames);
            hits += n;
        }
        Ok(())
    })?;
    combined.sort_by_key(|(index, _)| *index);
    let mut outcomes = vec![];
    let mut failed = false;
    for (index, result) in combined {
        let c = &cases[index];
        let m = result.worst;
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
        // A better baseline must never pardon a quality miss.
        failed |= result.status != "PASS";
        outcomes.push(result);
    }
    if let Some(b) = &base
        && args.all
        && args.only.is_none()
        && args.shard.is_none()
        && outcomes.len() == cases.len()
    {
        ensure!(
            scores.frames.keys().eq(b.frames.keys()),
            "full suite differs from baseline"
        );
    }
    if args.captures.is_none() {
        studio::write(&dir, &scores)?;
    }
    fs::write(dir.join("scores.json"), serde_json::to_vec_pretty(&scores)?)?;
    let elapsed = started.elapsed().as_millis();
    println!(
        "{hits} of {} previews reused, every frame scored",
        scores.frames.len()
    );
    let report = serde_json::json!({
        "reused":hits,
        "backend":scores.backend,"limits":LIMIT,"selected":cases.len(),
        "completed":outcomes.len(),"cases":outcomes,"ms":elapsed,
        "baseline_gate":base.is_some(),"gate_passed":!failed
    });
    fs::write(dir.join("report.json"), serde_json::to_vec_pretty(&report)?)?;
    let page = include_str!("../report.html")
        .replace("/*REPORT*/", &report.to_string())
        .replace("/*FRAMES*/", &serde_json::to_string(&scores.frames)?);
    fs::write(dir.join("index.html"), page)?;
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
    Ok(ExitCode::from(u8::from(failed)))
}
fn main() -> ExitCode {
    run(Args::parse()).unwrap_or_else(|e| {
        eprintln!("ERROR: {e:#}");
        ExitCode::from(2)
    })
}
