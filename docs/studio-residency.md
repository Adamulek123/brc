# Static prop residency in Studio

**Use one optimized mesh as the starting point.** Keep extra tiers only when their measured reduction in frame cost on target clients justifies the extra templates, placement anchors, swap latency and visible detail loss. A lower triangle count alone cannot establish that tradeoff.

## Evidence and limits

The December 29, 2026 pilot used BRC `15f56164b345696998fdbc251af46e99839b4d23`, Studio Edit 0.751.0.7511605, 794 × 461, Level10, a Ryzen 5 5600 and Radeon RX 6700 XT. Local front and rear captures showed the standard GLB and shared runtime at matching scale and orientation. Low blurred the vase pattern and cat face and made the barrel seam more visible. The three [pinned CC0 Poly Haven props](../assets/production/unseen.json) passed preparation and independent file verification. Costs below are file geometry, before Studio detail selection.

| Prop | Original | Low | Medium | High and runtime |
| --- | ---: | ---: | ---: | ---: |
| Ceramic vase | 9,408 | 1,500 | 3,000 | 6,000 |
| Barrel stove | 9,216 | 1,483 | 2,999 | 6,000 |
| Concrete cat | 11,950 | 1,500 | 3,000 | 6,000 |

Five pilot rows at 100 mixed placements were rejected. The viewport went blank and the empty scene retained a count of 1,018,368 triangles. Keep those rows separate. A fresh, visible local editor restored the changing counts. The cause of the earlier failure is unknown.

