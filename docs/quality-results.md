# Mobile fit review

The [backlit glass follow-up](optics.md) improved the lamp's worst lighting error from 0.09350 to 0.08797. The other eight modules stayed byte-identical. The table below preserves the earlier build.

**Eight of nine static GLBs passed all independent whole-view checks.** All nine fit 6,000 triangles, 24 mesh parts, 1,310,720 bytes of decoded RGBA textures and 3,200,000 packet bytes. Every texture was at most 256 × 256. The same [nine cases](edge-sources.md) previously had five passes. These are development cases, so the results measure regression coverage on known models.

[Machine-readable results](measurements/edge-adaptive-windows.json) · [Earlier build](measurements/edge-windows.json) · [Use the quality search](quality-search.md)

The separate [200-model regression corpus](mobile-sources.md) passed 600 default fits across compact, tight and standard budgets, including all 3,000 Blender silhouette comparisons. Reproduce with `python scripts/mobile_suite.py target/release/brc .local/mobile-check.json --ready-worker` after fetching those sources. That suite checks the ordinary path and does not establish lit material fidelity.

## Details that matter

| Original GLB | Adaptive module |
|---|---|
| ![Drill with two instruction plates](edge/ph-drill-press-01-source.png) | ![Reduced drill with a complete side plate and blurred text](edge/ph-drill-press-01-module.png) |
| ![Original lamp with ornate metalwork](edge/khronos-stainedglasslamp-source.png) | ![Colored glass, angular beads and simplified base](edge/khronos-stainedglasslamp-module.png) |

Both columns use the same camera and lights in Blender 4.5.17, Cycles, 768px and 48 samples. The right column reconstructs the delivered module. These illustrations are separate from the scored lighting views and the Studio runtime checks.

- **Drill press.** One corner collapsed into the casing. Keeping the two plate surfaces and nearby support geometry reduced [side-plate error](measurements/drill-plates.json) from 0.0628 to 0.0229. The front plate scored 0.0247. The lettering remains blurry. Ship an additional readable label if players need the instructions.
- **Stained-glass lamp.** The colored shade and hanging beads survive. The base loses ornamentation and the underside has the largest lighting discrepancy. Four of six lighting views miss the color limit. The quality search returns exit 1 and selects neither candidate.
- **Other assets.** Adaptive UV allocation separated circuit board details, protected supports improved wheelchair spokes, and baking varying vertex colors enabled the brass lantern. Check labels, spokes and seams at intended display size even after a pass.

