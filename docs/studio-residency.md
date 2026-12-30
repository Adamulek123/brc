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

## December 30 Studio results

**Keep optimized Automatic as the default for these static props.** At 100 mixed placements, both optimized fidelities drew 600,018 triangles and took 0.79 ms of GPU time. At 1,000, Automatic drew 2,692,518 triangles at 1.77 ms versus Precise's 6,000,018 at 2.96 ms. The shared runtime drew 6,000,018 at 4.43 ms. These are medians of the three route medians. The three GPU ranges at 1,000 did not overlap. The counter shows a scene-wide difference and cannot identify the LOD of any individual mesh. We did not independently verify the editable runtime's fidelity setting.

Fixed High reproduced optimized Automatic's triangle counts. Fixed Medium reduced GPU time to 1.43 ms and Low to 0.86 ms at 1,000. The cost was substantial. Including template construction, initial placement took 4.65–4.73 seconds across the fixed-mode medians, compared with 340 ms for optimized Automatic. At 100 the shared runtime mounted faster initially (152 vs 233 ms) and took longer to remount (117 vs 33 ms). At 1,000 the initial ranges overlapped and remount took 299 vs 150 ms.

Auto stayed at Medium throughout the common route in all six trials. With no artificial load it requested High 11.03–11.08 seconds after first mounting began. All six changes completed. The queue took 415–432 ms at 100 and 4,216–5,049 ms at 1,000. At 1,000, only 2.37–2.87 seconds of settled High remained in the observation, with median GPU times of 2.14–2.25 ms over that different portion of the path. Fixed sweeps took 449–500 ms and 4,232–4,501 ms respectively. There were no Auto downshifts or further changes on remount. Test sustained pressure and recovery on real devices before relying on Auto.

### Mixed placements

Each entry gives the median of three trials with the full range in parentheses. GPU is the median render counter on the common route. The p95 and p99 columns use PreRender intervals. The private-memory change and other CPU use cover the whole editor and outside workload respectively. Other CPU is an estimate over each trial as a percentage of machine capacity. All times are milliseconds.

| Mixed | Mode | Build + mount ms | Remount ms | GPU ms | Frame p95 ms | Frame p99 ms | Private Δ MiB | Other CPU % |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | Original Automatic | 527 (440–656) | 33 (32–34) | 1.16 (1.16–1.17) | 17.8 (17.3–17.9) | 18.2 (17.9–33.1) | 197.0 (193.3–319.7) | 38 (18–43) |
| 100 | Original Precise | 575 (458–644) | 33 (33–34) | 1.17 (1.16–1.19) | 17.7 (17.5–18.2) | 33.4 (17.8–33.7) | 47.4 (29.3–66.4) | 50 (32–55) |
| 100 | Optimized Automatic | 233 (232–233) | 33 (32–34) | 0.79 (0.77–0.79) | 17.5 (17.4–18.2) | 33.4 (17.6–33.7) | -73.0 (-89.5 to −61.8) | 32 (19–42) |
| 100 | Optimized Precise | 218 (216–238) | 33 (32–33) | 0.79 (0.79–0.80) | 17.9 (17.4–18.0) | 18.4 (18.3–33.7) | -0.7 (-1.7–11.1) | 37 (22–45) |
| 100 | Shared runtime | 152 (120–187) | 117 (116–133) | 1.00 (0.98–1.00) | 17.7 (17.3–17.8) | 32.7 (17.8–33.5) | 17.7 (17.2–24.7) | 44 (23–44) |
| 100 | Fixed Low | 867 (850–917) | 466 (450–466) | 0.52 (0.51–0.52) | 17.6 (17.4–17.7) | 18.0 (17.8–32.5) | -1.9 (-5.9 to −0.8) | 19 (19–45) |
| 100 | Fixed Medium | 884 (868–917) | 451 (449–466) | 0.61 (0.41–0.62) | 17.7 (17.6–17.8) | 18.0 (17.9–33.6) | 4.0 (2.9–7.1) | 29 (25–48) |
| 100 | Fixed High | 884 (869–916) | 450 (449–466) | 0.78 (0.69–0.79) | 17.5 (17.3–17.9) | 33.2 (32.8–33.6) | 5.8 (-4.6–7.3) | 26 (23–46) |
| 100 | Auto (Medium) | 866 (849–919) | 467 (450–467) | 0.61 (0.60–0.62) | 17.8 (17.5–17.9) | 33.7 (33.6–34.1) | 3.8 (3.3–6.7) | 27 (21–39) |
| 1000 | Original Automatic | 590 (589–640) | 154 (150–184) | 3.11 (2.97–3.13) | 17.6 (17.3–17.8) | 18.2 (17.7–33.0) | 198.5 (188.1–212.9) | 26 (25–28) |
| 1000 | Original Precise | 589 (588–657) | 150 (150–170) | 5.21 (4.66–5.28) | 17.3 (17.2–17.4) | 17.6 (17.5–33.1) | 66.5 (55.3–67.9) | 27 (21–35) |
| 1000 | Optimized Automatic | 340 (319–350) | 150 (133–150) | 1.77 (1.75–1.84) | 17.5 (17.4–17.7) | 33.2 (18.2–33.5) | -85.6 (-86.5 to −58.4) | 24 (16–26) |
| 1000 | Optimized Precise | 350 (317–350) | 165 (132–166) | 2.96 (2.95–3.08) | 17.7 (17.3–17.8) | 33.5 (18.0–34.0) | 8.8 (2.2–10.5) | 39 (18–41) |
| 1000 | Shared runtime | 318 (283–367) | 299 (275–333) | 4.43 (3.85–4.64) | 17.7 (17.4–17.9) | 32.8 (18.0–33.7) | 20.5 (18.5–24.5) | 23 (16–28) |
| 1000 | Fixed Low | 4668 (4667–4698) | 4300 (4249–4549) | 0.86 (0.86–0.89) | 17.7 (17.5–17.8) | 32.9 (18.2–55.7) | 2.7 (2.1–8.7) | 25 (25–39) |
| 1000 | Fixed Medium | 4651 (4633–4685) | 4250 (4250–4267) | 1.43 (1.41–1.44) | 17.6 (17.5–17.8) | 17.9 (17.8–18.1) | 15.1 (13.0–15.8) | 23 (22–32) |
| 1000 | Fixed High | 4734 (4652–4933) | 4249 (4232–4383) | 1.75 (1.74–1.77) | 17.4 (17.3–17.4) | 32.8 (19.4–32.9) | 14.8 (-4.1–15.3) | 34 (20–50) |
| 1000 | Auto (Medium) | 4852 (4717–4867) | 4265 (4216–4484) | 1.42 (0.94–1.44) | 17.7 (17.5–18.0) | 32.9 (32.6–34.3) | 8.4 (7.6–14.2) | 33 (26–48) |

