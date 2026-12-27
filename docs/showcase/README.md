# From a GLB to a mobile Roblox module

[Open the interactive comparison](index.html) · [Raw builds, quality scores and sources](data.json) · [Competing tools](../gallery/README.md)

From a checkout, open `docs/showcase/index.html` in a browser. Select a model, then choose **Drag to compare**. Move the divider or use the arrow keys. Inspect the close-ups below the comparison and switch between light and dark backgrounds. The page works offline. On GitHub, use the images below.

[![Flight helmet comparison with triangle count, map sizes and build time](comparison.png)](index.html)

Both sides are Blender 4.5.17 Cycles renders. The left shows the source GLB. The right reconstructs the Roblox module from its encoded geometry and maps. The same camera, five lights and color transform are used within each pair. The small lettering and ridges on the hose show where detail was lost.

| Asset | Triangles | Decoded maps | Median build | Independent result |
|---|---:|---:|---:|---|
| Flight helmet | 94,722 → 5,993 | 204 → 1 MiB | 859 ms | Pass · plaque lost |
| Drill press | 58,526 → 5,976 | 48 → 1 MiB | 780 ms | Pass · blurred print |
| Stained-glass lamp | 35,132 → 5,936 | 233.25 → 1.25 MiB | 733 ms | Failed lighting |

Map sizes count unique embedded source images, including variants, and decoded output maps at four bytes per pixel without mipmaps. Runtime memory and Studio rendering require separate testing. Times are medians of three fresh Windows process launches through exit, including selection and writes. OS caches may be warm. The [independent tests](../measurements/edge-windows.json) score five shape and base color views and six lighting views separately from the images here.

## Drill press

| Source | Compiled |
|---|---|
| ![Drill press original](images/drill-source.png) | ![Drill press reconstructed module](images/drill-module.png) |

The compiler now checks whether a reduced triangle connects unrelated texture islands. On severe jumps, it projects the corners back onto one source island. This removes diagonal streaks across the plate and motor. The housing still loses hard edges and the 256-pixel atlas blurs the lettering. The packet grew from 1,729,620 to 1,766,128 bytes at the same triangle count.

## Where the approximation fails

| Source | Compiled |
|---|---|
| ![Lamp with transmitted light](images/lamp-source.png) | ![Compiled lamp with dark glass](images/lamp-module.png) |

See the [new adaptive lamp comparison](../quality-results.md) for the updated import path and independent measurements. This gallery preserves the earlier build.

The lamp passed the internal coverage check and all five opaque views. It missed all six independent lighting views. The earlier Blender preview left opacity disconnected, which darkened the panel colors. Routing alpha separately restores the colors in this reconstruction. The beads remain too faint, the shade lets background patterns through and the base loses ornamentation. The compiled lamp is unchanged. Transparency cannot reproduce the source glass's refraction.

See [five more pairs and an unsupported model](../edge-sources.md) and [full-resolution patch diagnostics](../measurements/edge-detail.json).

## Rebuild

Use a release build, Python 3.11+ with Pillow and Blender 4.5.17. The source preparation downloads the pinned production and stress collections. Set `BLENDER` to the Blender executable. Choose a new work folder.

```sh
python scripts/production_polyhaven.py --fetch
python scripts/production_khronos.py --fetch
python scripts/edge_assets.py --fetch
python scripts/showcase_render.py --exe target/release/brc --blender "$BLENDER" --work .local/showcase-new
```

On Windows use `target/release/brc.exe` and `"$env:BLENDER"` in PowerShell. The generator checks module and packet hashes against the measured profiles. If outputs change, run the [independent suite](../edge-sources.md#repeat-the-full-review) and review all failures before replacing the separate edge-windows.json report. Preserve historical comparisons. After rendering, run `python scripts/detail_review.py .local/showcase-new .local/showcase-detail.json` and refresh the showcase entry in edge-detail.json. Review both sides, copy only the new images directory and data.json here, then run `python scripts/showcase_page.py --export --channel msedge` with Python Playwright and Edge installed. Omit the channel for Playwright Chromium. `python scripts/showcase_page.py --check` verifies the embedded data and every PNG in `docs/edge` and `docs/showcase` offline.

The [figure hashes](../measurements/figure-sha256.json) cover illustrations outside the paired render manifests. They pin the published bytes. After approving a replacement, including an exported `comparison.png`, update its SHA-256 entry and rerun the offline check.

## Credits

- [Flight Helmet](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/6927e3f720516e33929f0361d564a2c075f4b3d2/Models/FlightHelmet) by Gary Hsu, Maya conversion 2018, [CC0](https://creativecommons.org/publicdomain/zero/1.0/).
- [Drill Press](https://polyhaven.com/a/drill_press_01) by Viktor, Poly Haven, [CC0](https://creativecommons.org/publicdomain/zero/1.0/).
- [StainedGlassLamp](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/6927e3f720516e33929f0361d564a2c075f4b3d2/Models/StainedGlassLamp) by Eric Chadwick © Wayfair 2021, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

All three models were packed and rendered. Compiled versions were simplified and retextured.
