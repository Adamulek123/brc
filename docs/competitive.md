# Independent native GLB comparison

Blender Decimate and gltfpack each cleared the common resource and image checks on **28 of 30** props. BRC cleared **25 of 30**. It wrote 25 verified GLBs, rejected four materials and declined one visual fit. All 30 unmodified originals exceeded the decoded texture budget.

[Per-asset measurements, hashes and warnings](../assets/competitive/measurements.json) · [All 30 props](../assets/competitive/overview.jpg) · [Sources and credits](../assets/competitive/polyhaven.json)

| Workflow | GLBs | In budget | Passed all views | Both / 30 | Median prep ms | Total prep s |
|---|---:|---:|---:|---:|---:|---:|
| Original | 30 | 0 | 30 | 0 | 0 | 0 |
| Blender Decimate + resize | 30 | 30 | 28 | 28 | 1,466.4 | 50.30 |
| gltfpack + resize | 30 | 30 | 28 | 28 | 211.2 | 7.51 |
| BRC native GLB | 25 | 25 | 25 | 25 | 212.6 | 10.15 |

Each row below gives medians over **available outputs**, including measured misses. For each prop the worst IoU and MAE are taken separately across three views. Higher IoU and lower MAE are better.

| Workflow | Triangles | Primitive instances | Decoded RGBA bytes | GLB bytes | Min IoU | Max RGB MAE |
|---|---:|---:|---:|---:|---:|---:|
| Original | 14,548 | 2 | 12,582,912 | 2,760,994 | 1 | 0 |
| Blender | 5,998 | 2 | 1,306,800 | 750,112 | .9971 | .0129 |
| gltfpack | 5,998 | 1 | 1,306,800 | 715,314 | .9964 | .0072 |
| BRC | 5,996 | 1 | 786,432 | 615,508 | .9970 | .0099 |

On the 25 props with outputs from all tools, Blender passed 24, gltfpack 25 and BRC 25. Their respective median GLBs were 753,680, 727,244 and 615,508 bytes. Median worst RGB errors were .0128, .0072 and .0099. This subset excludes the five BRC non-outputs and cannot measure coverage.

## What failed

- Blender missed the silhouette limit in every view of the radio and the ship. Its lowest IoU was .9365 on the radio underside (view 2). The antenna and loose wires break up.
- gltfpack lost ship rigging (view 1 IoU .7976) and changed the wine labels (view 0 MAE .0713). Its ship also missed the color limit in view 0. The aggressive simplification flags favor the triangle target.
- BRC returned exit 2 on the spectacles, oil lamp, wine bottles and pocket watch. Its static export requires opaque, non-emissive materials. The Dutch ship returned exit 1 after 21 candidates. The compiler's diagnostic reports first-lit color error .0978 against .06 on candidate 14. These five have no independent BRC image score. There was no module fallback.
- BRC's closest pass was the compressor (view 0 IoU .9515, MAE .0319). Inspect the handle and wheels. In the radio underside view BRC lost most of the cable loop despite passing. The cassette window darkened in gltfpack's passing front view. These image checks can miss small details.
- Blender's exporter issued sampler warnings and a vertex-color warning. BRC flagged small components on 18 props, texture detail on two, and degenerate source triangles on the welding cart. The raw rows preserve warning or issue codes.

![Native-size Cycles views with failed builds left empty](../assets/competitive/details.png)

## Reproduce on Windows

Run from the repository root with a release build, Python 3.12 with NumPy and Pillow, and Blender 4.5 on PATH or in `BLENDER`. The scripts also recognize the local Blender 4.5.17 installation used by [mobile_compare.py](../scripts/mobile_compare.py). Use a fresh output directory.

```powershell
cargo build --release --locked --bin brc
python -B scripts/competitive_test.py
python -B scripts/competitive.py runs/competitive-new --fetch
python -B scripts/competitive_report.py runs/competitive-new
python -B scripts/competitive_report.py runs/competitive-new --score-only
```