[Drill Press](https://polyhaven.com/a/drill_press_01) by Viktor, Poly Haven, [CC0](https://creativecommons.org/publicdomain/zero/1.0/). [StainedGlassLamp](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/6927e3f720516e33929f0361d564a2c075f4b3d2/Models/StainedGlassLamp) by Eric Chadwick © Wayfair 2021, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Both assets were rendered, simplified and retextured for this comparison.

## Independent scores

Each of five geometry and opaque color views and six straight-alpha lighting views requires overlap ≥ 0.95 and RGB error ≤ 0.06. The table gives the worst measurement for each metric, which can occur at different angles. Scoring uses separate renders of the source and module. The compiler never receives the reference images.

| Model | Triangles in → out | Min. overlap | Base error | Lit error | Lit passes |
|---|---:|---:|---:|---:|---:|
| Brass lantern | 12,742 → 5,530 | 0.99058 | 0.02836 | 0.03936 | 6/6 |
| Circuit board | 14,430 → 5,992 | 0.98935 | 0.05677 | 0.03744 | 6/6 |
| Film projector | 32,697 → 5,862 | 0.98107 | 0.02337 | 0.03934 | 6/6 |
| Extinguisher | 9,913 → 5,994 | 0.99961 | 0.03000 | 0.02133 | 6/6 |
| Suitcase | 16,474 → 5,978 | 0.99083 | 0.01891 | 0.04027 | 6/6 |
| Wheelchair | 40,252 → 5,970 | 0.96247 | 0.01784 | 0.05776 | 6/6 |
| Flight helmet | 94,722 → 5,993 | 0.98048 | 0.04587 | 0.05449 | 6/6 |
| Stained-glass lamp | 35,132 → 5,936 | 0.95036 | 0.05942 | 0.09350 | 2/6 |
| Drill press | 58,526 → 5,978 | 0.97902 | 0.01775 | 0.02998 | 6/6 |

[Noise controls](measurements/edge-lighting-noise.json) repeated the lamp source with identical and independent seeds. With identical seeds the error was zero. At 16 samples the worst independent repeat exceeded 0.06 in all three trials. At 256 samples it fell to about 0.019 while the module still measured 0.0804. The remaining discrepancy exceeds the limit even at higher sampling quality. These diagnostics leave the 16-sample verdict unchanged.

## Studio Play

All nine final modules mounted twice with `freezeStatic = true` on both phone presets. The probe cleared the first instance, checked that the second retained its static meshes, then measured 120 frames after 30 warmup frames per model. The worst per-model p95 was 18.24 ms on both presets, below 33.33 ms. The first mount in sorted order took 1.72 s on the Galaxy preset and 1.57 s on the iPhone preset. It includes shared startup costs. The other mounts took up to 301 ms and 282 ms respectively.

The default editable mode failed to allocate the lamp on both presets, including an isolated Galaxy run. The [Play results](measurements/edge-play-windows.json) preserve that control separately. Only the drill changed between the editable control and final static run. Use [static content](runtime.md) for these props when editable memory is tight. The static path still needs editable image allocations.

Windows Studio 0.751.0.7511587, local Play, landscape, Realistic lighting, device graphics and no memory simulation. The Galaxy A06 used quality 1 with a 705 × 338 client viewport. The iPhone 17 Pro used quality 21 with a 750 × 381 viewport. Both ran on desktop hardware. This measures allocation and frame timing in Studio. Physical device memory, sustained performance and on-device visual fidelity remain untested.

## Reproduce

From the repository root, [fetch the pinned sources](edge-sources.md#repeat-the-full-review), install NumPy and Pillow, and put Blender 4.5 on PATH. Use a fresh directory for each run. Substitute the Windows executable path where appropriate.

```sh
cargo build --release --locked --bin brc
python scripts/edge_suite.py target/release/brc .local/edge-run --adaptive --require-all
```

The measured lamp miss makes this command return 1. The report and modules remain available for diagnosis.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/edge_render.py -- .local/edge-run .local/drill --samples 48 --only ph-drill-press-01
python scripts/detail_review.py .local/drill .local/plates.json --regions assets/edge/drill-plates.json --reference-dir docs/edge
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/lighting_noise.py -- .local/edge-run khronos-stainedglasslamp .local/noise
```

The plate check uses a pinned source PNG because camera metadata, render time and GPU rounding can change the bytes of a fresh source render. Use the same camera, resolution and sample count.

To check the actual module in a disposable local Studio client, use a unique run name. Omit `--freeze-static` to test the default editable mode separately. Both probes include visual failures for diagnosis.

```powershell
python scripts/edge_client.py .local/edge-run edge-static --freeze-static
$probe = & scripts/client-session.ps1 Start -Run edge-static
```

Use [the client runner](../scripts/relight_client.js) on the exact registered local place with the run name, lease ID and presets `samsung_galaxy_a06` and `iphone_17_pro`. Keep the window visible with no other benchmarks running. Stop that lease with `& scripts/client-session.ps1 Stop -RunId $probe.RunId` in a finally block.

Run `python scripts/edge_client.py .local/edge-run edge-static --score` to validate the two saved profiles. Exit 0 means the runtime checks passed. Read `visual_misses` separately. Exit 1 reports measured runtime failures and exit 2 indicates missing or invalid evidence.
