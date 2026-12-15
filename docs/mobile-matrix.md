# Mobile budget matrix

This benchmark answers a practical question for a build agent. Can a fresh JSON request turn a textured GLB into one Roblox module within four hard limits while keeping its appearance and shape?

## Run it

Use Python 3.11+, a release build, and Blender 4.5 on PATH or set `BLENDER` to its absolute executable path. On Windows append `.exe` to the compiler path.

```sh
cargo build --release --locked --bin brc
python scripts/mobile_assets.py --fetch
python scripts/mobile_suite.py target/release/brc .local/mobile/pilot-results.json --split development --limit 4 --trials 2
python scripts/mobile_suite.py target/release/brc .local/mobile/all-results.json
python scripts/mobile_suite.py target/release/brc .local/mobile/packed-results.json --pack-size 60
python scripts/test_mobile_suite.py
```

Choose fresh report paths. The runner verifies the [pinned sources](mobile-sources.md) before and after the batch. Each trial uses a new process and workspace. Repeated trials must agree on the module hash, verdict, scores and accounting. Scratch modules are removed after scoring. Only the small reports and downloaded inputs need to stay on disk. The final command audits the committed Windows measurements offline and checks rejection of malformed evidence.

The default launches one process per fit. With `--pack-size 60`, a process handles 20 models at three budgets per model. The same resource, module and silhouette checks run in both modes. Packed timings and process peaks are recorded once per invocation in `packs`, with the sum of invocation times and maximum process peak under `pack_totals`. The time includes startup and JSON transport and excludes independent verification and cleanup. Use a multiple of three to keep each model's policies together.

For a faster check, `--compile-only` skips Blender. It reports `compiled`, never `passed`. The manual Linux CI job uses this mode with the installed kit. Exit 0 means every requested check succeeded, 1 indicates a refused model or failed silhouette, and invalid evidence or a tool failure stops the run with a nonzero exit. Inspect `rows["model-id/tier"]` for the first failure. Reproduce the fit with the [JSON interface](fit-glb.md) and the model path from the [manifest](../assets/mobile/sources.json). These are test policies. A game's limits may be different.

| Tier | Triangles | Mesh chunks | Decoded maps | Packet bytes |
|---|---:|---:|---:|---:|
| Compact | 1,500 | 12 | 96 KiB | 800,000 |
| Tight | 3,000 | 12 | 512 KiB | 1,600,000 |
| Standard | 6,000 | 24 | 1,280 KiB | 3,200,000 |

## How much batching saves

The [Windows timing summary](measurements/fit-speed-windows.json) compares release builds from `ac61e49` and the optimized compiler. Each row covers the same 200 models and 600 policy decisions. Group all three budgets for a model together using the [agent pack format](agents.md#fit-an-asset-pack).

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
3. Blender imports the original file independently. The [silhouette verifier](mobile-views.md) checks five 512×512 projections of the actual module against that source. Each must reach 0.95 IoU. Five edge-on models required a fixed oblique view chosen from the source alone. All directions are recorded.

The 200 GLBs use palette textures from six Kenney kits. They exercise static props, vehicles, buildings and thin panels. For larger PBR textures and difficult dark surfaces see the [four-source fit suite](mobile-benchmark.md) and [three reduction workflows](mobile-compare.md). Use the existing motion suite for animation, simulation and effects.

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
