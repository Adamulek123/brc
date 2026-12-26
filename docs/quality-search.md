# Quality checks for detailed mobile props

Use `fit` for fast iteration. Run independent checks before approving a prop whose small details matter. A passing global score can hide a missing label, spoke or perforation.

## Try adaptive fitting

```sh
brc fit model.glb --adaptive --coverage-control --triangles 6000 --parts 24 --texture-bytes 1310720 --packet-bytes 3200000 --brief --json
```

The same options work in a JSON Lines request.

```json
{"brief":true,"fit":{"input":"model.glb","adaptive":true,"coverage_control":true,"triangles":6000,"parts":24,"texture_bytes":1310720,"packet_bytes":3200000}}
```

Use a trusted static GLB. The adaptive option is unavailable for saved Blender scenes. Check the returned `adaptive` flag, `selected.actual`, `issue_counts` and the evidence directory. Keep the four limits fixed when comparing alternatives. The control is still a compiler render with a 512px atlas. It uses the adaptive treatment of transmitting surfaces and paired panels when requested. A fit never sees independent source renders during generation.

- `adaptive_atlas` allocates texture space by material contrast and reserves space for detailed panels. Two materials may share a tile after comparing all encoded channels. `directional_texture_strips` spends extra rows on narrow charts with strong vertical variation. Maps stay within 256px per side for the mobile candidate.
- `attachment_anchors` protects thin disconnected supports or redistributes triangles between repeated small fittings. Pixel coverage and readable labels still require inspection.
- Native vertex colors use linear RGB. Constant colors multiply the material factor. Varying colors bake through UVs or a bounded generated unwrap. Conflicting UV samples and unsupported varying opacity require preprocessing.
- For a solid with constant positive thickness, adaptive fitting estimates how much light survives two interfaces using the material's index of refraction. Thin sheets and varying thickness maps keep the existing transparency estimate. Straight alpha cannot bend rays or tint the background.
- When a backlit paired panel fits the featured layout, the compiler leaves indirect occlusion out of its shared atlas and reports `ignored_occlusion`. This frees texture space for trim and normal maps. The compiler estimates a scalar glow mask in linear color. The runtime still shares one tint for reflected and emitted light. Check both sides under different lighting levels, especially the [underside of a lamp](optics.md).

## Choose a verified candidate

The following Python helpers ship in the **source checkout**. Use Python 3.11 or later and Blender 4.5. Set `BLENDER` or pass `--blender PATH`. Replace the executable path with the installed binary if needed.

```sh
python scripts/quality_fit.py target/release/brc model.glb .local/quality/trial-01
```

Use a fresh output directory and a self-contained GLB with embedded images. Supply `--sha256` for a pinned source. Defaults match the four limits above. Each may be tightened. Keep the original file unchanged throughout.

The default search tests standard fitting, adaptive fitting and an adaptive candidate with high-to-low normal transfer. Use `--no-bake-normals` to skip the third trial. All strategies run with the same limits and coverage control. The helper verifies packet integrity, five independent geometry and opaque color views, then six straight-alpha Cycles views at three angles and two lighting levels. Every view needs IoU ≥ 0.95 and color error ≤ 0.06. The winner has the most headroom on its worst independent metric. Ties prefer a smaller packet, then the standard layout.

Within one search, Blender renders each distinct source and module once per Cycles view. Matching SHA-256 digests let trials share those images. Each trial retains its own PNG files and scores all six views. In `report.json`, `cycles.renders_from` identifies the trial that rendered each reused image set. A new search always starts with fresh renders.

Read the final JSON line. Exit 0 selects a module. Exit 1 leaves `selected` null and preserves the misses. Exit 2 indicates invalid input or incomplete evidence. Never take a candidate file from a failed trial as an approved module. See `report.json` for per-view results. These renders reconstruct the module in Blender. Test the actual client separately.

## Check a critical region

Adaptive fits may report `protected_label_tiles`. Up to two small, bright, low-chroma UV islands with high contrast in both directions get dedicated atlas space. This can improve instrument plates at the cost of fewer pixels for other surfaces. Check the neighboring trim as well as the lettering. On a featured panel layout, normal-mapped metal gets a larger share of spare trim space.

`coated_panel_proxy` reports an approximation for coated, backlit transmitting panels. The compiler adjusts roughness, reflected light and the existing glow mask without increasing coverage. Compare bright and dim views separately. A gain under dim lighting can coincide with a loss under bright lighting.

For lettering, grooves and engravings, enable [local edge checks](detail-scoring.md). The drill's side plate passes the original coverage and color gates while its lettering loses most of the source contrast.

Use `scripts/edge_render.py` from Blender to render a directory with matching `NAME.glb` and `NAME.rbxmx` files in the checkout. Choose a view that exposes the feature. Run a second view from behind or below.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/edge_render.py -- .local/pairs .local/front --size 768 --samples 48
python scripts/detail_review.py .local/front .local/review.json
```

Read the source PNG at native resolution. Copy its `source_png` hash from the review. Put one or more named regions in a policy file, with pixel coordinates from the top left. The four numbers give x, y, width and height. Choose the regions and limits before comparing candidates.

```json
{"prop":{"source_png":"REPLACE_WITH_EXACT_PNG_SHA256","regions":{"plate":{"xywh":[414,233,34,81],"min_iou":0.95,"max_color":0.06}}}}
```

```sh
python scripts/detail_review.py .local/front .local/gated.json --regions plates.json
```

Exit 1 rejects a region miss. A changed reference, blank region or invalid box is an error. This check is separate from the automatic search. Read the underlying pictures for text clarity and small missing features.

Blender can embed a render timestamp in PNG files. To use the exact same source bytes across rebuilds, keep the approved source renders as `NAME-source.png` in a separate directory and pass `--reference-dir PATH` with `--regions`. The reference digest in each policy is still required. Keep the camera, size, source and lighting fixed.

## Test static props in Studio

For static scenery under a tight editable memory budget, mount with `local handle = create("new", {freezeStatic = true})` in a protected call. Release with `handle("clear")`. See [runtime ownership](runtime.md) for mode sharing, image costs and dynamic mesh exceptions. Run the same load sequence in a disposable Play client and on target hardware. Geometry and texture counts alone cannot predict allocation success.

## Diagnose noisy lighting

To investigate a failure from the edge suite, rerender its original and verified module at higher sample counts and measure the original against itself with different seeds.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/lighting_noise.py -- .local/edge-run MODEL_ID .local/noise
```

The `source_16_vs_256` records compare the two source renders at the same seed for each camera and light level. They estimate sensitivity to sampling without changing the model. The diagnostics never overwrite the screening result. Large errors at 256 samples point to differences beyond ordinary sampling noise.

To investigate every automatic miss in a completed production run, replace `MODEL_ID` with `--misses` and use a fresh destination. The script checks source and module hashes against the run report, records the original verdict and writes a separate `summary.json`. It repeats the source at the original seed and three independent seeds, and compares source and module at 16 and 256 samples. A nonidentical same-seed control still fails the diagnostic after saving the results. Inspect `same_seed_exact` and `renders.16-source-7` before using small differences. Neither a noisy source nor a passing high-sample render clears a failed release view.

If GPU renders vary at the same seed, append the Cycles device override for a separate CPU control. Keep the two sets of measurements separate.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/lighting_noise.py -- .local/visual --misses .local/noise-cpu --cycles-device CPU
```