The first benchmark command checks the pinned gltfpack 1.3 Windows archive and reconstructs the original GLBs under `.local/competitive`. Omit `--fetch` with verified caches. If Python cannot validate the GitHub certificate, download the [official archive](https://github.com/zeux/meshoptimizer/releases/download/v1.3/gltfpack-windows.zip) with a trusted client to `.local/mobile/compare/gltfpack-windows-v1.3.zip`. The installer verifies SHA-256 before extraction.

Open `index.html` in the output folder for all 345 frames and per-view values. `builds.json` records commands, timings and exits. Each prop has the GLBs, reducer logs, BRC replies, camera data and PNGs. `results.json` adds frame hashes and scores. `measurements.json` omits local commands and adds warnings and compiler diagnostics. The final command regenerates reports from existing frames. A measured miss is a result. Missing or invalid captures fail the report.

The recorded run used compiler `c5771082422f8fbd2301b1daffe1f43ec548a9f7` on Windows 11, Ryzen 5 5600, Radeon RX 6700 XT HIP, Blender 4.5.17 LTS, Python 3.12.10, NumPy 2.5.4 and Pillow 12.3.0. Executable digests are in the measurements. Device, driver, process load and filesystem caches can affect timing and pixels.

## Selection and preparation

[Poly Haven assets are CC0](https://polyhaven.com/license) and may be redistributed. The source manifest freezes authors, URLs, source stream sizes and SHA-256 values, plus the digest of each packaged GLB. The [catalog](https://api.polyhaven.com/assets?t=models) snapshot had 522 entries (SHA-256 `24b9ca89c4f0fb6d3adc7f1b1410e154fedc00e59439749c7fa3e07802fb5e7c`). Keep catalog polygon counts from 7,000 to 80,000 inclusive and exclude asset IDs found case-insensitively in the base checkout's asset JSON. Sort the remaining 207 by SHA-256 of UTF-8 `brc-competitive-1:` followed by the case-sensitive ID. Take the first 30 static 1k glTF packages with PNG/JPEG textures under 24 MiB. The only skip was animated `modern_wooden_cabinet`. Packaging embeds original streams without conversion. Catalog counts differ from instantiated triangles. The replay checks IDs and GLB digests against other asset manifests. Unseen here means absent from that fixture inventory before selection. This is one collection and one run.

- Each reducer reads the same original directly. The original is the identity baseline with zero preparation time. No BRC conversion, verification or scoring runs on rival artifacts.
- Blender applies a triangulated Collapse Decimate modifier per mesh. gltfpack runs with `-noq -si R -sp -se 1 -sa`. Both use `R = min(1, 6000 / source_triangles)`. Both get the same Pillow Lanczos pass on embedded images. Scale each dimension by the square root of the decoded budget divided by current RGBA bytes, round down, never enlarge and encode resized maps as PNG. This is a shared resize step, with no map-specific normal filtering or artist edits.
- BRC runs `optimize INPUT --target roblox-mobile --format glb --json` with its automatic search and internal visual and equivalent-packet checks. Each success runs `verify PATH --sha256 DIGEST --json` separately. The common checks read the finished GLBs independently.
- One cold process per reducer per prop, rotating method order. Wall time includes startup, input, reduction, resize where applicable and output, including failed attempts. It excludes downloads, source packing, common inspection, BRC verification and evaluation renders. No per-asset tuning, manual repair or visual selection. A preparation pilot used 5,900 for the external reducers. All reported measurements come from a fresh run targeting 6,000 for all three.

## Common checks

Count default-scene triangle and primitive instances, every embedded image at four bytes per pixel, and actual file bytes. Require ≤6,000 triangles, ≤24 primitive instances, ≤1,310,720 decoded bytes and ≤3,200,000 GLB bytes. File bytes and primitive instances are cross-tool comparison limits. BRC's internal packet and mesh-part costs remain separate. The original exceeds the triangle cap 29 times and file cap ten times.

Reimport every available file into Blender Cycles with the same lighting, Standard transform, transparent film, seed 13, 32 samples and 256×256 orthographic cameras. Frame from the source world bounds only. Directions in Blender space are (1, −2, 1), (−2, 1, 1) and (1, 2, −1). Threshold PNG alpha at 0.5. Require mask intersection over union ≥.95 and mean absolute error ≤.06 on normalized alpha-premultiplied sRGB over the mask union **in every view**. Original scores compare the reference to itself.

The initial capture rejected ten reimports with changed triangle counts. For each, the difference exactly matched repeated index triples within primitives, ignoring winding. A fresh capture from the identical hashed GLBs records Blender removing 766 faces across four gltfpack outputs and 156 across six BRC outputs. The file costs include those faces. Unexplained changes invalidate the run. Rendering reflects Blender's importer and can conceal defects another importer exposes.

These are desktop preparation and reimport results. They establish neither Studio compatibility nor physical-device memory, frame rate, visual acceptance or release approval.
