# Four mobile builds

![Source models above, compiled modules below](mobile.png)

The top row shows the original GLBs. The bottom row reconstructs each Roblox module in Blender Cycles using the same camera, scale and lights. Look at the helmet plaque, hydrant chains and drill controls. The large shapes survive the reduction better than the small details.

| Model | Source triangles | BRC triangles | Direct BRC | Blender then BRC | gltfpack then BRC |
|---|---:|---:|---:|---:|---:|
| Flight helmet | 94,722 | 5,993 | **802 ms** | 3,151 ms | 945 ms |
| Hydrants | 86,316 | 5,826 | **438 ms** | 2,073 ms | 461 ms |
| Strawberry cake | 27,054 | 5,994 | **267 ms** | 1,441 ms | 379 ms |
| Drill press | 58,526 | 5,978 | 847 ms | 1,635 ms | **377 ms** |

Each direct build used 1 MiB of decoded RGBA maps. This excludes mipmaps, geometry and runtime overhead. The shared policy allowed 6,000 triangles, 24 mesh parts, 1,310,720 texture bytes and 3,200,000 packet bytes.

### Timing

We timed three fresh Windows process runs per workflow and model, rotating the order. The table shows medians. Direct BRC was 1.93× to 5.40× faster than running Blender Decimate first. On the drill press, preprocessing with gltfpack made the whole workflow 2.24× faster than direct BRC. These numbers compare complete module workflows. Every route uses BRC to produce the final module.

The clock includes startup, optional simplification to a 6,000-triangle target and GLB export, then `brc optimize MODEL.glb --target roblox-mobile --brief --json` through process exit. The OS file cache and host load were uncontrolled. Each build uses its own working directory. We checked module hashes across trials and separately scored all 12 against the original inputs. All passed five independent silhouette and base-color views. Only the four direct builds shown above had their lighting checked here. [Samples, hashes and view scores](../measurements/readme-windows.json).

### Visual checks

Of [30 automatic builds](../measurements/automatic-production-windows.json), 22 passed five silhouette views, five base-color views and six relit views. An independently checked standard retry recovered A Beautiful Game and the spinning wheel. Only the offline benchmark performs this second selection. The fast CLI checks one compiler view. To choose a verified module for your own static GLB, run the [three-way quality search](../quality-search.md).

The stained-glass lamp, car, broken window, vase and amber missed lighting checks. Sheen Cloth lost its repeated pattern. None has a verified selection. Straight alpha cannot reproduce optical refraction. Scores require at least 0.95 overlap and at most 0.06 color error on each applicable view. These checks cover Blender reconstructions. Test runtime appearance and memory separately in Roblox.

### Reproduce

Use the release build, Python 3.11+, Blender 4.5.17 on PATH or in `BLENDER`, and Playwright with Chromium for the grid. The timing command uses the [Windows gltfpack 1.3 archive](../mobile-compare.md#reproduce-on-windows) already downloaded by the comparison harness. Choose fresh output directories.

```sh
python scripts/edge_assets.py --fetch
python scripts/production_khronos.py --fetch
python scripts/production_polyhaven.py --fetch
python scripts/edge_suite.py target/release/brc.exe .local/props --automatic --production
python scripts/readme_grid.py .local/props .local/grid
python scripts/readme_bench.py target/release/brc.exe .local/grid .local/times
```

The grid is written to `.local/grid/grid.png`. Use `--channel msedge` with installed Edge. The timing report is `.local/times/timings.json`.

### Credits

All four models are [CC0](https://creativecommons.org/publicdomain/zero/1.0/). [Flight Helmet](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/6927e3f720516e33929f0361d564a2c075f4b3d2/Models/FlightHelmet) by Gary Hsu, [Fire Hydrant](https://polyhaven.com/a/fire_hydrant) by Gonçalo Felício, [Strawberry Chocolate Cake](https://polyhaven.com/a/strawberry_chocolate_cake) by Kuutti Siitonen and [Drill Press](https://polyhaven.com/a/drill_press_01) by Viktor. The last three are from Poly Haven.