With one prop or three distinct props all three controls (optimized, runtime and fixed High) used 0.37–0.38 ms of GPU time. With 100 identical vases they used 0.83, 1.04 and 0.84 ms respectively. The three corresponding initial times were 117, 55 and 600 ms. The raw report retains all 27 conditions.

### Fixed template costs

These are sums over distinct GLBs before placement. The local decoder expands four RGBA maps and uses 32 bytes per vertex, six per triangle and a 40-byte header per template. The same full place holds all encoded inputs throughout the run. Only the requested templates are constructed. These byte counts exclude editor, GPU, allocator, placement and controller overhead.

| Templates | GLB bytes | Vertices | Triangles | Vertex and index bytes | RGBA bytes | Decoded bytes including headers |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Three High | 1,479,220 | 12,479 | 18,000 | 507,328 | 3,145,728 | 3,653,176 |
| Nine across three tiers | 2,350,128 | 23,572 | 31,482 | 943,196 | 4,128,768 | 5,072,324 |

### Timing, workload and memory limits

This was one Windows Edit session on the pilot machine, Studio 0.751.0.7511608, 794 × 461, graphics Automatic. DPI and the actual graphics backend were unconfirmed. The quality counter read zero. The first two preflight samples of six readings each averaged 20.8% and 23% CPU. The third averaged 12.7%, peaked at 22% and showed a separate player using up to 0.16 cores. During the run the build monitor found no compiler, linker or Blender activity in 9,454 scans. Other CPU use varied from 8% to 57% across trials. This is a desktop case study with concurrent activity. It cannot establish isolated latency, an FPS gain or mobile performance.

All 81 trials passed the checks below. The four alternating front and rear High lineups showed the same three textured props, and empty counts were 18–28 triangles at baseline and 18 over the last ten cleanup frames. The 3.710, 2.325 and 3.820 second autosaves fit entirely inside 100.814, 147.162 and 128.430 second gaps. Maximum warmup was 266 ms.

