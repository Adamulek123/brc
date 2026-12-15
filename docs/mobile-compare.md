# Mobile geometry comparison

All 12 variants produced modules at or below 3,000 triangles on the four [pinned originals](../assets/library/sources.json). The eight reduced GLBs and all 12 modules were individually byte-identical across three trials. Six modules landed exactly on 3,000. The other six were one to three triangles below it.

All 60 [independent silhouette checks](mobile-views.md) cleared 0.95. Minimum overlap across the four originals and five views per original was 0.99637 for BRC, 0.99688 for Blender and 0.99545 for gltfpack. [Raw measurements](measurements/mobile-comparison-windows.json) include module hashes, individual views and resource peaks. These checks cover geometry only. The [lit-image fit benchmark](mobile-benchmark.md) also tests color and can refuse these same assets.

## Reproduce on Windows

Use Python 3.11+, the release build at `target/release/brc.exe`, and portable Blender at `%LOCALAPPDATA%/Programs/Blender Foundation/blender-4.5.17-windows-x64/blender.exe`. The [mobile benchmark](mobile-benchmark.md) can populate the four originals in `.local/library/glb`. From the checkout run

```powershell
python -B scripts/mobile_compare.py --fetch --trials 3
```

`--fetch` downloads the [official gltfpack 1.3 Windows archive](https://github.com/zeux/meshoptimizer/releases/tag/v1.3) if missing. The script verifies SHA-256 `f6e9c09d66af23da3da71b86f0652d2413e81c734e0aecd1cd3d0e6e6e8645c0` before extracting the executable on every run. Omit the flag for offline use. The script also verifies the source lock and records the three executable digests.

Each invocation uses fresh trial directories under `.local/mobile/compare/`. Set `BLENDER` to override the Blender executable. By default only reports and the gltfpack tool remain. Pass `--keep` to retain logs, GLBs, manifests, modules and a scoring manifest.

- `summary.json` contains per-stage samples, medians, peaks, output hashes, actual counts, warnings and target misses. A failed or unstable route, overrun, residual triangle count change or silhouette failure causes a nonzero exit. Status `ok` describes build stability. Check `geometry_passed` for acceptance.
- `quality.json` contains five silhouette scores for each stable first-trial module against its **original** GLB. The optional `views.json` contains local paths. Keep it local. Every module here uses a single profile without fit search.

## Fixed procedure

1. Count triangles in the active GLB scene, including each mesh instance. Use the triangle-list index count or unindexed position count divided by three. Counts include degenerates. Verify the number imported by Blender. Each tool starts from the same original, with one target per scene.
2. BRC takes the original directly. Blender applies a triangulated Collapse Decimate modifier to each mesh at the common ratio `3000 / original_triangles`, then exports a GLB with modifiers applied. gltfpack uses `-si` with that ratio, `-se 0.02` and `-noq` to avoid extra vertex quantization. No per-asset tuning, aggressive fallback flag or retries. The tools use different error criteria, seam handling and rounding.
3. Run `brc.exe --input INPUT --direct-glb --mobile --module-only --atlas-size 128 --budget BUDGET --json --name ID`. Use 3,000 on each original and 6,000 on each reduced GLB to avoid a second reduction. Record the GLB count, BRC input count and final module count separately. A nonzero `residual_delta` flags a count change during packaging, which could include cleanup or further simplification. All eight deltas were zero, and all imported counts matched. Equal counts do not guarantee identical vertex data or materials.

## Observed results

The final release build used for the [200-model matrix](mobile-matrix.md) repeated all 12 routes once. All module hashes and 60 silhouette scores matched the three-trial baseline below.

Base `2be6556`, Windows 11, Ryzen 5 5600. The release executable matched the digest in the [original benchmark](measurements/mobile-windows.json). Each timing cell gives **median wall milliseconds / maximum peak working set in MiB** over three fresh process launches. The first stage of a Blender or gltfpack route writes a GLB. The module stage on those rows starts with that GLB. On BRC rows the module stage includes reduction of the original, atlas preparation and module writing in one process. There is no separate BRC GLB or reduction time. These boundaries and outputs differ, so the table supports no speedup claim.

| Original (triangles) | Route | Reduced GLB | Module | GLB ms / MiB | Module ms / MiB |
|---|---|---:|---:|---:|---:|
| WaterBottle (4,510) | BRC | — | 3,000 | — | 164.0 / 63.3 |
| | Blender | 2,999 | 2,999 | 2,217.7 / 288.5 | 202.3 / 63.1 |
| | gltfpack | 3,000 | 3,000 | 139.5 / 38.0 | 171.3 / 63.2 |
| BoomBox (6,036) | BRC | — | 3,000 | — | 200.6 / 64.9 |
| | Blender | 3,000 | 3,000 | 2,241.5 / 290.6 | 195.6 / 64.9 |
| | gltfpack | 2,999 | 2,999 | 180.8 / 39.2 | 205.9 / 64.7 |
| Lantern (5,394) | BRC | — | 2,997 | — | 205.1 / 64.2 |
| | Blender | 2,998 | 2,998 | 1,493.8 / 291.4 | 202.4 / 63.9 |
| | gltfpack | 2,999 | 2,999 | 166.8 / 37.5 | 231.0 / 64.0 |
| BarramundiFish (3,864) | BRC | — | 3,000 | — | 185.6 / 54.8 |
| | Blender | 2,999 | 2,999 | 1,490.3 / 288.2 | 183.9 / 54.6 |
| | gltfpack | 3,000 | 3,000 | 140.9 / 48.6 | 171.6 / 54.7 |

Trials reverse the source order on alternate passes and rotate the three routes for each asset. The timer spans process creation through exit, including startup, file I/O and writes. Hashing, counting, setup and verification are outside it. Each peak comes from the Windows process counter for that launch. It excludes the Python driver and any child processes. Sequential stage peaks cannot be added. Filesystem caches and concurrent host load were uncontrolled. The first WaterBottle gltfpack run took 2,124 ms, followed by 139 and 130 ms. All samples were retained.

Blender warned on all four exports that multiple texture nodes shared a sampler and the first node determined its behavior. BRC reported approximate ambient occlusion on WaterBottle, BoomBox and BarramundiFish, and approximate emission strength on WaterBottle, BoomBox and Lantern. Direct Lantern import also flagged two degenerate triangles. The GLB round trips can affect shading independently of geometry. No Studio captures, client memory measurements or device frame rates were collected.
