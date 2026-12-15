# Independent mobile silhouette check

Run this alongside the [mobile benchmark](mobile-benchmark.md) for trusted static GLBs. Keep the selected modules until the batch finishes. Resolve each `result.selected.module` relative to the fit process's working directory. Count refusals separately.

From the checkout, use Blender 4.5 with its bundled glTF importer and NumPy.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/mobile_views.py -- INPUT.json OUTPUT.json
```

Supply a JSON list with absolute paths. For example, replace the run directory below with the selected run.

```json
[
  {
    "id": "WaterBottle",
    "source": "C:/rouglike/blender-roblox-compiler/.local/library/glb/WaterBottle.glb",
    "module": "C:/rouglike/blender-roblox-compiler/.local/mobile/viewdev/runs/SELECTED/Scene.rbxmx"
  }
]
```

The output preserves input order and IDs. Each row has `ious` and `passed`. **All five IoUs must reach 0.95** before rounding. Invalid inputs such as a missing packet chunk, bad index or blank reference view yield `passed: false`, an empty score list and an `error` string. Check every row even when Blender exits successfully. An unreadable batch or failure to write results fails the command.

## What is measured

Blender imports each distinct consecutive original into an empty scene. World transforms apply before the fixed direct-GLB rotations of −28° about Z followed by −72° about X. The center of the original triangle bounds maps to the origin and the longest extent maps to 3.65 units. The selected module already stores positions in this coordinate system. The check never recenters or rescales the candidate to its own bounds.

The reader joins the module's numbered StringValue chunks, verifies the embedded SHA-256 and decodes each part's first pose and level 1 triangle indices. It reads signed little-endian XYZ values at 12-byte strides and divides by 16,383. It does not execute Luau or use the compiler's render, control mesh, scores or textures.

Both meshes use the same orthographic 7-unit square centered at the origin. A NumPy scanline rasterizer counts two-sided triangle coverage at 512 × 512 pixel centers. IoU is the number of pixels covered by both meshes divided by the number covered by either mesh. View order in module coordinates is X, Y, Z, (1, 1, 1), (−2, 1, 1).

If an original produces an empty mask, only a nondegenerate, edge-on source qualifies for a replacement. Every triangle must have absolute projected area at most one millionth of its area. Each view has a fixed oblique backup, in order (1, −2, 3), (3, 1, −2), (−2, 3, 1), (2, 1, 3), (1, 3, 2). The scorer selects and records all five `directions` before reading the module. Any other blank reference blocks comparison. A blank candidate always fails.

Missing geometry can escape detection when occluded in every view, smaller than a pixel or within the allowed silhouette error. This check provides no evidence about materials, alpha, normals, animation, Studio behavior or device performance. Keep the separate color and resource checks.

## Local control

With compiler base `2be6556`, Blender 4.5.17 and the mobile policy, WaterBottle at 3,000 triangles scored 0.99925, 0.99949, 0.99996, 0.99937 and 0.99979. For a negative control, keep only triangles whose mean packed Y is negative in a scratch copy, then rebuild the chunks and packet digest. The remaining 1,414 triangles scored 0.70008, 0.98026, 0.71453, 0.79386 and 0.77527. The Y view alone would have accepted this loss.
