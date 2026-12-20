# BRC release checklist

The first public alpha targets **Windows x64**. Continuous integration also tests the Linux x64 kit on Ubuntu 24.04. See the [startup investigation](mount-probe.md) for controlled desktop timings. Physical phone testing is deferred.

## Mobile visual reliability on Windows

**27 of 30 models passed on the first attempt. The strict release check remains red.** The [latest screen](measurements/visual-panels-windows.json) used Blender 4.5.17, Cycles HIP and the original mobile limits of 6,000 triangles, 24 mesh parts, 1,310,720 decoded map bytes and 3,200,000 packet bytes. All 150 silhouette views and 150 base-color views passed. Lighting improved from [168](measurements/visual-materials-windows.json) to 170 of 180 views. First-choice passes increased from [22](measurements/automatic-production-windows.json) to [26](measurements/visual-repairs-windows.json) and now 27.

The maximum permitted color error is 0.06 and minimum silhouette overlap is 0.95 in every view. The [256-sample diagnostic and three-strategy searches](measurements/visual-materials-diagnostics-windows.json) use separate reports. Higher sampling never changes a 16-sample verdict.

| Model | Previous worst lighting error | Current | At 256 samples | Observations |
|---|---:|---:|---:|---|
| Mosquito in Amber | 0.06544 | 0.05995 | 0.04945 | Pass with little margin. The shell still softens highlights and interior detail. |
| Car Concept | 0.09544 | 0.09235 | 0.06948 | Fail. Glass reveals too much of the interior and the painted roof has broad highlights. |
| Glass Vase Flowers | 0.11994 | 0.09700 | [0.08594](measurements/visual-vessels-diagnostics-windows.json) | Fail. Minimum lit overlap rose from 0.74113 to 0.95502. The low and overhead dim views pass. The foot stays too bright and the glass obscures stems. |
| Stained Glass Lamp | [0.08214](measurements/visual-vessels-windows.json) | 0.07766 | [0.06318](measurements/visual-panels-diagnostics-windows.json) | Fail. All three bright views miss at 16 samples. At 256 samples the bright underside view still fails. |

The adaptive path reserves more texture space for volumes with varying pigment and roughness. The car's lighting improved in all six views at a cost in worst base-color error from 0.04788 to 0.05202. The material model cannot reproduce true refraction.

The latest change affects only Glass Vase Flowers in this corpus. The module keeps the previous triangles and normals. The compiler detects a closed, round hollow vessel by checking the cavity and both walls along 24 directions at seven heights. It uses separate regions of the material's own atlas tile to shade the lip, inner wall, outer wall and foot. The result is independent of the camera. The worst base-color error is 0.05887 against a 0.06 limit. At 256 samples all three dim views pass, while all three bright views still fail.

**The reference also changes with ray depth.** Two bounces leave much of the hollow vase black. At twelve, the flower stems are visible through both walls. At 256 samples the worst source-to-source change is 0.13506 for the vase, 0.00054 for the car and 0.01257 for the lamp. The vase's worst twelve-bounce module error improved from [0.17553](measurements/visual-depth-before-windows.json) to [0.12204](measurements/visual-depth-windows.json). The new glass still obscures the stems. This diagnostic is excluded from release scoring. Reproduce it from the screened directory with a fresh destination.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/lighting_depth.py -- .local/visual .local/depth khronos-glassvaseflowers khronos-carconcept khronos-stainedglasslamp
```

**Seven of eight close-ups pass.** All four drill regions passed, though the rear motor label is still blurred. Three lamp regions recovered at the same limits. The glass pattern passes by only 0.00032. The hanging beads and supports remain visibly different from the source, particularly from below. These checks render the emitted module data in Blender. Test legibility, reflection and transparency in the target Roblox scene before shipping.

| Lamp region | [Previous color error](measurements/visual-materials-details-windows.json) | [Current color error](measurements/visual-panels-details-windows.json) | Current edge F1 | Result |
|---|---:|---:|---:|---|
| Foot engraving | 0.1622 | 0.0548 | 0.638 | Pass |
| Upper lattice region | 0.1078 | 0.0555 | 0.760 | Pass |
| Glass pattern | 0.0723 | 0.0597 | 0.726 | Pass |
| Pendants | 0.1445 | 0.1451 | 0.476 | Fail. Overlap fell from 0.766 to 0.764. |

The [panel comparison](optics.md#automatic-mobile-fit) uses 5,983 triangles, eight mesh parts and 1,310,720 decoded texture bytes. The lamp was the only automatic module whose bytes changed since the vessel run.

Earlier [GPU](measurements/visual-noise-windows.json) and [CPU](measurements/visual-noise-cpu-windows.json) controls used the [previous screen](measurements/visual-repairs-windows.json). Changing only the seed caused the source itself to exceed 0.06 in at least one view of each of these four models at 16 samples. Same-seed repeats were exact on CPU and differed by less than 0.00000025 in mean color error on GPU. See [noise diagnostics](quality-search.md#diagnose-noisy-lighting).

Reproduce after fetching the [edge and production assets](edge-sources.md). Run from a fresh output directory. Full CI guards all five repaired first choices, the seven passing close-ups and each passing lighting coverage and color check, even on models that still fail another view. The final command below also fails on known misses. Run it without `--require-all` to check only for regressions.

```sh
python scripts/edge_suite.py target/release/brc .local/visual --automatic --production
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/edge_render.py -- .local/visual .local/details --size 768 --samples 48 --only ph-drill-press-01 khronos-stainedglasslamp
python scripts/check_visual_release.py .local/visual/report.json --details .local/details --require-all
```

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

## First public alpha

Scope the first release to trusted static props, explicit resource limits, local verification and Roblox module generation. Treat adaptive glass and high-to-low normal transfer as experimental. A passing fit means the selected budgets and requested checks passed. It cannot certify readable lettering, exact refraction or successful allocation on a particular phone.

1. Review the clean snapshot before pushing anything. Check tracked files for secrets, machine paths, private references, unexpected large artifacts and third-party rights. Include [license](../LICENSE), [notices](../THIRD_PARTY_NOTICES.md) and a working [security contact](../SECURITY.md). Exclude work logs, private inputs, ignored builds and Studio captures. Obtain owner approval for the snapshot and visibility.
2. Run the [Windows and Linux workflow](../.github/workflows/ci.yml) from the exact candidate with the public asset benchmark enabled. Review both fresh installs, CLI and JSON requests, MCP discovery, error recovery and benchmark reports. Separately mount a module in a clean Studio place. Record failures alongside successful examples.
3. Reproduce [lighting and silhouette checks](quality-search.md) and [local detail checks](detail-scoring.md). Link failures in the release notes. Do not mark the optional render checks as fully passing while a reference misses its threshold.
4. Disclose that the alpha is unsigned. Create a version-matched tag only with owner approval. Check the Windows ZIP, published digest, installer, CPU label and example command against the [draft](distribution.md). Verify access from a clean account before announcing a public download.

## Before claiming mobile performance

Use an approved private experience with the required Roblox mesh and image permissions. Run the [phone probe](phone-probe.md) on a low-memory Android phone and an iPhone, with repeated cold and warmed sessions. Keep device, OS, graphics and thermal conditions with each result. Investigate allocation failures and frame spikes separately. Test the intended scene density and gameplay alongside the individual prop probe. Desktop Studio presets and Android emulators are useful rehearsals. Neither establishes a physical device's memory limit or sustained frame rate.