Do not use the 3D Importer under a no-upload constraint. One separate pilot with **Upload to Roblox** unchecked created a new mesh and four image records, confirmed by their creation timestamps. [Roblox explains the setting](https://devforum.roblox.com/t/3d-import-uploads-animations-even-though-i-unchecked-upload-to-roblox/3138984/3). The importer comparison is blocked. The harness below decodes the pinned GLB arrays locally, freezes each mesh using `CreateDataModelContentAsync` and uses editable PBR maps. This tests session-scoped native MeshParts. Imported asset streaming, caching, tangent handling and LODs can differ.

## Rejected runs and controls

Three fresh Studio Edit sessions on the pilot machine used BRC `dea61456aacf8423f4a900e5f1970c97a57424b8`, the same Studio version and viewport, and editor graphics Automatic. All 12 rebuilt payloads matched the pilot hashes. Each session completed 81 trials, but **all three batches were rejected**. The first run also recorded a 1,397 ms Auto remount stall and the second a 1,488 ms Low → High swap stall.

| Batch | Failed trial index | Placements and mode | Warmup ms | Overlapping Studio autosave ms |
| --- | ---: | --- | ---: | ---: |
| 1 | 34 | 100 identical, fixed High | 2,865 | 2,921 |
| 2 | 68 | 1,000 mixed, fixed Low | 2,063 | 3,619 |
| 3 | 79 | 1 optimized prop | 3,617 | 3,730 |

The owned Studio logs show an autosave overlapping every failed warmup. The third attempt left fixed 85-second gaps between blocks. Two saves landed in those gaps, then the third interrupted trial 79. Outside CPU use in the mixed trials ranged from 7% to 61% of host capacity. A separate player was active during the first two blocks. None of these batches can establish quiet-host performance.

Keep both clock checks. The original total-clock discrepancy must be under two seconds including warmup. The discrepancy from the first sample must be under half a second. All three failed trials passed the narrower sample check alone.

A fourth session started after a six-sample host check averaging 12.7% CPU. A separate build started during the batch. The pre-trial guard stopped before index 18, and 54 of 1,058 process samples recorded at least one build or Blender process. Retain the partial run for diagnosis only. A clear start cannot guarantee a quiet run.

A fifth session completed all 81 rows with no named build processes. Outside CPU use across the three blocks averaged 46%, 85% and 55%. Eight rows failed process coverage. The second block ran for 299 seconds and overlapped the next autosave in trial 51, which failed the clock check. This session was also rejected.

The original PowerShell sampler ran the process scan and memory read sequentially. In 32 alternating pairs against a local test process, the middle memory read took about 9 ms with a refreshed process object and 0.07 ms with a direct counter query. This measures sampler cost only. Host contention can still delay either task. Keep the 300 ms endpoint and 500 ms gap limits on both timelines.

## Prepare offline

Use Python 3.11+, Pillow, a release build and the exact [#174 controller](https://github.com/Adamulek123/brc/pull/174) object in Git. From the repository root use a new run name. Omit `--fetch` with verified cached assets.

```sh
git fetch origin pull/174/head
cargo build --release --locked --bin brc -j 2
python -B scripts/residency_prepare.py residency01 --fetch
python -B scripts/residency_report.py runs/residency01 --plan
python -B scripts/test_residency.py
node scripts/test_residency.js
```

Preparation checks source hashes, optimizes the compact, tight and standard profiles, verifies each GLB and standard runtime module and embeds their data in an inert, disposable place. It stores receipts, input and controller hashes in the run folder. The controller body comes directly from `6ecb26a96015505abcb1648314663a20f25cc33e` with a local catalog of verified models. This was the open #174 proposal at measurement time. The experiment does not test the variants CLI. The compiler's `roblox-auto` choice of detail at build time is independent of this runtime controller.

## Capture and reject invalid runs

Use the [dedicated Studio operator](studio.md) and one owned Edit session for the entire batch. Never publish, save back, import, or run on a user place. Keep the viewport visible, graphics and lighting fixed and builds idle. Record the machine, backend, viewport, DPI and other workload. Check matching front and rear captures before trusting counters. For the pilot lineup, place the three normalized models at X −11, 0 and 11. Aim at the origin from (0, 5, ±23), vertical FOV 45. Keep raw images outside Git.

Start a managed session with owner `compiler` and the prepared run and identify its exact local file, Studio ID and RunId as in the Studio guide. Leave the existing Edit graphics setting alone. Review the [adapter](../scripts/residency.js) and [batch wrapper](../scripts/residency_batch.js) and run in functions.exec from the checkout.

```js
const read = async name => eval((await tools.exec_command({cmd:"Get-Content -Raw scripts/"+name+".js"})).output)
const measure = await read("residency")
const batch = await read("residency_batch")
await batch({measure,studio_id:ownedId,session:runId,run:"residency01"})
```

The wrapper starts a Windows process sampler, alternates front and rear lineup captures around three blocks of 27 and stops the verified session in a finally block. If startup fails before ownership is verified, use the matching launcher to check Status and stop that exact run. Keep rejected trials and start a fresh run on any failure, viewport change, heavy background work, missing visual or blank frame.

This Windows protocol assumes the editor already uses a five-minute autosave interval and writes local Studio logs. Leave global settings alone. Before trial indices 25, 40 and 60, the [pause script](../scripts/residency_pause.ps1) matches the log by process start and disposable place name, waits up to 210 seconds for the next save to finish, then allows five seconds for recovery. These boundaries shorten the longest timed segment while preserving trial order and the three blocks of 27. Host sampling continues throughout. The report requires all three saves to fall entirely inside those gaps. A missing log, unexpected save or timeout invalidates the run.

Run `python -B scripts/residency_report.py runs/residency01` after capture for Level10. For an editor already set to Automatic, append `--graphics Automatic`. Keep those profiles separate. The report requires all 81 rows in order and rejects stale empty-scene counts, missing geometry, missing phases, incomplete swaps, changed profiles, missing process samples and blank or stale lineup captures. Visually check all four images. The image checks only screen for gross failures. Review other activity on the machine, including virtualization and GPU work that the process name checks can miss.

## What the numbers mean

Three blocks rotate condition and placement order. Each trial builds fresh templates, mounts, follows a fixed 90-frame camera route, clears and remounts for 60 frames. One vase, three distinct assets, 100 identical vases and 100 or 1,000 cyclic mixed placements separate placement count from content count. The two large mixed cells cover both GLB fidelities, actual `shareStatic=true` runtime handles, three fixed tiers and Auto. Smaller controls cover standard Automatic, runtime and fixed High.

The controller runs on real Heartbeats. Fixed modes switch High to Low or Low/Medium to High. Auto observes 720 additional frames without injected pressure. Check requested tiers and cursor in the raw series before attributing changes. No change during that window gives no evidence about downshifts. Construction and mounting are separate. First and remount times end two render events after all placements exist, a readiness proxy that cannot confirm pixel presentation. The runtime rebuilds after the last handle clears. All source payloads remain resident and caches can survive trials.

Native Automatic is a MeshPart render setting. Controller Auto selects a template tier whose parts also use Automatic. The report counts requests and completed queue sweeps separately. Drain time runs from the first observed request to the first observed cursor beyond the last placement. The driver also verifies every mounted template and pivot after draining. At four replacements per Heartbeat, even a perfect 60 Hz sweep of 1,000 changed placements takes at least 250 Heartbeats.

Each raw frame records phase, elapsed seconds, PreRender interval and wall interval in ms, total Studio MB, mesh, texture and instance tags, triangles, draw calls, CPU and GPU render ms, requested tier and controller cursor. The settled route and post-swap statistics omit their first five frames. With 85 remaining route frames, nearest-rank p99 is the maximum. The separate `audits` include both clocks on **every** frame in every phase, with the index of each interval over 50 ms. A long operation can affect adjacent samples on the two clocks. Do not add their counts.

Auto starts at Medium. The pinned controller waits three seconds, checks two-second windows and needs four good windows above 48 FPS to upgrade or two below 27 FPS to downgrade. It ignores intervals over 500 ms. The report separates the longer observation into stable tiers, queue transitions and the first five settling frames of each stable segment. These segments cover different portions of the camera path. Compare the initial 90-frame routes when `route_stable_medium` is 1. Tier codes 1, 2 and 3 mean Low, Medium and High. A missing drain duration indicates no completed change.

Compare `build_first_ms` across modes. It sums construction and first mount, excluding the deliberate template hold. Runtime constructs during mount. The controller builds all three templates per distinct prop. Look at remount separately. The rotation keeps High immediately before Auto in each mixed group, so cache and allocator carry-over remain possible.

The parallel `memory` array contains CoreMemory readings for dynamic mesh, dynamic texture, local texture and instance glob, then Studio instance count and average quality level. Zero or invariant counters cannot establish per-asset memory. The independent `host-<RunId>.csv` records UTC milliseconds, PID, private and working-set bytes, process CPU ticks, idle and total system ticks. A separate task records start and end times and the number of rustc, link and Blender processes in `builds-<RunId>.csv`. Each task waits 100 ms between reads. The host trace covers the whole editor, including caches, history, tools and garbage collection. Process deltas subtract the median empty phase from the median route. A negative delta can reflect reclamation of previous allocations. Never attribute it to a saving by the current mode.

For a separate physical-client study, use only previously authorized content and a client test place. Port the driver to a LocalScript, replacing Edit-only guards and settings with checks of client graphics and resolution. Repeat the same matrix on each device, recording model, OS, thermal state, streaming, cache state and actual on-screen checks. Split process-cold launches from warm remounts. Never pool Studio, emulator and hardware results.
