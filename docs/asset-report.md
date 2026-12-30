# Read an optimize report

Run `brc optimize prop.glb --json` and open the HTML file named by `result.asset_report` relative to the project directory. Without `--json`, look for `asset_report` in the printed result. A single-file build creates it automatically, including with `--brief`. Windows users can open it in a browser directly from Explorer. No web server, Python installation or internet connection is needed. The report includes local paths, diagnostics and images. Review these before sharing it.

## Compare views

Choose a camera in **Before and after** or select its row under **Measured views**. Use **Overlay** to align the images and move the divider with the slider or arrow keys. Select **Overlay** again to restore the side-by-side view. The pixel dimensions describe the original images. The browser may scale them to fit the window.

- The lit view compares the compiler control or supplied reference with the fitted scene before encoding. A control can share import errors with the fit.
- With `--multi-angle`, the additional cameras compare opaque base color and silhouette against the decoded source GLB. The direction in brackets includes any edge-on fallback. A failed view can stop later checks. Missing views stay unconfirmed.
- Higher silhouette overlap (IoU) and lower color error are better. The report identifies the lowest overlap and highest color error separately. Lit and opaque views measure different aspects of the asset. Scores are rounded for display. Open **Original optimize response** for full precision and the other trials.
- A draft built with `--fast` has no visual comparison. Missing pixels never stand in for a visual check.

## Interpret the result

**Fit passed** means the requested compiler checks passed. Read the warnings, [verify the selected file](fit-glb.md) and check it in Studio. Inspect lettering, small fittings, glass, the rear and the underside. The report cannot establish the appearance of an imported GLB, the decoded module or the running game.

**No fit** means there is no deliverable. The report follows the candidate cited in the diagnosis, or the sole recovery check if there is no diagnosis. Otherwise it shows the first visually scored rejection, the first measured trial or the first rejection, in that order. Candidate indices start at zero and match the original JSON. If the cited trial lacks scores or matching images, the report says so. Keep every cap and the same scoring method when retrying. A recovery probe never becomes a selected file.

**Exit 2** keeps the original error without generating a report. Plans, directory builds, JSON requests on stdin, JSON Lines and MCP requests also skip report generation. If the HTML file cannot be saved, BRC keeps the original build result and writes a warning to stderr.

The HTML file lives in a separate directory under `runs`. The report embeds the optimizer response before the report path was added. It uses the pixels already scored, so it adds no trials or renders. Keep the report with your evidence if you clean up rejected manifests.

## Compare two GLB files

Run this check on the **actual file you plan to import**. Start with a scored fit and use its `result.selected.glb` and `glb_sha256` in the next two commands. Replace the example path and digest with those values.

```sh
brc optimize prop.glb --format glb --json
brc verify runs/fit-example/Scene.glb --sha256 DIGEST --json
brc compare prop.glb runs/fit-example/Scene.glb --out review-01 --json
```

Choose a new directory each time. Open `review-01/index.html` directly, even offline. The HTML embeds all 15 images, paths, hashes and measurements. Choose a view, drag the wipe or focus it and use the arrow keys. Switch to **Heatmap** for missing pixels in red, additions in cyan and color or depth changes in gold. Double-click to zoom, or select a ranked difference or named region to zoom both images together. Check the rear and underside even when the front passes.

The CLI returns `exit` and `result` with `--json`. The directory's `report.json` contains that same result object. Check `source.sha256`, `output.sha256`, `gate_passed` and `failed_checks`. A view name in the failure list points to its `views[]` entry. Read `failed_checks`, `missing_pixels`, `added_pixels`, `depth_changed_pixels`, `hotspots` and `regions` there.

`missing_maps` lists a map type only when all its bindings disappear from the output, even if a constant factor replaces the texture. To spot a drop from two bindings to one, compare the counts in `source.textures` and `output.textures`.

