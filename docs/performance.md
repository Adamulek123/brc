# Fresh generation on Windows

Run `brc --all --no-cache --against baselines/preview.json` to regenerate every frame and bypass all artifact cache reads and writes. The JSONL worker forces the same behavior on every request. It keeps its process and lighting thread pool alive. Each job rereads and hashes every input, rebuilds every packet, rasterizes, writes the images, recomputes all scores and writes a new Studio place. Every result below passed the unchanged quality gates with zero reused frames.

## Results

The control was the original release executable from `cfbd5cd`. The candidate used `9810788`. Both ran on a Ryzen 5 5600 with 12 logical processors. Wall times include file I/O, evidence, scores, HTML and place assembly. CLI timings include process startup and exit. Worker timings measure a complete line request and response, excluding its one-time process and catalog startup. Memory is process peak working set as reported by Windows. Worker memory is a high-water mark over its lifetime.

Five alternating trials per mode. Peak memory is the median of the process high-water marks sampled after each trial. The worker keeps one process across the five trials.

| Frames | Mode | Median wall time | Rust report | Peak working set | Wall reduction |
|---:|---|---:|---:|---:|---:|
| 111 | original | 5879.26 ms | 5653 ms | 19.03 MiB | baseline |
| 111 | CLI | 610.70 ms | 528 ms | 26.61 MiB | 89.61% |
| 111 | worker | 503.56 ms | 501 ms | 29.84 MiB | 91.43% |
| 166 | original | 8789.64 ms | 8640 ms | 20.41 MiB | baseline |
| 166 | CLI | 822.23 ms | 772 ms | 31.00 MiB | 90.65% |
| 166 | worker | 780.30 ms | 778 ms | 34.10 MiB | 91.12% |

Timing varies under load, particularly near the 90% boundary. The original CLI and fresh CLI include Windows process creation. The worker runs all the same conversion and scoring steps without reusing any frame output. All 335 deterministic files on the smaller suite and 500 on the expanded suite matched the control byte for byte.

The previous implementation in `f247203` reduced fresh wall time by 79.6% on the original corpus. Performance depends on other programs, hardware and disk activity. These results cover Rust generation. They exclude building the executable, offline Cycles renders and live Studio capture. The one-time release build uses thin link-time optimization, which adds compilation time.

## Reproduce

Use Python 3.11+ on Windows, a fresh label and two release binaries. Save the original binary before changing revisions. The harness alternates the order of the three modes and verifies SHA-256 on all deterministic files after timing. It excludes only the report, timing file and HTML, which contain durations and run names. It rejects partial runs, failed gates and artifact reuse.

```powershell
cargo build --release --locked
python scripts/bench_fresh.py .local/before-cfbd5cd.exe target/release/brc.exe --label trial --repeat 5
python scripts/test_worker.py target/release/brc.exe
python scripts/test_incremental.py target/release/brc.exe
```

For the 111-frame run use the fixtures, manifest and baselines from `f247203` in a separate directory and invoke the same script and binaries by path from that directory. The local evidence lives under `.local/core111/runs/ordered-*` and `runs/ordered-*`. Each trial includes `timing.json`. Keep enough free space for about 313 MiB per expanded trial.

## Choosing the resource budget

The fast configuration trades memory for time. It did not deliver the earlier 30% memory reduction at the same time as the 90% speedup. Additional three-trial checks with `--no-cache` gave these medians. They used separate runs under variable machine load.

| Frames | Case workers | Wall time | Peak working set |
|---:|---:|---:|---:|
| 111 | 2 | 1.367 s | 12.85 MiB |
| 166 | 2 | 2.325 s | 14.81 MiB |
| 166 | 1 | 4.967 s | 11.30 MiB |

On the full suite, one case worker cut the peak by 44.6% relative to the original. The local timing directories are `lowpeak-*` for two workers and `serialproof-*` for one.


- Use `--jobs 2` or `-Jobs 2` in the wrapper for a lower working set. This limits concurrent case sequences. Lighting uses up to four additional shared threads. Studio scoring and fail-fast use one case at a time.
- Fresh jobs default to at most nine concurrent cases. The scheduler prioritizes expensive sequences and alternates later work with packets needed by the place writer. The writer streams closed files in deterministic order while other frames render. Each sequence stays ordered so temporal scores include adjacent samples. The rasterizer carries the already rendered overlap into the next band. Runtime AVX2 detection enables eight-wide depth and shadow tests. Other CPUs use scalar code.
- Regular CLI previews default to at most three concurrent cases and can reuse locally verified packet and PNG artifacts. Executable, source, albedo, reference and sample changes invalidate the affected entries. Scores and Studio captures never come from the preview cache. Use a trusted local cache. See [the agent interface](agents.md) for stateless job examples.

## Concurrent agents on Windows

If several agents are competing for the same machine, use the shared check in
each checkout. Give each run a fresh name.

```powershell
pwsh -File scripts/check.ps1 -Shared -All -ScoresOnly -Name shared-01
```

One cooperating check at a time holds a named mutex across the release build
and preview in the same login session. Each checkout keeps its own target and
runs directories. The build uses two Cargo jobs. Preview uses two case workers
by default, or one for a focused run. An explicit `-Jobs` changes the preview
limit only. Compiler internals and lighting can still use additional threads.
Direct Cargo, Blender and BRC commands stay outside the queue.

If you must force-stop a shared check, stop its whole process tree. Killing
only the PowerShell host releases the mutex while Cargo or BRC may still be
running, so the next queued check can overlap with the surviving process.

Use this when peak demand matters more than finishing the batch quickly.
Three simultaneous warm-build, 166-frame scores-only checks on Windows used
a median combined peak working set of 414 MiB across the sampled process trees.
With `-Shared` that fell to 306 MiB. Batch time rose from 3.96 to 8.36 seconds.
Three trials per mode produced identical scores. These measurements include
PowerShell startup and exclude a cold compilation.

For an unchanged compiler, run its release binary directly from the asset
project. Assign disjoint case shards to agents testing the same build. Keep the
combined pinned regression check for integration. Use `-ScoresOnly` for metric
checks and omit it when collecting images for visual review.
