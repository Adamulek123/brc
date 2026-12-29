# Four mobile builds

![Source models above, compiled modules below](mobile.png)

The top row shows the original GLBs. The bottom row reconstructs each Roblox module in Blender Cycles using the same camera, scale and lights. Look at the helmet plaque, hydrant chains and drill controls. The large shapes survive the reduction better than the small details.

The helmet plaque loses its lettering and parts of the hydrant chains disappear. These details occupy too few pixels to dominate a whole-model comparison.

### Timing

![Build times, peak memory and output triangles for four workflows](workflows.svg)

| Model | Original triangles | BRC triangles | BRC | BRC fast draft | gltfpack + BRC | Blender Decimate + BRC |
|---|---:|---:|---:|---:|---:|---:|
| Flight helmet | 94,722 | 5,993 | 987 ms | 970 ms | 1,146 ms | 3,729 ms |
| Hydrants | 86,316 | 5,678 | 574 ms | 405 ms | 564 ms | 2,365 ms |
| Strawberry cake | 27,054 | 5,994 | 330 ms | 251 ms | 435 ms | 1,872 ms |
| Drill press | 58,526 | 5,993 | 876 ms | 741 ms | 499 ms | 2,292 ms |

On these four assets, fast mode cut the sum of median times by 14.5%. The helmet saved only 17 ms. For the drill press, preprocessing with gltfpack was faster than either direct conversion. The extra stage includes a GLB export. Every workflow ends with a BRC module.

Each default build used 1 MiB of decoded RGBA maps. The common limits were 6,000 triangles, 24 mesh parts, 1,310,720 decoded map bytes and 3,200,000 packet bytes per model.

We ran each combination four times on Windows, rotating the order. The clock includes fresh process startup, optional simplification toward 6,000 triangles, file I/O and BRC optimization through exit. Each run had a fresh working directory. We did not control the OS file cache or host load. The chart sums the four per-model medians and the four module triangle counts. Peak RAM is the highest individual process working set observed across all trials and stages. It excludes the Python driver and does not measure phone or Roblox memory.

### Visual checks

The original direct route used `brc optimize MODEL.glb --target roblox-mobile --brief --json`. On current builds add `--format module` to reproduce the module comparison. Fast mode adds `--fast`, skips the control render, adaptive layout and normal transfer, and reports no visual verdict. The two preprocessing routes use default BRC settings after reduction. The module bytes were stable across repeated builds of each variant. All 16 passed separate five-view silhouette and base-color comparisons against the original GLBs. Only the four default direct builds had their lighting checked for this comparison. [Samples, hashes and view scores](../measurements/readme-windows.json)

The broader [production check](../release-readiness.md) verified 27 of 30 default builds. Bright glass on the car, vase and lamp remains a limitation. Inspect lettering and small attachments independently, then check the result in Studio.

### Reproduce

Use the release build, Python 3.11+, Blender 4.5.17 on PATH or in `BLENDER`, and Playwright with Chromium for the grid. The timing command uses the [Windows gltfpack 1.3 archive](../mobile-matrix.md#reproduce-on-windows) already downloaded by the comparison harness. Choose fresh output directories.

```sh
python scripts/edge_assets.py --fetch
python scripts/production_khronos.py --fetch
python scripts/production_polyhaven.py --fetch
python scripts/edge_suite.py target/release/brc.exe .local/props --automatic --production
python scripts/readme_grid.py .local/props .local/grid
python scripts/readme_bench.py target/release/brc.exe .local/grid .local/times
```

The grid is written to `.local/grid/grid.png`. Use `--channel msedge` with installed Edge. The timing report is `.local/times/timings.json`. After reviewing the data, copy that report to `docs/measurements/readme-windows.json` and run `python scripts/readme_chart.py` to regenerate the chart.

### Credits

All four models are [CC0](https://creativecommons.org/publicdomain/zero/1.0/). [Flight Helmet](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/6927e3f720516e33929f0361d564a2c075f4b3d2/Models/FlightHelmet) by Gary Hsu, [Fire Hydrant](https://polyhaven.com/a/fire_hydrant) by Gonçalo Felício, [Strawberry Chocolate Cake](https://polyhaven.com/a/strawberry_chocolate_cake) by Kuutti Siitonen and [Drill Press](https://polyhaven.com/a/drill_press_01) by Viktor. The last three are from Poly Haven.
