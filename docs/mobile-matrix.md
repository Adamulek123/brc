# Mobile budget matrix

This benchmark answers a practical question for a build agent. Can a fresh JSON request turn a textured GLB into one Roblox module within four hard limits while keeping its appearance and shape?

For denser geometry, scanned textures and complex materials, run the [production benchmark](production.md) with the same limits.

The [rerun after the atlas and assembly changes](measurements/mobile-v3-windows.json) passed all 600 fits, including 3,000 independent silhouette comparisons. See [pack measurements](pack.md) for a separate experiment that combines assets and shares resources.

## Run it

Use Python 3.11+, a release build, and Blender 4.5 on PATH or set `BLENDER` to its absolute executable path. On Windows append `.exe` to the compiler path.

```sh
cargo build --release --locked --bin brc
python scripts/mobile_assets.py --fetch
python scripts/mobile_suite.py target/release/brc .local/mobile/pilot-results.json --split development --limit 4 --trials 2
python scripts/mobile_suite.py target/release/brc .local/mobile/all-results.json
python scripts/mobile_suite.py target/release/brc .local/mobile/packed-results.json --pack-size 60
python scripts/mobile_suite.py target/release/brc .local/mobile/worker-results.json --pack-size 60 --ready-worker
python scripts/test_mobile_suite.py
```

Choose fresh report paths. The runner checks the full [source catalog](mobile-sources.md) and verifies every selected GLB, license and palette before and after the batch. With `--split` or `--limit`, files outside the selection can be absent. Run `python scripts/mobile_assets.py` to verify every file offline. Each trial uses a new process and workspace. Repeated trials must agree on the module hash, verdict, scores and accounting. Scratch modules are removed after scoring. Only the small reports and downloaded inputs need to stay on disk. The final command audits the committed Windows measurements offline and checks rejection of malformed evidence.

The default launches one process per fit. With `--pack-size 60`, a process handles 20 models at three budgets per model. The same resource, module and silhouette checks run in both modes. Packed timings and process peaks are recorded once per invocation in `packs`, with the sum of invocation times and maximum process peak under `pack_totals`. The time includes startup and JSON transport and excludes independent verification and cleanup. Use a multiple of three to keep each model's policies together.

For a faster check, `--compile-only` skips Blender. It reports `compiled`, never `passed`. The manual Linux CI job uses this mode with the installed kit. Exit 0 means every requested check succeeded, 1 indicates a refused model or failed silhouette, and invalid evidence or a tool failure stops the run with a nonzero exit. Inspect `rows["model-id/tier"]` for the first failure. Reproduce the fit with the [JSON interface](fit-glb.md) and the model path from the [manifest](../assets/mobile/sources.json). These are test policies. A game's limits may be different.

| Tier | Triangles | Mesh chunks | Decoded maps | Packet bytes |
|---|---:|---:|---:|---:|
| Compact | 1,500 | 12 | 96 KiB | 800,000 |
| Tight | 3,000 | 12 | 512 KiB | 1,600,000 |
| Standard | 6,000 | 24 | 1,280 KiB | 3,200,000 |

## Repeated budgets on one model

The [Windows measurements](measurements/fit-profiles-windows.json) compare the same ten 60-fit requests before and after the profile optimizations. Both versions use packs. All 600 module digests, cost reports, scores, issue counts and 3,000 silhouettes matched. These are compiler measurements on a PC. The independent geometry checks run outside the timer.

| Workload | Previous (`6095125`) | Updated | Speedup | Maximum working set |
|---|---:|---:|---:|---:|
| 600 fits, ten fresh processes | 13.28 s | 6.33 s | 2.10× | 18.79 → 20.96 MiB |
| 600 fits, ten ready workers | 10.45 s | 5.34 s | 1.95× | 19.35 → 21.07 MiB |
| Six GLBs, compact only, ready worker | 143.0 ms | 86.1 ms | 1.66× | 16.70 → 18.74 MiB |
| Three detailed GLBs, ready worker | 328.6 ms | 316.5 ms | 1.04× | 66.56 → 66.90 MiB |

The fresh-process total uses the prior recorded run. The ready-worker total alternates which build runs first for each pack. Each pair used the same inputs and fresh outputs. All ten pairs improved. The last two rows are medians of seven alternating pairs. A single WaterBottle fit on a ready worker was effectively unchanged at 73.5 versus 74.1 ms. The detailed set includes two expected refusals. The 200-model set has no refusals.

