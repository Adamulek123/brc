# Check labels, engravings and attachments

The drill's side plate kept its outline, but most of the contrast inside the label disappeared. A 34 × 81 crop around the plate passed. A tighter 22 × 32 crop around the lettering exposed the loss. Specify separate regions for a part and the feature that makes it useful.

## Try the pinned comparison

From the checkout, with Python 3.11+, Pillow and NumPy installed, run the following command. It reads four checked-in PNGs and writes one JSON response to stdout. It needs no downloads, compiler or Blender.

```sh
python scripts/detail_review.py docs/edge --edges --regions docs/edge/detail-regions.json --json
```

**Expected exit 1.** Six of eight regions miss at least one requested limit. The [example policy](edge/detail-regions.json) requires overlap ≥ 0.95, visible color error ≤ 0.06 and edge F1 ≥ 0.50. The last threshold is an optional diagnostic choice for these views. The compiler's existing fit, lighting and plate checks are unchanged.

| Region | Overlap | RGB error | Edge recall | Edge F1 | Misses |
|---|---:|---:|---:|---:|---|
| Drill front plate | 1.000 | 0.025 | 0.268 | 0.386 | Edges |
| Drill side plate | 0.998 | 0.023 | 0.474 | 0.534 | None |
| Drill side lettering | 1.000 | 0.022 | 0.039 | 0.073 | Edges |
| Drill table slots | 0.995 | 0.015 | 0.759 | 0.768 | None |
| Lamp foot engraving | 0.994 | 0.163 | 0.105 | 0.154 | Color, edges |
| Lamp lattice | 1.000 | 0.117 | 0.589 | 0.557 | Color |
| Lamp pendants | 0.725 | 0.149 | 0.413 | 0.466 | Overlap, color, edges |
| Lamp glass pattern | 0.999 | 0.078 | 0.722 | 0.701 | Color |

[Full measurements](measurements/local-detail.json) · [Drill source](edge/ph-drill-press-01-source.png) · [Drill module](edge/ph-drill-press-01-module.png) · [Lamp source](edge/khronos-stainedglasslamp-source.png) · [Lamp module](edge/optics-module.png)

The [manifest](edge/data.json) records the source, module and PNG digests for the [backlit glass build](optics.md). These are Blender 4.5.17 Cycles reconstructions at 768px and 48 samples, viewed at pitch 18° and yaw −32°. Both objects were simplified, retextured and rendered. [Drill Press](https://polyhaven.com/a/drill_press_01) by Viktor, Poly Haven, [CC0](https://creativecommons.org/publicdomain/zero/1.0/). [StainedGlassLamp](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/6927e3f720516e33929f0361d564a2c075f4b3d2/Models/StainedGlassLamp) by Eric Chadwick © Wayfair 2021, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

## Check another candidate

1. [Render the pair](quality-search.md#check-a-critical-region). Keep the source, camera, scale, lighting, samples and exposure fixed. Inspect a second angle with its own regions. The renderer records `png_sha256` for both images in `data.json`. If an older run lacks these digests, render a fresh pair before review.
2. Run `python scripts/detail_review.py .local/front --edges --json`. In `result.cases`, inspect `worst_detail`, `worst_color` and `worst_coverage`. Sliding windows overlap by half a width and require at least 25% coverage. The weakest automatic window can land on a seam or a reflection. Pick critical features from the original render before testing versions.
3. Use the existing [named region format](quality-search.md#check-a-critical-region). Add `"min_edge_f1": 0.5` inside each region that needs a contrast check. Set thresholds using controls at your target resolution. Keep `xywh` in original pixels from the top left. For repeated runs, pin `source_png` and the optional `view` fields shown in the example policy. The latter verify the GLB digest, pitch, yaw and sample count from the run manifest.
4. Run `python scripts/detail_review.py .local/front --regions regions.json --reference-dir approved --json` with the approved `NAME-source.png` in that directory. Omit `--reference-dir` to use the run's source render. Omit `--edges` for faster checks on named features only. A region with `min_edge_f1` always gets measured.

Read `result.cases[case].regions[feature].failed_checks` for the failing metrics. Exit 0 means the requested checks completed and any supplied limits passed. Without a region policy, the command only ranks defects. Exit 1 preserves all measured misses. Exit 2 reports invalid evidence or policy, including a reference with no measurable contrast for a required edge check. To keep a file, supply a fresh report path after the input directory.

## What the numbers mean

The scorer compares signed changes in each RGB channel between adjacent pixels along both axes. It composites against black and white to include light and dark silhouettes, smooths perpendicular to each change with weights 1, 2, 1 divided by 4, and subtracts a noise floor of 3/255 from the absolute differences, down to zero. At each matching position, channel, direction and polarity, the smaller contrast counts as retained.

- **Recall** divides retained contrast by the source total. Blur and missing strokes reduce it.
- **Precision** divides retained contrast by the module total. Extra seams and invented edges reduce it.
- **F1** divides twice the retained contrast by the combined total. Identical edges score 1. Removing all source edges scores 0. A featureless reference has no score.

These are image measurements. Camera shifts, sampling noise, lighting, texture changes and geometry can all affect them. They cannot establish that a glyph is readable or identify the cause of the loss. Inspect the marked area and check the actual client before relying on a sign or instruction plate.
