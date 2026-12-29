# Independently check one compiled asset

Compare the original geometry and base color against the finest level of a local `Scene.rbxmx` from five directions. A fit can pass its internal comparison while both compiler renders share a source import error. This check reads the GLB through Blender instead.

## Installed kit

Run `brc verify` on the selected module first. For trusted self-contained static GLBs use Python 3.11+ and Blender 4.5 on PATH, in `BLENDER` or supplied with `--blender`. Replace the kit folder and module path below. Choose a new output directory.

```sh
python -B BRC/review/compare_glb.py model.glb runs/fit-example/Scene.rbxmx review-01
```

Read `review-01/report.json` and inspect all five PNG strips at native size. Each shows source, decoded module and fourfold absolute RGB difference. Exit 0 means the geometry and opaque base color gates passed, 1 means a measured miss and 2 means invalid evidence or execution failure. Check the material flags and note any lost details. These measurements exclude lighting, transparency behavior and Roblox runtime performance. Use the checkout verifier below for linked textures, manifest binding and optional lighting checks.

## Run

Use Python 3.11+ and Blender 4.5 on PATH, set `BLENDER` to an absolute executable path, or pass `--blender /path/to/blender`. Run from the repository root with trusted files. Python uses only its standard library outside Blender. The checkout needs a writable `.local` for temporary files. No running Studio, compiler executable or network connection is needed.

For this module comparison, run `optimize` with `--format module` and take the path from `result.selected.module`. Substitute the actual paths in this example.

```sh
python -B scripts/verify_asset.py model.glb runs/fit-example/Scene.rbxmx --manifest runs/fit-example/manifest.json --output review-01
```

Omit `--output` for JSON alone. With it, choose a **new directory** under an existing parent. Completed measurements write `1.png` through `5.png` and write `report.json` last, including on a measured miss. Each 1536 × 512 strip shows the source, the module and absolute RGB differences amplified fourfold. The report includes the SHA-256 of every strip. Keep the report and its images together. An incomplete directory after an I/O failure is invalid evidence.

## Check lighting

```sh
python -B scripts/verify_asset.py model.glb runs/fit-example/Scene.rbxmx --lit --output lit-review
```

With `--lit`, six Cycles comparisons must also pass. The verifier uses the [gallery material reconstruction](../scripts/gallery_render.py) at 256 × 256, 16 samples, with fixed AgX color management, an orthographic camera, three area lights and a world fill. Each of three object orientations is tested at 25% and 100% light strength. `result.lit.views` lists pitch, yaw, light scale, overlap, color error and pass status. With an output directory, compare `source-A-L.png` to `module-A-L.png` for angle A from 1 to 3 and light L from 1 to 2.

Overlap is the sum of minimum alpha divided by the sum of maximum alpha. Color is mean absolute error in displayed RGB after alpha weighting against black, over that same union. Black objects retain their coverage. Each view needs overlap ≥ 0.95 and error ≤ 0.06. A lit miss after successful shape and base color checks produces status `lighting` and exit 1. Earlier failures keep their original status and include the extra measurements.

This is a Blender comparison for opaque static assets under controlled lights. The decoded material uses the module color, roughness, metallic and normal maps plus the shared emission tint. The module reconstruction treats the surface as opaque. Inspect flags for alpha, transmission, sheen and other approximations. The checks cannot certify transparent surfaces, Roblox rendering or device performance. Noise and GPU differences can affect borderline measurements. The compiler's own fit decision remains separate.

## Other checks

For a module without a native GLB manifest, compare the two files directly.

```sh
python -B scripts/verify_asset.py model.glb Scene.rbxmx
```

## Consume the result

Read one JSON object from stdout. Its `exit` matches the process status.

| Exit | Meaning | Agent action |
|---|---|---|
| 0 | All five views passed, plus all six lighting comparisons if requested | Check remaining material, budget and client requirements. |
| 1 | At least one measured miss | Inspect the failed strip or the source and module images for the failed lighting view. Keep the failure evidence when trying another fit. |
| 2 | Invalid input, unsupported data, changed evidence or execution error | Read `error` and correct the cause. Never count this as a visual score. |

`result.status` gives the first failed check in order, or `passed`. The geometry and base-color arrays follow `result.directions` in numbered image order. With `--lit`, read the angle and light scale from each entry in `result.lit.views`.

| Status | Measurement | Requirement in every view |
|---|---|---|
| `silhouette` | `views` from the independent geometry rasterizer | IoU ≥ 0.95 |
| `color_coverage` | `base_color.ious` from the depth-tested color rasterizer | IoU ≥ 0.95 |
| `color` | `base_color.colors` from overlapping foreground pixels | mean absolute sRGB error ≤ 0.06 |
| `lighting` (with `--lit`) | `lit.views` from Cycles | IoU ≥ 0.95 and color error ≤ 0.06 |

Use `min_silhouette_iou`, `min_color_iou` and `max_color_mae` to compare attempts. Low coverage can reveal missing geometry. High coverage with a color miss points toward UVs, the atlas or material conversion. `source_triangles` counts faces after Blender import, which may discard duplicates. `actual` reports the packed finest-level triangle count, decoded RGBA map bytes and serialized packet size. These counts exclude client overhead.

## Inspect a local evidence directory

For repeated reads from a persistent Node REPL (Node 20+), load the helper once from the checkout root. Use your actual output directory and keep it stable during inspection.

```js
const { pathToFileURL } = await import("node:url")
const { files, fingerprint } = await import(pathToFileURL("scripts/artifacts.mjs").href)
const folder = "review-01"
console.log(files(folder, ".png"))
console.log(fingerprint(folder + "/1.png"))
```

`files` lists regular files directly inside the directory, sorted by name. Its optional suffix is case-sensitive. Each call to `fingerprint` reads the current bytes in chunks and returns the byte count and lowercase SHA-256. Compare the digest with the corresponding image record in a trusted report. A listing alone cannot establish completeness or success. Keep the module verification and all visual checks.

## File identity and limits

- Both checks verify source, whole module and embedded packet SHA-256. The wrapper checks the original files again after measurement. Keep inputs stable throughout the command. Use `--source-sha256` and `--module-sha256` with independently trusted 64-digit hex digests to pin the input bytes.
- Optional `--manifest` binds a native build's GLB hash, packet key, map bytes, triangle count, packet size and external image records. It expects the scene manifest beside the selected module, separate from a fit summary. A saved Blender build records a different source. Omit this option when comparing an original GLB to that build. Without trusted provenance, a pass alone cannot establish that the module came from this GLB.
- Use a static GLB 2.0 with embedded geometry. Relative PNG and JPEG files under its directory are embedded into a temporary copy for evaluation. Each external file can be up to 64 MiB. The result records their original hashes in `external_images`, plus `source_sha256` for the original GLB and `evaluated_glb_sha256` for the evaluated copy. A manifest that omits unused external images will fail the stricter dependency check.
- The tool starts headless Blender with factory startup and auto-execution disabled. It uses the same [silhouette](production.md#independent-checks-for-dense-static-meshes) and [base-color](production.md#independent-material-checks-on-production-scenes) checks as the production suite, with a 20-minute subprocess timeout. These are CPU comparisons of imported geometry and opaque base color. See `base_color.flags` for additional material features. The module's Luau never runs.
- `gate_passed` covers only the requested comparisons. `release_verified` stays false. Roblox lighting, transparency, animation, physics, coarser LODs, packs, actual client allocations and device performance require separate evidence. Use [module verification](automation.md) to check the embedded player and the [Studio workflow](studio.md) for runtime captures.