The fastest path pairs adjacent groups of small, opaque, single-material GLBs. It checks file size before decoding and checks retained geometry, texture storage and scene complexity after decoding. It renders 64 sample rows at a time. On a quality miss it reconstructs the first covered subpixel for each diagnostic location. The full renderer still handles translucent and larger models. Within a group, a generated control stays in memory. An identical passing packet can reuse its comparison at the same atlas size. Each fit still publishes its own evidence. See [agent packs](agents.md#fit-an-asset-pack) for eligibility and ordering.

Use `--ready-worker` with or without packs to measure one JSON Lines request per new worker after a capabilities handshake. Timing includes JSON encoding and reply decoding and excludes worker startup, shutdown and verification. The peak covers the whole worker lifetime. No input or result carries across requests.

### Textured Blender fits

Four saved scenes imported from WaterBottle, Lantern, BoomBox and BarramundiFish exercised the Blender exporter with the [detailed model policy](mobile-benchmark.md). With a worker and Blender already running, the median fell from 806 to 525 ms over 12 pairs. All 12 improved, plus four pairs in reverse order. The maximum sampled combined worker and Blender working set grew from 339 to 344 MiB. Starting Blender for each request gave 1,626 to 1,441 ms over eight pairs. These timings include refused fits. The exporter produced matching stage data and the same publication decisions. The [texture sampling guide](fit-glb.md#fitting-several-texture-sizes) describes when this applies.

## How much batching saves

Combining batching and the later optimizations reduced the measured time for 600 fits from 92.58 s to 6.33 s (14.62×). This historical comparison changes the submission strategy and compiler version. The table above isolates the latest changes with batching enabled on both sides.

The [Windows timing summary](measurements/fit-speed-windows.json) compares release builds from `ac61e49` and `6095125`. Each row covers the same 200 models and 600 policy decisions. Group all three budgets for a model together using the [agent pack format](agents.md#fit-an-asset-pack).

| How the agent submits the work | Individual fits | Packs of 60 | Speedup | Peak compiler memory |
|---|---:|---:|---:|---:|
| Launch per request | 92.58 s | 13.28 s | 6.97× | 19.52 → 18.79 MiB |
| Worker already running | 17.86 s | 10.48 s | 1.70× | 20.89 → 19.65 MiB |

The launch comparison uses the [previously recorded matrix](measurements/mobile-matrix-windows.json) and one new run with ten launches. All 600 module hashes, scores, issue counts, resource measurements and 3,000 silhouette results matched. For the worker comparison, each group of 60 ran on each build with a fresh worker after a capabilities request. Order alternated between groups. All ten groups ran faster with packs. Replies, manifests, module bytes and control images matched after normalizing paths and timings. Both totals include JSON transport and exclude independent verification. Filesystem caches were uncontrolled.

The pack interface amortizes startup. Within each group of adjacent identical paths the compiler decodes once, shares the high-detail control and reuses bounded atlas data. Static GLB fits can also reuse one simplified mesh across atlas trials. Every policy still has its own output directory and verdict. New requests read the inputs again.

### Smaller workloads

Seven alternating pairs per workflow on Windows gave these median request times. The three-model workload uses WaterBottle, the ambulance and a small nut at all three tiers. The eight distinct models are the first eight development entries in manifest order at the compact tier.

| Workload | Previous | Optimized | Speedup |
|---|---:|---:|---:|
| Three models × three budgets, fresh launches | 1,514 ms | 353 ms | 4.28× |
| Same jobs on a ready worker | 490 ms | 248 ms | 1.98× |
| Eight distinct models, fresh launches | 1,207 ms | 370 ms | 3.26× |
| Same jobs on a ready worker | 327 ms | 257 ms | 1.27× |
| One compact ambulance, ready worker | 66.9 ms | 47.9 ms | 1.40× |
| Ambulance, impossible one-byte packet cap, ready worker | 143.0 ms | 57.8 ms | 2.47× |

Single cold requests remain sensitive to startup. WaterBottle went from 199 to 218 ms in seven pairs and from 197 to 185 ms in an eleven-pair repeat. Budget-only cold medians also changed direction. Treat both as inconclusive. The [four detailed PBR controls](../scripts/bench_mobile.py) still accept WaterBottle and refuse BoomBox, Lantern and BarramundiFish under the test limits. Their refusals are separate from the 600 Kenney jobs.

### Repeated Blender work

For [saved-frame fits](agents.md#repeat-blender-fits), nine paired worker sessions each opened two different Blender files. The rotation used a simple mesh, a modifier scene and a textured bottle. The first request including Blender launch went from 1,043 to 905 ms median. The second went from 997 to 107 ms median with `keep_blender`. The heavier bottle took longer, so the sum of all nine second requests gives a more conservative **3.61×** improvement (10.67 to 2.95 s). Source evaluation and stage output still run every time.

Peak sampled combined working set for the second fit rose from 333 to 338 MiB. Maximum resident memory immediately after the reply rose from 7 to 265 MiB. These estimates sum the worker and child working sets at roughly 13 ms intervals. Close the worker after a burst. Leave reuse disabled when idle memory matters.

## What counts as a pass

1. The native fit request must pass, write exactly one module and agree with its manifest. The runner reassembles the embedded packet, checks the source and packet digests, counts triangles and runtime splits, and decodes each RGBA map to check its actual byte cost. A refused fit must publish no module.
2. The selected candidate must reach 0.95 foreground IoU and at most 0.06 foreground color error against the compiler's high-detail, 512px-atlas control. This first lit view can share importer errors with its control. Dark pixels can change the foreground mask.
3. Blender imports the original file independently. The [silhouette verifier](mobile-matrix.md#independent-mobile-silhouette-check) checks five 512×512 projections of the actual module against that source. Each must reach 0.95 IoU. Five edge-on models required a fixed oblique view chosen from the source alone. All directions are recorded.

The 200 GLBs use palette textures from six Kenney kits. They exercise static props, vehicles, buildings and thin panels. For larger PBR textures and difficult dark surfaces see the [four-source fit suite](mobile-benchmark.md) and [three reduction workflows](mobile-matrix.md#mobile-geometry-comparison). Use the existing motion suite for animation, simulation and effects.

## Recorded Windows run

**600/600 fits passed**, including all 3,000 independent silhouette checks. [Per-model measurements](measurements/mobile-matrix-windows.json) record the policies, hashes, raw timings, angles, resource costs and scores. The compiler was built from base `2be6556` plus the accompanying static fit changes on Windows 11 with Blender 4.5.17 for verification.

| Tier | Passed | Median / p95 | Peak compiler | Worst silhouette | Worst lit IoU | Max color error |
|---|---:|---:|---:|---:|---:|---:|
| Compact | 200/200 | 141.8 / 196.9 ms | 18.0 MiB | 0.97283 | 0.98292 | 0.03033 |
| Tight | 200/200 | 141.3 / 194.2 ms | 18.7 MiB | 0.99924 | 0.99741 | 0.00838 |
| Standard | 200/200 | 140.7 / 184.7 ms | 19.5 MiB | 0.99924 | 0.99741 | 0.00838 |

| Tier | Triangles delivered | Decoded maps | Control ÷ selected map bytes | Packets |
|---|---:|---:|---:|---:|
| Compact | 86,707 | 12.47 MiB | 16.84× | 22.92 MiB |
| Tight | 103,783 | 49.88 MiB | 4.21× | 74.00 MiB |
| Standard | 104,216 | 52.50 MiB | 4.00× | 77.53 MiB |

These are sums over 200 separately delivered modules. The controls total 210.00 MiB of decoded maps. Multiple models share palette images in the original kits, so these ratios describe the change from full-resolution compiler output. They cannot predict a game's memory saving from shared assets.

Source meshes ranged from 2 to 3,124 triangles, totaling 104,236. Only 26 models exceeded the compact triangle budget, one exceeded tight and none exceeded standard. Much of the gain is texture reduction. The part cap also mattered. One food prop had 24 parts and fit in two after opaque parts with the same material and sidedness were combined. The compact ambulance went from 2,804 triangles to 1,487. Its weakest angle still cleared 0.95.

The first eight SHA-256 digits modulo five selected 35 models for a separate final check (remainder zero). The other 165 were used in development. The first held-out pass cleared 104 of 105 jobs. The remaining ambulance exceeded 1,500 triangles. A smaller proportional target met the cap but failed the lit check. Weighting part budgets partly by surface area preserved its large panels. The final rerun includes this repair, so the 35 models now provide regression coverage. Future blind tests need new inputs.

Timing spans request serialization, a fresh compiler process, search, module delivery and JSON reply decoding. Tier order rotates by model. The distribution is across different models, one trial each. Verification and Blender run outside this interval. Peak is the largest Windows compiler working set. Filesystem caches were uncontrolled. Decoded map bytes exclude geometry, runtime and GPU overhead. This suite does not measure phone memory, frame rate or real-client allocation success. See [runtime setup](runtime.md) for client checks.

## Independent mobile silhouette check

Run this alongside the [mobile benchmark](mobile-benchmark.md) for trusted static GLBs. Keep the selected modules until the batch finishes. Resolve each `result.selected.module` relative to the fit process's working directory. Count refusals separately.

From the checkout, use Blender 4.5 with its bundled glTF importer and NumPy.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/mobile_views.py -- INPUT.json OUTPUT.json
```

Supply a JSON list with absolute paths. For example, replace the run directory below with the selected run.

```json
[
  {
    "id": "WaterBottle",
    "source": "/absolute/path/to/WaterBottle.glb",
    "module": "/absolute/path/to/runs/SELECTED/Scene.rbxmx"
  }
]
```

The output preserves input order and IDs. Each row has `ious` and `passed`. **All five IoUs must reach 0.95** before rounding. Invalid inputs such as a missing packet chunk, bad index or blank reference view yield `passed: false`, an empty score list and an `error` string. Check every row even when Blender exits successfully. An unreadable batch or failure to write results fails the command.

### What is measured

Blender imports each distinct consecutive original into an empty scene. World transforms apply before the fixed direct-GLB rotations of −28° about Z followed by −72° about X. The center of the original triangle bounds maps to the origin and the longest extent maps to 3.65 units. The selected module already stores positions in this coordinate system. The check never recenters or rescales the candidate to its own bounds.

The reader joins the module's numbered StringValue chunks, verifies the embedded SHA-256 and decodes each part's first pose and level 1 triangle indices. It reads signed little-endian XYZ values at 12-byte strides and divides by 16,383. It does not execute Luau or use the compiler's render, control mesh, scores or textures.

Both meshes use the same orthographic 7-unit square centered at the origin. A NumPy scanline rasterizer counts two-sided triangle coverage at 512 × 512 pixel centers. IoU is the number of pixels covered by both meshes divided by the number covered by either mesh. View order in module coordinates is X, Y, Z, (1, 1, 1), (−2, 1, 1).

If an original produces an empty mask, only a nondegenerate, edge-on source qualifies for a replacement. Every triangle must have absolute projected area at most one millionth of its area. Each view has a fixed oblique backup, in order (1, −2, 3), (3, 1, −2), (−2, 3, 1), (2, 1, 3), (1, 3, 2). The scorer selects and records all five `directions` before reading the module. Any other blank reference blocks comparison. A blank candidate always fails.

Missing geometry can escape detection when occluded in every view, smaller than a pixel or within the allowed silhouette error. This check provides no evidence about materials, alpha, normals, animation, Studio behavior or device performance. Keep the separate color and resource checks.

### Local control

With compiler base `2be6556`, Blender 4.5.17 and the mobile policy, WaterBottle at 3,000 triangles scored 0.99925, 0.99949, 0.99996, 0.99937 and 0.99979. For a negative control, keep only triangles whose mean packed Y is negative in a scratch copy, then rebuild the chunks and packet digest. The remaining 1,414 triangles scored 0.70008, 0.98026, 0.71453, 0.79386 and 0.77527. The Y view alone would have accepted this loss.

## Mobile geometry comparison

All 12 variants produced modules at or below 3,000 triangles on the four [pinned originals](../assets/library/sources.json). The eight reduced GLBs and all 12 modules were individually byte-identical across three trials. Six modules landed exactly on 3,000. The other six were one to three triangles below it.

All 60 [independent silhouette checks](mobile-matrix.md#independent-mobile-silhouette-check) cleared 0.95. Minimum overlap across the four originals and five views per original was 0.99637 for BRC, 0.99688 for Blender and 0.99545 for gltfpack. [Raw measurements](measurements/mobile-comparison-windows.json) include module hashes, individual views and resource peaks. These checks cover geometry only. The [lit-image fit benchmark](mobile-benchmark.md) also tests color and can refuse these same assets.

### Reproduce on Windows

Use Python 3.11+, the release build at `target/release/brc.exe`, and portable Blender at `%LOCALAPPDATA%/Programs/Blender Foundation/blender-4.5.17-windows-x64/blender.exe`. The [mobile benchmark](mobile-benchmark.md) can populate the four originals in `.local/library/glb`. From the checkout run

```powershell
python -B scripts/mobile_compare.py --fetch --trials 3
```

`--fetch` downloads the [official gltfpack 1.3 Windows archive](https://github.com/zeux/meshoptimizer/releases/tag/v1.3) if missing. The script verifies SHA-256 `f6e9c09d66af23da3da71b86f0652d2413e81c734e0aecd1cd3d0e6e6e8645c0` before extracting the executable on every run. Omit the flag for offline use. The script also verifies the source lock and records the three executable digests.

Each invocation uses fresh trial directories under `.local/mobile/compare/`. Set `BLENDER` to override the Blender executable. By default only reports and the gltfpack tool remain. Pass `--keep` to retain logs, GLBs, manifests, modules and a scoring manifest.

- `summary.json` contains per-stage samples, medians, peaks, output hashes, actual counts, warnings and target misses. A failed or unstable route, overrun, residual triangle count change or silhouette failure causes a nonzero exit. Status `ok` describes build stability. Check `geometry_passed` for acceptance.
- `quality.json` contains five silhouette scores for each stable first-trial module against its **original** GLB. The optional `views.json` contains local paths. Keep it local. Every module here uses a single profile without fit search.

### Fixed procedure

1. Count triangles in the active GLB scene, including each mesh instance. Use the triangle-list index count or unindexed position count divided by three. Counts include degenerates. Verify the number imported by Blender. Each tool starts from the same original, with one target per scene.
2. BRC takes the original directly. Blender applies a triangulated Collapse Decimate modifier to each mesh at the common ratio `3000 / original_triangles`, then exports a GLB with modifiers applied. gltfpack uses `-si` with that ratio, `-se 0.02` and `-noq` to avoid extra vertex quantization. No per-asset tuning, aggressive fallback flag or retries. The tools use different error criteria, seam handling and rounding.
3. Run `brc.exe --input INPUT --direct-glb --mobile --module-only --atlas-size 128 --budget BUDGET --json --name ID`. Use 3,000 on each original and 6,000 on each reduced GLB to avoid a second reduction. Record the GLB count, BRC input count and final module count separately. A nonzero `residual_delta` flags a count change during packaging, which could include cleanup or further simplification. All eight deltas were zero, and all imported counts matched. Equal counts do not guarantee identical vertex data or materials.

### Observed results

The final release build used for the [200-model matrix](mobile-matrix.md) repeated all 12 routes once. All module hashes and 60 silhouette scores matched the three-trial baseline below.

Base `2be6556`, Windows 11, Ryzen 5 5600. The release executable matched the digest in the [original benchmark](measurements/mobile-windows.json). Each timing cell gives **median wall milliseconds / maximum peak working set in MiB** over three fresh process launches. The first stage of a Blender or gltfpack route writes a GLB. The module stage on those rows starts with that GLB. On BRC rows the module stage includes reduction of the original, atlas preparation and module writing in one process. There is no separate BRC GLB or reduction time. These boundaries and outputs differ, so the table supports no speedup claim.

| Original (triangles) | Route | Reduced GLB | Module | GLB ms / MiB | Module ms / MiB |
|---|---|---:|---:|---:|---:|
| WaterBottle (4,510) | BRC | — | 3,000 | — | 164.0 / 63.3 |
| | Blender | 2,999 | 2,999 | 2,217.7 / 288.5 | 202.3 / 63.1 |
| | gltfpack | 3,000 | 3,000 | 139.5 / 38.0 | 171.3 / 63.2 |
| BoomBox (6,036) | BRC | — | 3,000 | — | 200.6 / 64.9 |
| | Blender | 3,000 | 3,000 | 2,241.5 / 290.6 | 195.6 / 64.9 |
| | gltfpack | 2,999 | 2,999 | 180.8 / 39.2 | 205.9 / 64.7 |
| Lantern (5,394) | BRC | — | 2,997 | — | 205.1 / 64.2 |
| | Blender | 2,998 | 2,998 | 1,493.8 / 291.4 | 202.4 / 63.9 |
| | gltfpack | 2,999 | 2,999 | 166.8 / 37.5 | 231.0 / 64.0 |
| BarramundiFish (3,864) | BRC | — | 3,000 | — | 185.6 / 54.8 |
| | Blender | 2,999 | 2,999 | 1,490.3 / 288.2 | 183.9 / 54.6 |
| | gltfpack | 3,000 | 3,000 | 140.9 / 48.6 | 171.6 / 54.7 |

Trials reverse the source order on alternate passes and rotate the three routes for each asset. The timer spans process creation through exit, including startup, file I/O and writes. Hashing, counting, setup and verification are outside it. Each peak comes from the Windows process counter for that launch. It excludes the Python driver and any child processes. Sequential stage peaks cannot be added. Filesystem caches and concurrent host load were uncontrolled. The first WaterBottle gltfpack run took 2,124 ms, followed by 139 and 130 ms. All samples were retained.

Blender warned on all four exports that multiple texture nodes shared a sampler and the first node determined its behavior. BRC reported approximate ambient occlusion on WaterBottle, BoomBox and BarramundiFish, and approximate emission strength on WaterBottle, BoomBox and Lantern. Direct Lantern import also flagged two degenerate triangles. The GLB round trips can affect shading independently of geometry. No Studio captures, client memory measurements or device frame rates were collected.
