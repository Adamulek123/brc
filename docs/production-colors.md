# Independent material checks on production scenes

Use this check to catch color and UV errors shared by a compiler's control and its reduced module. It reads a trusted, self-contained, static GLB through Blender 4.5 and reads the selected module directly. It does not need a compiler executable, its reference images or a running Studio.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/production_colors.py -- jobs.json colors.json --images review
```

Pass the same nonempty job array as [the independent silhouette check](production-views.md), with an `id`, absolute `source` and absolute `module` per job. Supply `source_sha256`, `module_sha256` and optionally `packet_sha256` to check against trusted expectations. The embedded packet hash is always checked. Group jobs by source so successive budgets can share one source rendering. Keep inputs immutable throughout a run. Use fresh destinations. Omit `--images review` for JSON alone.

Read the output array in request order. Exit zero means the report was written. Every accepted row needs `passed: true`, five `colors` and five `ious`. A malformed module, unsupported input or digest mismatch yields `passed: false`, an `error` and empty score arrays. The optional images are numbered by zero-based job index and one-based view index. Each PNG shows the original, the module, and their absolute RGB difference amplified fourfold.

## Measurements

- Five orthographic views use [the mobile cameras](mobile-views.md), including the source-only replacement rule for an exactly edge-on surface. The source alone determines framing. The module retains its packed position, scale and UVs at its finest level.
- The source reader follows Blender's imported Principled base color, including constant factors, repeating sRGB byte images, affine UV transforms and nearest or bilinear sampling. The module reader uses the packed RGBA `ColorMap` and clamped bilinear sampling. Both filters operate on linear-light texels. Unsupported node layouts are errors.
- An independent CPU depth buffer selects the closest two-sided triangle at each pixel center on a 512 × 512 grid. Every view requires at least **0.95** silhouette intersection over union and at most **0.06** mean absolute error across the three normalized sRGB channels on pixels covered by both surfaces. A view with no overlap gets color error 1. Pixel-edge tie handling may differ from the separate scanline silhouette check. Keep both checks and the compiler's existing visual and resource gates.
- `scope` is `opaque_base_color`. The check deliberately treats glass and cutouts as opaque. `flags` lists declared material extensions, occlusion, emission and alpha concerns. The source's raw base color is compared with the delivered color map, so darkening from baked AO or color changes from emission approximations can register as errors. No light transport, physical surface response, antialiasing, mip selection, transparency, animation or Roblox device behavior is measured. Thin details and occluded changes can escape detection.

## Controls

Run `python -B scripts/test_production_colors.py` with Blender on PATH or `BLENDER` set to its executable. The test synthesizes a tiny textured GLB and a matching packed module independently of the compiler. It verifies tint, a texture transform, vertical orientation, repeated results and optional review images. It also checks that color replacement and UV changes fail while coverage stays unchanged, that deleting a triangle fails coverage, and that mismatched hashes produce errors. No download is needed.