- **Exit 0** means all five views, requested regions and file-level checks passed.
- **Exit 1** preserves both reports and all five views. No overlap, loss of all varying base-color textures or output extending over 5% of the source diagonal beyond its bounds always fails. The extent check catches additions outside the cameras.
- **Exit 2** means the command could not complete, for example because of a broken texture, blank source view, invalid region or reused directory. Read `error` and disregard partial output.

### Check a small feature

Use the pixel readout on the source image to pick a tight crop around lettering, a face or a small fitting. Coordinates are `X,Y,WIDTH,HEIGHT` from the top left at the original 512 × 512 resolution. Supply up to 32 `--region VIEW:NAME:X,Y,W,H` options. Choose coordinates for your own model and check the recorded direction, especially for flat assets.

```sh
brc compare prop.glb runs/fit-example/Scene.glb --out review-02 --region front:label:214,185,48,22 --min-edge-f1 0.5 --min-iou 0.95 --max-color 0.06 --max-detail 0.15 --json
```

All limits are inclusive fractions in [0, 1]. Set them before reviewing a candidate. The first three measurements below are on by default.

| Measurement | Default | Scope |
| --- | --- | --- |
| `iou` | ≥ 0.95 | Intersection over union of coverage, including black surfaces, for each view and region |
| `color` | ≤ 0.06 | Mean absolute sRGB channel difference divided by 255 over shared pixels in each view and region |
| `detail` | ≤ 0.15 | Worst 16 × 16 window in each view, sampled every eight pixels, including sparse boundaries |
| `edge_f1` | Optional | Contrast retained in each named region. A required check needs measurable source contrast |

The local error averages all 256 pixels in the window. An added or lost pixel costs 1. Shared pixels use the larger of color error and depth error. Depth error rises linearly from 0 to 1 between 0.5% and 5% of the source diagonal. The three highest non-overlapping windows with positive error are listed for inspection. Named regions use horizontal and vertical differences in coverage and RGB. Each RGB difference loses three levels as a noise allowance. Twice the matching contrast of the same sign divided by total contrast gives edge F1. Flat source regions have a null score. These measurements can flag a changed glyph but cannot establish readability.

### What the CPU check covers

Both files are decoded from disk. BRC centers every orthographic camera on the source world bounds, scales the source diagonal to 90% of the frame and leaves the output in the same coordinates. The five directions toward the camera are front [0,0,1], right [1,0,0], top [0,1,0], rear [−1,1,−1] and underside [1,−2,1]. Only an edge-on or back-facing source can trigger a preset alternate direction. Each view records the direction used. The renderer honors winding, mirrored instances, double-sided materials, vertex colors and base-color texture transforms. It uses unlit base color with fixed exposure, linear interpolation and sRGB display. It decodes referenced normal, metallic-roughness and occlusion maps but does not shade with them.

Use trusted binary glTF 2.0 files with one reachable static scene, dense triangle geometry, core opaque non-emissive materials and embedded PNG or JPEG maps with repeat wrapping. Only `KHR_texture_transform` is supported. External images, cameras, skinning, animation, morphs and compressed geometry are outside this check. Each file is limited to 256 MiB with 8 MiB of JSON, 4,096 nodes, depth 64, 256 meshes and primitive instances, one million expanded vertices and one million triangles. Texture limits are 2,048 image declarations, 4,096 pixels per side, 256 MiB of encoded work and 96 MiB of decoded RGB per file. Each raster pass allows 268,435,456 triangle bounding-box pixel visits.

This is a separate CPU review. Retain the fit and verification results. Hidden surfaces, subpixel marks and changes in material response may escape detection. Check lighting and reflections separately. Only Studio captures demonstrate Roblox rendering.

## Read the costs

Each resource shows the measured value against its cap. With automatic detail selection the triangle limit can be smaller at the current step. An earlier failure may leave later costs unmeasured.

**Files on disk** gives the byte lengths of the input file and any selected output. External source dependencies are separate. The packet cap applies to serialized scene data, including an equivalent packet for GLB export. The module wrapper adds file bytes. Decoded texture bytes count RGBA maps. Measure actual memory, GPU overhead and performance on the target device.
