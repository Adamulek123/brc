# Static prop residency in Studio

**Use one optimized mesh as the starting point.** Keep extra tiers only when their measured reduction in frame cost on target clients justifies the extra templates, placement anchors, swap latency and visible detail loss. A lower triangle count alone cannot establish that tradeoff.

## Evidence and limits

The December 29, 2026 pilot used BRC `15f56164b345696998fdbc251af46e99839b4d23`, Studio Edit 0.751.0.7511605, 794 × 461, Level10, a Ryzen 5 5600 and Radeon RX 6700 XT. Local front and rear captures showed the standard GLB and shared runtime at matching scale and orientation. Low blurred the vase pattern and cat face and made the barrel seam more visible. The three [pinned CC0 Poly Haven props](../assets/production/unseen.json) passed preparation and independent file verification. Costs below are file geometry, before Studio detail selection.

| Prop | Original | Low | Medium | High and runtime |
| --- | ---: | ---: | ---: | ---: |
| Ceramic vase | 9,408 | 1,500 | 3,000 | 6,000 |
| Barrel stove | 9,216 | 1,483 | 2,999 | 6,000 |
| Concrete cat | 11,950 | 1,500 | 3,000 | 6,000 |

**No valid timing or residency comparison.** Five attempted rows at 100 mixed placements were rejected. The viewport went blank and the empty scene retained a count of 1,018,368 triangles. All comparisons at 1, 3, 100 and 1,000 placements remain blocked. Studio accepted Automatic and Precise on session content. Their relative LOD behavior remains unverified. Edit memory tags for meshes and instances returned zero, so treat them as unavailable. No phone, emulator, published client or process-cold data.

Do not use the 3D Importer under a no-upload constraint. One separate pilot with **Upload to Roblox** unchecked created a new mesh and four image records, confirmed by their creation timestamps. [Roblox explains the setting](https://devforum.roblox.com/t/3d-import-uploads-animations-even-though-i-unchecked-upload-to-roblox/3138984/3). The importer comparison is blocked. The harness below decodes the pinned GLB arrays locally, freezes each mesh using `CreateDataModelContentAsync` and uses editable PBR maps. This tests session-scoped native MeshParts. Imported asset streaming, caching, tangent handling and LODs can differ.

## Prepare offline

Use Python 3.11+, Pillow, a release build and the exact [#174 controller](https://github.com/Adamulek123/brc/pull/174) object in Git. From the repository root use a new run name. Omit `--fetch` with verified cached assets.

```sh
git fetch origin pull/174/head
cargo build --release --locked --bin brc -j 2
python -B scripts/residency_prepare.py residency01 --fetch
python -B scripts/residency_report.py runs/residency01 --plan
python -B scripts/test_residency.py
```

Preparation checks source hashes, optimizes the compact, tight and standard profiles, verifies each GLB and standard runtime module and embeds their data in an inert, disposable place. It stores receipts, input and controller hashes in the run folder. The controller body comes directly from `6ecb26a96015505abcb1648314663a20f25cc33e` with a local catalog of verified models. This does not test the variants CLI.

## Capture and reject invalid runs

Use the [dedicated Studio operator](studio.md) and one owned Edit session for the entire batch. Never publish, save back, import, or run on a user place. Keep the viewport visible, graphics and lighting fixed and builds idle. Record the machine, backend, viewport, DPI and other workload. Check matching front and rear captures before trusting counters. For the pilot lineup, place the three normalized models at X −11, 0 and 11. Aim at the origin from (0, 5, ±23), vertical FOV 45. Keep raw images outside Git.

Start a managed session with owner `compiler` and the prepared run and identify its exact local file, Studio ID and RunId as in the Studio guide. Review the [adapter](../scripts/residency.js) and run in functions.exec from the checkout. Use half-open ranges within 0–81 to split calls, retaining one session. Renew the lease if needed.

```js
const measure = eval((await tools.exec_command({cmd:"Get-Content -Raw scripts/residency.js"})).output)
text(await measure({studio_id:ownedId,session:runId,run:"residency01",start:0,end:27}))
```

Continue with 27–54 and 54–81. Stop the owned session in a finally block via its managed launcher and confirm Status. Keep rejected trials and start a fresh run on any failure, viewport change, heavy background work, missing visual or blank frame. Run `python -B scripts/residency_report.py runs/residency01` only after capture. The report requires all 81 rows in order and rejects stale empty-scene counts, missing geometry, missing phases, incomplete swaps and changed profiles. Operator checks for visual validity and background contention remain necessary.

## What the numbers mean

Three blocks rotate condition and placement order. Each trial builds fresh templates, mounts, follows a fixed 90-frame camera route, clears and remounts for 60 frames. One vase, three distinct assets, 100 identical vases and 100 or 1,000 cyclic mixed placements separate placement count from content count. The two large mixed cells cover both GLB fidelities, actual `shareStatic=true` runtime handles, three fixed tiers and Auto. Smaller controls cover standard Automatic, runtime and fixed High.

The controller runs on real Heartbeats. Fixed modes switch High to Low or Low/Medium to High. Auto observes 720 additional frames without injected pressure. Check requested tiers and cursor in the raw series before attributing changes. No change during that window gives no evidence about downshifts. Construction and mounting are separate. First and remount times end two render events after all placements exist, a readiness proxy that cannot confirm pixel presentation. The runtime rebuilds after the last handle clears. All source payloads remain resident and caches can survive trials.

Each raw frame records phase, elapsed seconds, PreRender interval and wall interval in ms, total Studio MB, mesh, texture and instance tags, triangles, draw calls, CPU and GPU render ms, requested tier and controller cursor. The report drops the first five frames of each route, post-swap hold and adaptive observation for render pipeline settling. It tracks Auto changes throughout each mount, even before settlement, and encodes Low, Medium and High as 1, 2 and 3. It uses nearest-rank percentiles and medians across the three trials. Memory is total process change from the empty median, with phase tails and sampled peak. Sampling can miss transient allocations. Cleanup does not prove eviction.

For a separate physical-client study, use only previously authorized content and a client test place. Port the driver to a LocalScript, replacing Edit-only guards and settings with checks of client graphics and resolution. Repeat the same matrix on each device, recording model, OS, thermal state, streaming, cache state and actual on-screen checks. Split process-cold launches from warm remounts. Never pool Studio, emulator and hardware results.
