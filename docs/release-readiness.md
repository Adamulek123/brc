# BRC release checklist

The Windows x64 alpha targets trusted static props. Adaptive glass and high-to-low normal transfer remain experimental. The archived screen **failed strict validation** on Car Concept, Glass Vase Flowers and Stained Glass Lamp. The [separate 30-prop screen](production-props.md) has different failures. Neither measures physical phone performance.

## Hollow tinted glass

The [offline material comparison](../scripts/material_fidelity/README.md#extended-comparison-after-189) found lower response errors for the tumbler, amber and jade vessels. All three still failed on dark and light backgrounds and on the change between backgrounds. Jade's dark rim got worse. All emission views passed, though the cyan card became brighter and less accurate under lighting. Review the [shared tint advisory](agents.md#review-visual-risks) with lights on and off.

Hollow tinted glass remains experimental and outside strict visual acceptance. BRC does not automatically substitute Roblox's native Glass material. After calibration on blue in Studio 0.751.0.7511608, the native Glass experiment failed all six response checks on the amber and jade holdouts. The front, rear and rim views each failed on both repeats. In the separate overlap test, changing the transparent backing produced zero measured response behind native Glass on all 12 trials.

The [uniform transparency fix](scenes.md#uniform-transparency) in #194 makes fractional opacity visible for single-texel Scene and Pack maps. It does not reproduce tinted transmission, refraction or overlapping transparent layers. Inspect those effects against both light and dark backgrounds before accepting a prop.

## Offline Watch check

The [grouped Watch example](project.md#audit-and-watch-a-grouped-project) was tested on Windows at development commit `0c89b558` with 500 Blender-exported GLBs across eight groups and a local Audit handoff. The first revision used 500 fits. After three source edits, Watch ran three fits and reused 497 verified fits. One edit preserved both file size and modification time. All 500 asset IDs stayed stable, both handoffs verified and all eight groups met their budgets.

All 15 CPU views of the three changed GLBs passed. The review matched four recorded placement paths and proposed three IDs in `updates.json` because two placements shared one asset. An unchanged restart produced no new build or proposal. The test did not open Studio, apply updates or measure device performance. Cache reuse depends on the inputs, settings and budgets. A budget change can require new fits for unedited assets.

## Studio import and local plugins

One native double-door import created four meshes and one image with **Upload to Roblox** unchecked. Both hinges turned about the center. The leaves shared a mesh reference, while the two grips had different references. A verified [structured GLB](glb-structure.md) establishes the hierarchy in the file. Check what survived the import separately.

The [local Pivots plugin](distribution.md#build-local-studio-plugins) changes nested Model pivots on [compatible existing imports](glb-structure.md#restore-imported-studio-pivots). The Studio Edit replay for #195 at `98ef379` reconstructed session-only geometry with the real captured poses. Seven pivots changed, all five parts kept their transforms and each 70° swing had zero measured hinge drift. Undo failed when fixture setup was unrecorded. Recording setup separately and allowing it to settle produced a passing native Undo and Redo check. The replay did not repeat the cloud import. Pivots leaves split mesh references as they are.

[Sync](../studio/Sync/README.md) requires matching templates that already exist in the local place. The helper checks file hashes and bounds. It cannot prove the identity of an existing Studio mesh. Check template provenance, materials and placement before applying a revision.

Two additional Studio Edit checks exercised modules in local fixtures.

- **Audit (#199).** A scan of 9,701 placements produced 4,100 findings. Interrupting the ranking step published no partial list and left the scene unchanged. A repeat scan returned 4,100 findings and passed the ordering checks. Check the selection and any unknown costs before acting on a finding.
- **Sync (#205 at `c77fe70`).** The packaged controller updated 32 selected door placements using session-only meshes. Native Undo restored the previous revision and Redo reapplied the update. A separate control stayed unchanged. The controller refused joints on a template and a visual, including a change after preview. Keep gameplay joints on the host and preview again after edits.

The installed plugin toolbars, file pickers and clipboard transfer remain unverified. Try the controls and check the complete transferred data in a disposable copy. The module checks do not establish persistence after reopening a place or published asset permissions.

## Local quality tier checks

**Native import of quality tiers remains experimental and unverified.** Start with one optimized mesh per prop and Automatic render fidelity. If you use the optional quality menu, inspect scale, pivot alignment, seams, labels and transparency at every tier under your own lighting. Only use the 3D Importer with permission to create cloud assets.

In local Studio Play (#174 at `82c10a2`, Studio 0.751.0.7511608), Studio copied the menu script from `StarterPlayerScripts` to `PlayerScripts` and the controls appeared in `PlayerGui`. The client recorded 14 swaps across two rotated clock anchors, including the initial mounts. Auto selected Medium. Low, Medium and High all showed zero measured pivot drift. The fixture combined the three primitives of each tier into one `EditableMesh` and used a local `EditableImage`. Face UVs matched within tolerance and base-color pixel readbacks matched byte for byte.

Both dials stayed black at every tier. The unlit source base color also showed a black cover. Its glass material declares `BLEND`, but the RGB JPEG decodes with fully opaque alpha. On Low, the rims and bells showed faceting, a seam crossed the casing and color bled near the bezel. The two rotated front views do not establish readability, full material fidelity, transparency, frame rate or device performance.

## Candidate checks

1. Run `python scripts/audit_snapshot.py HEAD` on the committed candidate. Review the [license](../LICENSE), [notices](../THIRD_PARTY_NOTICES.md), [security contact](../SECURITY.md) and rights to redistribute each asset. Exclude private inputs, logs, ignored builds and Studio captures.
2. Follow the [release process](distribution.md#release-process) for owner approval, Windows and Linux integration, unsigned installers and artifact verification. Check fresh installs, CLI and JSON requests, MCP discovery and error recovery. Mount a module separately in a clean Studio place.
3. Reproduce the [visual checks below](#mobile-visual-reliability-on-windows). Match module hashes before reusing any lighting or [detail](detail-scoring.md) result. Record rejections as unmeasured for downstream visual checks. Link all failures in the release notes. A passing fit cannot certify lettering, refraction or allocation on a particular phone.

## Before claiming mobile performance

Start with one optimized native mesh per prop and Automatic render fidelity. In the [81-trial Studio benchmark](studio-residency.md#december-30-studio-results), 1,000 mixed placements took a median 340 ms to build and mount with optimized Automatic. The experimental Auto controller took 4,852 ms and stayed at Medium on the common route. Median GPU time on that route fell from 1.77 to 1.42 ms, with lower detail. This is separate from the compiler's `roblox-auto` budget selection.

The report replay at `9110029` matched all 81 rows. The measurements came from one desktop Edit session with other workloads. Memory reclamation between trials prevents ranking memory savings. The run did not establish an FPS improvement or phone performance.

See the [desktop startup measurements](phone-probe.md#investigate-the-first-mount-on-windows) for the first-mount investigation. Use an approved private experience with the required Roblox mesh and image permissions. Run the [phone probe](phone-probe.md) on a low-memory Android phone and an iPhone, with repeated cold and warmed sessions. Keep device, OS, graphics and thermal conditions with each result. Investigate allocation failures and frame spikes separately. Test the intended scene density and gameplay alongside the individual prop probe. Desktop Studio presets and Android emulators are useful rehearsals. Neither establishes a physical device's memory limit or sustained frame rate.

## Mobile visual reliability on Windows

**27 of 30 models passed on the first attempt.** The measurements below apply only to the recorded modules.

The [archived screen](measurements/visual-fittings-windows.json) used Blender 4.5.17 with Cycles HIP. All 30 assets fit the original mobile limits of 6,000 triangles, 24 mesh parts, 1,310,720 decoded map bytes and 3,200,000 packet bytes. All 150 silhouette views and 150 base-color views passed. Lighting rose from [173](measurements/visual-interfaces-windows.json) to **174 of 180 views**. The first-choice model count started at [22](measurements/automatic-production-windows.json).

Each view requires at least 0.95 silhouette overlap and at most 0.06 color error. The [diagnostic report](measurements/visual-fittings-diagnostics-windows.json) includes a separate 256-sample comparison and the three [quality search](quality-search.md) strategies. All nine strategy trials on the three remaining models failed lighting under the original limits. The search returned exit 1 and selected no module for each. The 16-sample release verdict stands regardless of the diagnostic result. Treat these six misses as material differences under bright lighting. Track the lamp pendant overlap separately as a geometry issue. Both still count against release.

| Model | Lighting views passed | Previous worst error | Current | At 256 samples | Observations |
|---|---:|---:|---:|---:|---|
| Car Concept | 4/6 | 0.08896 | 0.08840 | 0.06280 | The dim side view recovered by less than 0.00002. The bright side and overhead views still show too much of the interior through the canopy. |
| Glass Vase Flowers | 3/6 | 0.09184 | 0.08568 | 0.07577 | All three bright views miss. Reflections obscure the stems and the foot still looks too bright. |
| Stained Glass Lamp | 5/6 | 0.07722 | 0.07651 | 0.06162 | The bright underside misses. The hanging beads have angular outlines and some gaps remain. |

**What changed.** Only these three module hashes changed. The [material and geometry changes](optics.md#thin-fittings-and-curved-glazing) restore broad glass normals on curved panes, redirect the inner reflection toward the opening of a hollow vessel and preserve small tapered fittings. The vase traded slightly more base-color error (0.05763 to 0.05844) for lower error in all six lighting views. The dim side of the car and the earlier Mosquito in Amber fix have very little margin.

**Other viewing angles.** A separate [64-sample diagnostic](measurements/visual-fittings-angles-windows.json) checks three more orientations at both intensities. Mean color error changed from 0.05205 to 0.05124 on the car, from 0.06361 to 0.06330 on the vase and from 0.05221 to 0.05180 on the lamp. Three of the six extra vase measurements worsened, including a dim view from below (0.05708 to 0.05940). No additional view crossed from pass to fail. Run this comparison with the previous and current screen folders and a fresh destination.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/lighting_angles.py -- .local/previous .local/visual .local/angles khronos-carconcept khronos-glassvaseflowers khronos-stainedglasslamp
```

**The reference also changes with ray depth.** Two bounces leave much of the hollow vase black. At twelve, the flower stems are visible through both walls. At 256 samples the worst source-to-source change is 0.13506 for the vase, 0.00054 for the car and 0.01257 for the lamp. In the previous vessel experiment, the worst twelve-bounce module error improved from [0.17553](measurements/visual-depth-before-windows.json) to [0.12204](measurements/visual-depth-windows.json). The earlier module still obscured the stems. This diagnostic is excluded from release scoring. Reproduce it from the screened directory with a fresh destination.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/lighting_depth.py -- .local/visual .local/depth khronos-glassvaseflowers khronos-carconcept khronos-stainedglasslamp
```

**Seven of eight close-ups pass.** All four drill regions passed, though the rear motor label is still blurred. The lamp passes three close-ups. The hanging beads and supports remain visibly different from the source, particularly from below. These checks use Blender reconstructions of the emitted modules. Test legibility, reflection and transparency in the target Roblox scene before shipping.

| Lamp region | [Previous color error](measurements/visual-interfaces-details-windows.json) | [Current color error](measurements/visual-fittings-details-windows.json) | Current edge F1 | Result |
|---|---:|---:|---:|---|
| Foot engraving | 0.05475 | 0.05471 | 0.638 | Pass |
| Upper lattice | 0.05456 | 0.05456 | 0.766 | Pass |
| Glass pattern | 0.05983 | 0.05981 | 0.730 | Pass |
| Pendants | 0.14354 | 0.13558 | 0.503 | Fail. Overlap is 0.809. |

The lamp uses 5,953 triangles, nine mesh parts and 1,310,720 decoded texture bytes. Pendant edges now pass the 0.50 check, up from 0.477. Color and overlap still miss their limits. The [source-only layer comparisons](optics.md#isolate-losses-from-material-conversion) show why the pendant color can change even when no geometry is removed.

**Sampling controls.** In the previous [GPU reruns](measurements/visual-reflections-noise-windows.json), the worst source-only difference between 16 and 256 samples was 0.05701 on the car, 0.05518 on the vase and 0.05004 on the lamp. The same-seed GPU repeat failed exact reproduction on the vase by 0.00000018 in color error. The [CPU controls](measurements/visual-reflections-noise-cpu-windows.json) repeated all 18 same-seed source views exactly. At 256 samples the current modules still miss one car view, three vase views and one lamp view.

Earlier [GPU](measurements/visual-noise-windows.json) and [CPU](measurements/visual-noise-cpu-windows.json) controls used the [previous screen](measurements/visual-repairs-windows.json). Changing only the seed caused the source itself to exceed 0.06 in at least one view of each of these four models at 16 samples. Same-seed repeats were exact on CPU and differed by less than 0.00000025 in mean color error on GPU. See [noise diagnostics](quality-search.md#diagnose-noisy-lighting).

Reproduce after fetching the [edge and production assets](edge-sources.md). Run from a fresh output directory. Full CI guards all five repaired first choices, the seven passing close-ups, the pendant edge score and each passing lighting coverage and color check, even on models that still fail another view. The final command below also fails on known misses. Run it without `--require-all` to check only for regressions.

```sh
python scripts/edge_suite.py target/release/brc .local/visual --automatic --production
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/edge_render.py -- .local/visual .local/details --size 768 --samples 48 --only ph-drill-press-01 khronos-stainedglasslamp
python scripts/check_visual_release.py .local/visual/report.json --details .local/details --require-all
```

### Cost of the archived repairs

The changes recovered detail on small fittings and a dim view through the car's windows. The earlier lamp uses one fewer part. With a hard limit of eight parts the final build also selects the eight-part geometry. Tests at nine and 24 parts both selected the improved nine-part version.

Four alternating rounds of the [Windows comparison](measurements/visual-fittings-costs-windows.json) measured 240 fresh CLI conversions. Each output matched the screened module and packet byte for byte. The previous compiler was built from `5139f8f`. The two executable hashes appear in the report.

| Across 30 assets | Previous | Final |
|---|---:|---:|
| Median full run | 21.480 s | 21.388 s |
| Full run range | 20.05–22.40 s | 20.48–22.49 s |
| Peak compiler working set | 152.57 MiB | 152.56 MiB |
| Triangles | 173,412 | 173,382 |
| Mesh parts | 99 | 100 |
| Decoded RGBA bytes | 30,933,016 | 30,933,016 |
| Packet bytes | 50,984,405 | 50,978,022 |
| Module bytes | 52,513,870 | 52,507,487 |

| Changed module | Median ms | Peak compiler MiB | Triangles | Parts | Packet byte change |
|---|---:|---:|---:|---:|---:|
| Car Concept | 969.16 → 974.37 | 53.93 → 53.98 | 5631 | 22 | +3,308 |
| Glass Vase Flowers | 250.03 → 245.23 | 37.07 → 36.82 | 5997 | 4 | 0 |
| Stained Glass Lamp | 786.29 → 784.39 | 93.62 → 93.61 | 5983 → 5953 | 8 → 9 | -9,691 |

Timing includes process launch, source loading, optimization, module output, exit and decoding the JSON reply. Each process used a fresh directory. The operating system's file cache was left alone. Source checks, packet validation and cleanup ran outside the clock. Each build won two rounds. Each also had the faster median on 15 of the 30 assets. Treat generation time and compiler memory as tied. No Studio frame rate or device memory was measured.

Full-run times sum per-model timings within each round. Peak RAM is the largest single-process working set in each round. Both figures use the median across rounds. The other full-set rows sum the selected modules. Per-model timing and RAM are medians across the four trials.

To repeat, build both versions in release mode, run the production screen once with each against the same source paths, then run the paired comparison. Each screen folder must contain its original `lights.json`.

```sh
python scripts/bench_visual_pair.py .local/previous-brc .local/previous target/release/brc .local/visual .local/pair.json --rounds 4
```

The separate mobile control set also passed 600 of 600 fits on both builds. Its 200 models at three budgets produced identical modules and passed 3,000 silhouette checks per build. The cost report includes an aggregate SHA-256 over each sorted, compact JSON map of case IDs to module hashes. Reproduce with `python scripts/mobile_suite.py target/release/brc .local/mobile-control.json --automatic` for each compiler, using fresh output names.

### Earlier visual comparisons

The [release checker](../scripts/check_visual_release.py) uses the [original close-ups](measurements/visual-details-windows.json) and [reflection screen](measurements/visual-reflections-windows.json) as regression controls. The [panel screen](measurements/visual-panels-windows.json) exercises the lost dim vase view in the [negative tests](../scripts/test_quality_fit.py). The archived strict verdict comes from the [fittings screen](measurements/visual-fittings-windows.json).

| Experiment | Archived reports |
|---|---|
| Hollow glass | Ray depth [before](measurements/visual-depth-before-windows.json) and [after](measurements/visual-depth-windows.json) the vessel change |
| Patterned panels | [Lighting screen](measurements/visual-panels-windows.json) |
| Reflections | Noise controls on [GPU](measurements/visual-reflections-noise-windows.json) and [CPU](measurements/visual-reflections-noise-cpu-windows.json) |
| Glass interfaces | [Lighting screen](measurements/visual-interfaces-windows.json) · [Close-ups](measurements/visual-interfaces-details-windows.json) · [Material layers](measurements/visual-interfaces-layers-windows.json) |

## Earlier Windows alpha candidate

[Measurements and module hashes](measurements/windows-alpha.json) cover the nine stress props with the same four budgets as the earlier rehearsal. All nine passed the five independent shape and base-color views. Of 54 lighting views, 51 passed. The lamp cleared the three dim views and missed all three bright views. Its worst color error fell from 0.08764 to 0.08236, still above 0.06. The bright underside view worsened slightly.

The drill passed all four pinned local checks. Edge recall on the side lettering improved from 3.9% to 94.0% at 1 MiB of decoded textures. This measures contrast, not transcription accuracy. All four lamp regions still fail, including the engraving at roughly 10.5% edge recall. Keep the lamp as a failed example.

All nine frozen static modules mounted twice in Windows desktop Studio. Every measured orbit met the 33.33 ms p95 budget. This was a smoke test with concurrent build activity. Reproduce the visual checks with the [edge suite](edge-sources.md) using `--adaptive --bake-normals --require-all` and the [pinned close-up policy](detail-scoring.md). Both commands should report quality misses with exit 1.

## Earlier Windows rehearsal

[Measurements and module hashes](measurements/release-checks-windows.json) cover one Windows build and two Studio simulations. The [nine-prop suite](edge-sources.md) ran with `--adaptive --bake-normals` at 6,000 triangles, 24 parts, 1,310,720 decoded texture bytes and 3,200,000 packet bytes per model. The change from the historical adaptive control includes both glass handling and normal transfer.

- All nine modules passed the five independent shape and base-color views. Eight passed every lighting view. The lamp missed four of six lighting views. The [three-way search](quality-search.md) selected the baked helmet and returned no winner for the lamp.
- Six of eight [local checks](detail-scoring.md) missed at least one threshold. The drill's side plate passed while the lettering inside it retained only 3.9% of the reference edge contrast. The lamp foot retained 10.5%. Preserve separate decals or dedicated material space for hero details until these cases improve.
- Both Studio presets mounted all nine props twice and passed the 30 fps frame budget during the orbit. The highest per-prop p95 was 17.62 ms on the Galaxy A06 preset and 18.07 ms on the iPhone 17 Pro preset. First mount took 2.22–2.26 seconds for the brass lantern, always first in the run. Rotate order to isolate initialization before attributing the stall to the model. The frame budget excludes mounting.
- The [phone probe](phone-probe.md) ran in desktop Studio on Windows. The physical-device and sustained-load checks remain open.

## Scene bundle v1 validation

Local Windows run on 2026-12-13. Base `b215b19`, compiler candidate `3b405b64e42525d11bd0fcf4df36bf22545e0fde`. The [scene guide](scenes.md) covers setup, commands and scope.

### Gates

- The [local Rust checks](../CONTRIBUTING.md#local-checks) (18 tests), [worker](../scripts/test_worker.py) and [scene](../scripts/test_scene.py) tests passed. A shifted color reference returned exit 1 with unchanged packet identity and the largest error on woven cloth. A modified stage atlas failed integrity verification.
- All 166 frames across 37 cases passed against unchanged baselines. Uncached [CPU preview](preview-benchmarks.md) (`v1-preview`) took 825 ms. Replaying recorded [Studio captures](studio.md) (`v1-replay`) took 3,780 ms.
- The unlit, single-camera comparison passed on 60 development (`dev7`, `calib8`) and 609 private (`blind7`, `holdout05`) GLBs with Blender 4.5.17 and Cycles HIP. Worst private IoU was 0.97231 and worst normalized color error was 0.01949. Rust compilation, packaging, preview, scoring and file checks took 23.844 s after Blender generation. Repeated private runs guided camera sampling, transparency, backface handling and framing. Treat this set as regression coverage. Use fresh inputs for a blind test.
- All 17 distinct local Khronos GLBs from the complex, library and rigs folders produced bundles without an independent lit-image gate. ToyCar went from 108,936 to 17,996 triangles. The sofa went from 46,492 to 17,865, 9,069 and 6,577 triangles. Repeat sofa imports matched packet digests. The last import took 6.163 s including Blender.

### Studio evidence

A fresh managed local Edit session for each scene used Studio 0.750.0.7502041. The adapter saved the first pose in each run's `captures/model` folder, with hashes in `captures/verified.json`. No capture reuse, publication or playtest. The operator closed each owned session.

- `runs/sofa06` verified six material parts with editable normal maps and mounting at level 3. Repeated UVs use a separate bake layer. The Studio capture shows the upholstery, wooden frame and trim. Fine patterns are visibly softer at 512 pixels.
- `runs/probe-5269a798` verified playback, seek, level 3 and a change from 1 to 32 live emitter samples. The separate `mid.jpg` shows the procedural checker cloth deforming around a translucent collider at 0.65 s. The triangle target was 1,000. The compiler reported 1,005 with a budget warning.
- `runs/probe-5269a798-rig` verified the Fox Walk action. A seek to 0.125 s between exported frames 2 and 4 moved the head joint by 0.047 studs. Heartbeat advanced playback, and stop returned the updated time.

Native skinning, live cloth physics, arbitrary shader parity, game integration, mobile memory limits and sustained playback throughput remain unverified.
