# Rust generation benchmark

The default preview command rebuilds a complete evidence directory, including the Studio place. Every run checks the current input hashes, scores every selected frame and applies the requested gates. `report.json` records the number of frames reused. Use `--no-cache` or `-NoCache` for independent verification after a compiler change.

## Full corpus on Windows

Five alternating trials per mode on a Ryzen 5 5600, with 26 cases and 111 frames. The original executable came from `cfbd5cd`. Each column shows a median. Peak working set measures resident memory for the Rust process. Wall time includes process startup and all evidence writes. The benchmark excludes Cargo, Blender reference rendering and Studio capture.

| Mode | Wall time | Rust report | Peak working set | Peak private commit |
| --- | ---: | ---: | ---: | ---: |
| Original | 11.572 s | 11.096 s | 19.23 MiB | 19.25 MiB |
| Fresh, cache disabled | 2.365 s | 2.099 s | 13.11 MiB | 9.68 MiB |
| Repeat, 111 hits | 0.734 s | 0.455 s | 9.86 MiB | 6.71 MiB |

Repeat generation reduced wall time by 93.7% and peak working set by 48.8%. Fresh generation reduced them by 79.6% and 31.8%. The 90% time goal applies only to repeat runs. A first run also writes the cache. Its priming time is recorded separately and excluded from both medians. Other jobs, including Blender, ran during measurement. Wall times ranged from 9.22 to 12.94 seconds for the original, 1.91 to 4.85 seconds fresh and 0.71 to 2.50 seconds on repeat.

All 335 deterministic files per trial matched the original byte for byte. These cover 111 packets, 111 previews, 111 comparison strips, scores.json and Benchmark.rbxlx. HTML and report.json contain run-specific timings. The pinned preview and Studio score files also matched exactly. Studio was checked by replaying the recorded 111 raw captures for matching packet hashes. No new Studio capture was performed. The lowest recorded Studio overlap was 0.9222 on comet/6. The highest color and motion errors were 0.0523 on chain/10 and 0.0573 on chain/14.

## Reproduce

From the repository root, save the original release executable before changing versions. Use Python 3.11+ on Windows and a new label for each benchmark. The script calls GetProcessMemoryInfo on each process handle, alternates the order, rejects failed gates or unexpected cache hits and compares files after timing.

```powershell
cargo build --release --locked
python scripts/bench.py .local/before-cfbd5cd.exe target/release/brc.exe --label trial --both --repeat 5 --verify
python scripts/test_incremental.py target/release/brc.exe
target/release/brc.exe --all --captures runs/corpus/captures --against baselines/studio.json --name replay
```

Local timing files for this measurement are under `runs/perfcheck-{mode}-{trial}/timing.json`. Modes 0, 1 and 2 correspond to the table rows in order. Trials are numbered 0 through 4. The recorded replay is in `runs/perfcheck-studio`. Replay requires the original local captures.

## How generation works

- The compiler processes up to three cases at once and keeps each sequence ordered. Textured cases share one worker to bound concurrent texture memory. Studio replay and fail-fast use a single case at a time. Lighting workers share the shadow tree and disk samples.
- The rasterizer keeps small overlapping bands of the full 4× color and depth buffers. Reconstruction reuses horizontal filter sums and rechecks near-rounding ties in the original order. Texture encoding and place assembly stream bounded chunks.
- The local preview cache uses about 72.4 MiB on disk for this corpus. Each frame has one replaceable entry under `.local/preview`. A changed executable invalidates all entries. Each lookup checks source JSON, decoded reference pixels, albedo pixels and dimensions, and sample count. A checksum covers the key, lengths, packet digest and both PNGs. Missing or damaged entries are regenerated. Only use a trusted local cache.
- Neither scores nor Studio captures are cached here. Motion is recomputed across changed and unchanged neighbors. The incremental test changes a material on one cloth frame in a disposable copy, checks that the other 110 frames were reused and compares the resulting evidence against a clean run.
