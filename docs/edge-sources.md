# Mobile stress cases

The original results below are preserved for comparison. See the [adaptive results](quality-results.md) for all nine assets, including a successful vertex-color import of the lantern.

These six new [Poly Haven models](https://polyhaven.com/models) isolate problems that can disappear in a whole-frame score. They were chosen for their physical features before running the compiler. All six remain in the set, including the import failure. Keep this set separate from the [production benchmark](production-results.md).

## What survives a closer look?

**Three of six** new models cleared all the whole-frame checks. One failed import. We inspected both sides of each successful conversion from two directions at 768 pixels using the same camera and light rig within each pair. The source is the GLB and the right side is a Blender reconstruction of the fitted module. No Studio or device result is implied.

| Asset | Five shape and base color views | Six lighting views | What the images show |
|---|---|---|---|
| Circuit board | Fail · color error up to 0.13326 | 6/6 | Heatsink fins merge and the component markings disappear. |
| Film projector | Pass | 6/6 | The grille smears. Reels become angular and the lead kinks. |
| Fire extinguisher | Pass | 6/6 | The front label loses its small print. The red silhouette dominates the score. |
| Suitcase | Pass | 6/6 | Stickers, stitching and clasp edges soften. The handle still meets the shell. |
| Wheelchair | Pass | 5/6 | The rims become faceted. Spokes fade against a light background. The bright front view misses the 0.06 limit at 0.06284. |
| Brass lantern | Unsupported | — | The mesh uses varying vertex colors. The importer refuses it before scoring. |

[Independent measurements](measurements/edge-windows.json) include the six new assets and the three [showcase controls](showcase/README.md). Each direction must reach 0.95 overlap and at most 0.06 RGB error. Shape and base color use the original opaque checks. Cycles now routes the module's color and opacity separately. This changes the evaluation of translucent materials, so keep these results separate from the historical production series.

| Source | Compiled module |
|---|---|
| ![Extinguisher with paper instructions](edge/korean_fire_extinguisher_01-source.png) | ![Blurred instructions despite passing](edge/korean_fire_extinguisher_01-module.png) |
| ![Motherboard with fins, sockets and traces](edge/circuit_board-source.png) | ![Reduced fins, sockets and traces](edge/circuit_board-module.png) |
| ![Projector housing](edge/filmstrip_projector_8mm-source.png) | ![Simplified projector grille](edge/filmstrip_projector_8mm-module.png) |
| ![Stickers and stitching](edge/vintage_suitcase-source.png) | ![Softened stickers](edge/vintage_suitcase-module.png) |
| ![Wheel rim and spokes](edge/wheelchair_01-source.png) | ![Faceted rim](edge/wheelchair_01-module.png) |

| Model and artist | What to inspect at full size |
|---|---|
| [Brass Diya Lantern](https://polyhaven.com/a/brass_diya_lantern) by Bhargav Kubal | Vertex colors, glass, emissive flame and thin hanging chain |
| [Circuit Board](https://polyhaven.com/a/circuit_board) by Benny Weimer | Separate sockets and capacitors, fine printed traces |
| [Filmstrip Projector 8mm](https://polyhaven.com/a/filmstrip_projector_8mm) by PeterM | Reel openings, red spokes and the film path |
| [Korean Fire Extinguisher 01](https://polyhaven.com/a/korean_fire_extinguisher_01) by UM JOORIN | Paper label, separate gauge glass, hose and strap |
| [Vintage Suitcase](https://polyhaven.com/a/vintage_suitcase) by Maximilian Schuster | Small clasps, contact between handle and shell, stickers |
| [Wheelchair 01](https://polyhaven.com/a/wheelchair_01) by Garreth Dean | Gaps between spokes, rim thickness and frame attachments |

## Reproduce

Run from the checkout with Python 3.11+ and the release executable on PATH. Only the first command needs network access. Replace `wheelchair_01` with any ID in [sources.json](../assets/edge/sources.json).

```sh
python scripts/edge_assets.py --fetch
python scripts/edge_assets.py
brc fit .local/edge31/fresh/wheelchair_01.glb --triangles 6000 --parts 24 --texture-bytes 1310720 --packet-bytes 3200000 --coverage-control --brief --json
```

The [CC0 assets](https://polyhaven.com/license) come from the 2K glTF downloads. The fetcher checks the SHA-256 and length of each glTF, geometry buffer and JPEG before wrapping them with the same GLB packer as the production suite. It checks the resulting GLB hash and inventory again offline. The six packed inputs total 53,489,296 bytes. Keep downloads and derived modules local. Some source materials request blending while referencing JPEGs that contain no pixel alpha. Check the source GLB before attributing missing transparency to BRC.

### Repeat the full review

Use Blender 4.5 on PATH or set `BLENDER` to its executable. The last two commands require NumPy and Pillow. Use fresh output paths. The suite records measured misses, returns nonzero on invalid evidence and accepts `--require-all` to fail on measured misses or unsupported assets too.

```sh
python scripts/production_khronos.py --fetch
python scripts/production_polyhaven.py --fetch
python scripts/edge_suite.py target/release/brc .local/edge-test
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/edge_render.py -- .local/edge-test .local/edge-front
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/edge_render.py -- .local/edge-test .local/edge-back --pitch 44 --yaw 142
python scripts/detail_review.py .local/edge-front .local/front.json
python scripts/detail_review.py .local/edge-back .local/back.json
```

On Windows use `target/release/brc.exe`. The two render commands use the five available stress models. To check a custom asset instead, supply a folder under this checkout with matching `NAME.glb` and `NAME.rbxmx` files in place of `.local/edge-test`.

The detail report ranks overlapping windows one eighth of the shorter side, stepped by half a window. At least a quarter of a window must be covered by either render. It reports the highest visible RGB error and lowest alpha overlap with top-left pixel coordinates. Add `--edges` for the [lowest edge agreement](detail-scoring.md). Inspect text and critical attachments separately even if another area scores worse.

## First measured build

Windows release build `f7c83ac`. The table shows two diagnostics on each selected module. The default exit comes from repeating the command without `--coverage-control`. Both controls use one CPU view of a higher-detail compiler output. They cannot establish fidelity to the source under independent lighting or in Roblox Studio.

| ID | Input triangles | Selected triangles | Coverage IoU | Brightness IoU | Default exit |
|---|---:|---:|---:|---:|---:|
| brass_diya_lantern | 12,742 | — | — | — | 2 |
| circuit_board | 14,430 | 5,992 | 0.9961 | 0.8029 | 1 |
| filmstrip_projector_8mm | 32,697 | 5,862 | 0.9887 | 0.9523 | 0 |
| korean_fire_extinguisher_01 | 9,913 | 5,994 | 0.9997 | 0.9965 | 0 |
| vintage_suitcase | 16,474 | 5,978 | 0.9966 | 0.7570 | 1 |
| wheelchair_01 | 40,252 | 5,990 | 0.9672 | 0.8587 | 1 |

All five selected modules passed structural verification. Three still missed the default visual gate. The extinguisher passed both controls but reported a material blocker for source texture reduction.

The lantern failed before scoring because the static importer rejects primitives carrying `COLOR_0`. Its three vertex color accessors contain 45, 22 and 1 distinct RGBA values respectively. Removing them would discard real tint variation on the metal and glass. Keep that failure visible when comparing support across versions.
