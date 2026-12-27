# Mobile asset comparison

[Open the offline report](index.html) · [Raw scores and timings](measurements.json) · [Rebuild the gallery](#rebuild-the-gallery)

The boom box keeps its silhouette but loses the word “PLAY” and most of its grille at a 128 px atlas. The water bottle clears the color check even though the edge of its logo gets rougher. These are useful examples of what the test catches and what it misses.

![Cycles renders of four source models, three reductions per model and a heatmap of the direct BRC output. The boom box and lantern miss the base-color limit. The bottle and fish pass.](overview.png)

These are **Blender Cycles renders** on a Windows machine, using one camera per asset and three area lights. The four originals use their imported materials. All twelve modules use a Blender reconstruction from decoded positions, normals, UVs and packed maps. Emission uses the shared base tint and grayscale mask. Roblox rendering, mobile frame rate and device memory need separate validation.

GitHub may display the HTML source. From a checkout, open [index.html](index.html) in a browser alongside its images folder. It works offline without JavaScript. Expand each comparison to see the raw Blender Decimate and gltfpack GLBs before BRC packs their textures.

## What changed

All three pipelines used the [same four pinned source GLBs](../../assets/library/sources.json), a 3,000-triangle cap and the same BRC texture packing step. Decimate and gltfpack first produced intermediate GLBs. Packaging preserved their triangle counts. The direct BRC route reduced the original during module creation.

| Direct BRC | Source → module triangles | RGBA maps | Median generation | Min silhouette IoU | Max color error | Result |
|---|---:|---:|---:|---:|---:|---|
| Boom box | 6,036 → 3,000 | 64 MiB → 320 KiB | 184 ms | 0.99637 | 0.11564 | Miss |
| Water bottle | 4,510 → 3,000 | 64 MiB → 320 KiB | 150 ms | 0.99925 | 0.01302 | Pass |
| Barramundi | 3,864 → 3,000 | 48 MiB → 256 KiB | 146 ms | 0.99870 | 0.04262 | Pass |
| Lantern | 5,394 → 2,997 | 64 MiB → 320 KiB | 149 ms | 0.99781 | 0.06734 | Miss |

- The map comparison counts four bytes per texel for every distinct image used by a source material and every emitted RGBA map. The original images are 2,048 px square. This excludes mipmaps, GPU compression and runtime overhead.
- The [geometry check](../mobile-matrix.md#independent-mobile-silhouette-check) passed for all twelve modules. The [independent base-color check](../production.md#independent-material-checks-on-production-scenes) passed for six. Both checks use five views with silhouette IoU ≥ 0.95. Color error must stay ≤ 0.06 for every view. Each route missed on the same two assets. These fixed-size builds bypass automatic fit selection.
- The heatmap uses four times the mean absolute display RGB difference between the illustrated original and direct BRC result. Dark pixels match. Yellow indicates an average difference of at least 25%. This lit image includes shading and sampling noise and does not determine the verdict.
- Times cover three cold process launches per route including startup and writes. The HTML reports the median of each trial’s total along with separate stage timings and peak working sets. Background tasks and filesystem caches were uncontrolled. The [earlier geometry comparison](../mobile-matrix.md#mobile-geometry-comparison) used a different binary and separate trials.

## How much texture does each model need?

The [resolution sweep](resolution.json) keeps a 3,000-triangle target and one level of detail. Every size for a given asset has identical packed positions, normals and indices. UVs adjust to the atlas padding. The first three sizes are mobile builds. The 512 px column is a desktop relightable control. Each cell gives the worst base-color error across five views. Bold values pass the 0.060 limit. All 80 silhouette checks passed.

| Model | 64 px | 128 px | 256 px | 512 px | Smallest tested mobile pass | Map bytes / packet bytes at that size |
|---|---:|---:|---:|---:|---:|---:|
| Boom box | 0.13134 | 0.11564 | 0.10233 | 0.06439 | None | — |
| Water bottle | **0.01762** | **0.01302** | **0.01179** | **0.01060** | 64 px | 81,920 / 216,060 |
| Barramundi | **0.05145** | **0.04262** | **0.03407** | **0.02786** | 64 px | 49,156 / 169,186 |
| Lantern | 0.09542 | 0.06734 | **0.04959** | **0.04033** | 256 px | 1,310,720 / 1,885,749 |

Increasing the lantern atlas from 128 to 256 px costs four times as much map storage and recovers the missed color check. The fish needs only three full 64 px maps and a four-byte constant. Across the three passing assets, picking those minimum sizes uses 1,441,796 map bytes versus 3,670,016 at a uniform 256 px, a 61% saving.

The boom box is a harder case. A separate 1,024 px desktop probe reached 0.04842 with 20 MiB of maps. To isolate channel effects, the probe also compiled temporary GLB copies without ambient occlusion, emission or both. It always compared against the unchanged original. At 512 px, dropping occlusion alone lowered the error to 0.05620. At 256 px, even dropping both left 0.09362. Occlusion contributes to the mismatch, and tighter packing still loses detail. Removing channels changes the intended shading, so these probes never count as passes in the table.

The four 128 px packets and their five-view scores match the gallery run exactly. This sweep measures opaque base color and geometry. A smaller map that passes here may still fail the compiler's lit view or a device test.

## Rebuild the gallery

Use Python 3.11+ with NumPy and Pillow. To audit the committed page, all 28 panels and the overview without Blender, source downloads or a compiler build, run this from the checkout root.

```sh
python -B scripts/gallery_check.py
```

New galleries read the packet digest from each verified module and compare it with the color report. The [archived packet hashes](packet-sha256.json) preserve the module-to-packet associations recorded in the original gallery. The resolution sweep also records the four direct packet hashes. For the other eight, the archive can detect later changes but cannot independently establish the original packet contents.

For the complete experiment, use Windows with Segoe UI installed, Blender 4.5, Rust and the C++ toolchain. Set `BLENDER` to the Blender executable if needed. The [comparison script](../../scripts/mobile_compare.py) verifies downloads and retains the measured modules, intermediates and absolute-path job list in ignored local storage with `--keep`. Use a fresh destination.

```powershell
cargo build --release --locked --bin brc
python -B scripts/mobile_compare.py --fetch --trials 3 --keep
python -B scripts/gallery.py .local/mobile/compare .local/my-gallery
python -B scripts/gallery_check.py .local/my-gallery
python -B scripts/gallery_resolution.py target/release/brc.exe .local/my-gallery/resolution.json
```

The [gallery builder](../../scripts/gallery.py) checks identities against the trial report and source lock. It invokes [headless Blender](../../scripts/gallery_render.py) with auto-execution disabled. The checked-in run used the release binary from `d92ac96`, Blender 4.5.17 LTS and gltfpack 1.3. See [measurements.json](measurements.json) for exact hashes, warnings and per-trial samples. Rendering and scoring are outside the timed interval. Two renders of the same inputs produced identical independent scores. On this HIP device, individual Cycles renders varied at up to two pixels by one RGB code value. Rebuilds can differ by hardware and version.

The release candidate with the updated fit rules also reproduced the [atlas sweep](resolution.json) across every asset and size. Module hashes, geometry and independent measurements matched. These gallery builds use an explicit size and triangle target. Automatic budget fitting can choose a different layout.

## Source credits

All renders derive from [Khronos glTF Sample Assets](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models), original glTF-Binary variants under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).

- [WaterBottle](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/WaterBottle/README.md), [BoomBox](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/BoomBox/README.md) and [BarramundiFish](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/BarramundiFish/README.md) © 2017 Public, Microsoft.
- [Lantern](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/Lantern/README.md) © 2017 Microsoft, sbtron.