Across all 36,198 frames, 129 PreRender and 145 wall intervals exceeded 50 ms. The worst were 355.27 and 353.50 ms during the first mount of 1,000 shared runtime placements (index 67, adjacent samples). The only such interval on the initial route was fixed Low at 1,000 (index 68, 55.68 and 55.73 ms). No interval exceeded 50 ms in Auto's observation phase.

The 10,438 host samples spanned 2,474–3,009 MiB private and 2,180–2,626 MiB working set. The longest interval was 322 ms. Empty baselines ranged from 2,181 to 2,521 Studio MB. Dynamic texture readings ranged from 0.70 to 144.70 MB, dynamic mesh read zero and the local texture and instance glob counters were invariant. At 1,000, optimized Automatic had median changes of −85.6 MiB private, −53.4 MiB working set and −53.2 Studio MB. The corresponding Auto changes were +8.4, +8.6 and +8.9. The negative values are consistent with reclamation between trials. **These results cannot rank memory savings.** Use separate processes with matched startup and idle controls to investigate.

The measured checkout was `71f2571906fdfe8a2266f2e3e15c8a7c6e4dfc92` including [#194](https://github.com/Adamulek123/brc/pull/194). The nine GLBs, original inputs and three runtime packet hashes matched the earlier builds. Each runtime loader grew by 826 bytes. Module SHA-256 prefixes for vase, stove and cat were `6510b78b`, `e4b258fe` and `f4ed6864`. The binary SHA-256 was `f4f4df47f6951875f7c1065b2e31600532440fb4745fa451186c3e32f02fcf02` and the place SHA-256 was `e28ce23fc7965a7de70c2b701a2cb3f870a4b51c2e9010335ab7d3f4696b8586`. The local evidence bundle `runs/resFinal01` retains all rows, checkpoints, receipts, hashes, host traces and the report. Earlier attempts below are excluded.

## Fresh-process memory protocol for future use

**Verified offline with synthetic tests only.** The eight-session study has not run. There are no paired memory measurements and no evidence from this protocol that either mode saves memory. The [December 30 results](#december-30-studio-results) from [#196](https://github.com/Adamulek123/brc/pull/196) cover 81 trials in a single Studio process.

Use the [preparation steps below](#prepare-offline) with a new run name such as `memory01`. Use `python -B scripts/residency_pairs.py runs/memory01 --plan` in place of the 81-trial plan. The four pairs run in order **AB BA BA AB**. A uses optimized Automatic, B uses the Auto controller. Each process loads the same full place and mounts 1,000 cyclic mixed placements in one mode only. Keep the machine, Studio build, Automatic editor profile and viewport fixed.

1. For each index 0 through 7, run `./scripts/residency_pairs.ps1 -Run memory01 -Index 0` with that index before launching. The six readings must average at most 17% CPU with no reading above 35%, at most 0.30 player cores, 0.25 VM cores and no active build, Blender or Studio process. Leave other applications alone. Keep failed preflights and wait for a quiet host.
2. On success, immediately launch one fresh managed local Edit session as described [below](#capture-and-reject-invalid-runs). Pass the same index to the wrapper, for example `await batch({measure,studio_id:ownedId,session:runId,run:"memory01",index:0})`. Keep the front and rear High checkpoints after sampling to avoid preloading templates. Inspect both images and confirm the registered PID and lease are gone before proceeding. Preserve failures and restart an invalid study under a new name.
3. Run `python -B scripts/residency_pairs.py runs/memory01` to validate all eight sessions and print absolute readings, deltas and paired comparisons. Review the raw traces for outside activity. A successful replay alone cannot rule out interference.

The driver waits until 40 seconds after process creation (up to 500 ms late), warms up for 15 frames and records 360 empty frames and 120 with templates. Both arms use the common 90-frame route and a further 960 moving frames. Auto must complete one Medium to High change. Both mounts must drain. The initial window uses the last 80 common frames and the settled window the last 120 observation frames. Peak means the highest sample from build through observation, before unmount. The report also checks remount and the last 120 of 240 cleanup frames.

For each metric, subtract the median of the final 120 empty frames from the reading for that stage, then subtract A's change from B's in each pair. Estimate idle drift by comparing 0.25–2.25 seconds of the empty phase with its final 120 frames. Reject the study if the empty phase does not cover that entire time window. Report a direction only if all four differences have the same sign and each magnitude exceeds the sum of both absolute idle drifts in its pair. This is a repeatability check. Fresh processes still share OS caches and all source payloads remain in the place. Process memory cannot isolate GPU allocations or establish physical-client costs.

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
