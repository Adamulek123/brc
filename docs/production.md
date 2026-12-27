# Production mobile benchmark

See the [current benchmark and Studio checks](production-results.md) for updated results with [independent color checks](production.md#independent-material-checks-on-production-scenes). The measurements below are the original baseline. Add `--colors` to the suite commands to run the new checks.

The [earlier mobile set](mobile-matrix.md) has 200 palette-textured props with a median of 210 triangles. These 24 static scenes have a median of 49,618.5 triangles, about **236× more geometry per median model**. They exercise high-resolution scans, thin structures, glass, emissive materials, cloth surfaces, repeated meshes and large material sets. These are deliberately difficult public assets. Pass rates describe this selection only.

The [12 Poly Haven models](production-sources.md#poly-haven-production-assets) and [12 Khronos models](production-sources.md#khronos-sample-assets) total 330,650,736 bytes, 172 embedded images and 2,804,274 triangle instances. ABeautifulGame contributes 1,499,072 triangles by itself. Each source has the same weight in the results. Follow the links for licenses, provenance and packing details.

## Run locally

Use Python 3.11+, Blender 4.5 on PATH or set `BLENDER` to an absolute executable path. The saved-file measurement needs `psutil` (tested with 7.2.2). Run in the source checkout. Use `target/release/brc.exe` on Windows. The commands below are independent. Each report path must be new.

```sh
cargo build --release --locked
python scripts/production_polyhaven.py --fetch
python scripts/production_khronos.py --fetch
python scripts/production_suite.py target/release/brc .local/production/pilot.json --only ph-bananas --only khronos-flighthelmet --trials 1
python scripts/production_suite.py target/release/brc .local/production/native.json --trials 3
python scripts/production_suite.py target/release/brc .local/production/saved.json --saved-blend --trials 1
python scripts/test_production.py
```

Omit `--fetch` for offline asset verification. Add `--collection polyhaven` or `--collection khronos` to test one library. Repeat `--only` to select exact IDs. The runner verifies the collection manifests and every selected GLB before and after timing. With `--only`, unrelated GLBs can be absent. Omit the filter to check every file in the selected collections. It removes temporary scenes, modules and diagnostics after verification. The final command audits the two committed reports offline, without downloads.

**Exit 1 is expected on this revision** and produces a report with all measured misses. Exit 0 requires every requested row to pass. Invalid evidence, unexpected compiler errors, hash changes and crashes stop the benchmark with exit 2. A completed native pack may report a known unsupported material with job exit 2. The benchmark records that job as `unsupported` and never credits it with a pass. Existing mobile tests still reject these errors.

## Compare recorded statuses

For repeated checks in a persistent Node REPL (Node 20+), load the helper once from the checkout root. It reads both reports afresh each time.

```js
const { pathToFileURL } = await import("node:url")
const { statusChanges } = await import(pathToFileURL("scripts/report-status.mjs").href)
const measurements = "docs/measurements/"
console.log(statusChanges(measurements + "production-v3-windows.json",
                          measurements + "production-v4-windows.json"))
```

The example shows three rows changing from `visual` to `passed`. A missing row on either side appears as `null`. For two reports with standard retries, compare those separately with `statusChanges(before, after, "standard_retry")`.

Use complete, trusted JSON reports up to 16 MiB. Check the corpus, budgets and flags before interpreting changes. This compares only recorded status strings. Scores, final selections and packet hashes can change even when the list is empty. Keep the independent checks and release gate.

## What counts as a pass

The [three existing policies](mobile-matrix.md#run-it) are unchanged. Read `rows["ph-drill-press-01/standard"]` for an example. Each fit searches at most 12 combinations of triangle target and atlas size.

1. `unsupported` means native import stopped before a trustworthy reference or candidate existed.
2. `budget` means no candidate met all four limits. Inspect each candidate's actual counts and violations. A null byte count indicates the search stopped before measuring that resource.
3. `visual` means a candidate met the budget but none passed both compiler checks. One lit CPU view must reach 0.95 intersection over union (IoU) with color error at most 0.06 against that route's higher-detail 512px control.
4. For a selected module the runner reconstructs its packet, verifies costs, source and payload hashes, and checks for extra publications. The [independent Blender verifier](production.md#independent-checks-for-dense-static-meshes) imports the original GLB and compares five 512px silhouettes to geometry decoded from the module. Each view must reach 0.95 IoU. A miss is `silhouette`. Only a fully verified selection is `passed`.

Glass counts as opaque in the independent check. Both the control and fitted module can share a material approximation. These tests establish geometric coverage and agreement with the compiler control. They cannot establish original shader fidelity, animation, Roblox appearance, allocation success or phone FPS.

## Results on Windows

The release compiler at `97ebe66` used Blender 4.5.17 for independent verification and saved-file evaluation. The [native measurements](measurements/production-windows.json) include 144 timed requests. Each request covers one model at all three policies. All six observations per model agreed on results, selection costs, scores and emitted module hashes. Each distinct emitted module was independently scored once.

| Route and budget | Passed | Unsupported | Budget miss | Visual miss | Five-view miss |
|---|---:|---:|---:|---:|---:|
| GLB, 1,500 | 2 | 10 | 7 | 5 | 0 |
| GLB, 3,000 | 3 | 10 | 4 | 7 | 0 |
| GLB, 6,000 | 5 | 10 | 1 | 8 | 0 |
| Saved Blender file, 6,000 | 9 | 0 | 6 | 9 | 0 |

For standard GLB fits, the bananas, tree stump, road barrier, tea set and cake passed all checks. Together they went from **237,491 to 29,976 triangles** (7.92× smaller) and from **17,825,804 to 4,456,460 decoded map bytes** (4.00× smaller than the compiler controls). Their weakest independent view scored 0.98397. These reductions apply only to those five successes. The map figures exclude runtime overhead and never compare decoded memory to compressed source file size.

### When to retry through Blender

The [saved-file results](measurements/production-blend-windows.json) recovered four of the ten unsupported native models at standard settings. These were the transmission teacup, broken window, glass vase with flowers and mosquito in amber. The other six reached fitting but failed on cost or visual quality. Blender retained all five native successes. None of the nine native budget or visual refusals turned into a pass. Try Blender for unsupported imports first. Inspect the visual and resource diagnostics before retrying an evaluated native miss.

The broken window, glass vase and mosquito report approximate material lobes. Passing all five geometry checks does not demonstrate correct transmission or refraction. Original-color renders remain important even when no warning appears.

When opening ABeautifulGame, Blender retained 1,498,828 faces. The original GLB contains 244 duplicate index triples across four bishop instances. The harness independently counts distinct unordered index triples per primitive and instance when Blender's triangle count differs. A discrepancy that cannot be explained this way aborts the run. The report records both the compiler input triangle count and the removed duplicates.

## Timing scope

Native cold timing includes JSON encoding, process start, execution, exit and reply decoding. Ready timing uses a new worker per sample, starting after its capabilities handshake and ending at reply decode. Trial order alternates. Filesystem caches were left alone. Native memory is the OS process high-water mark including startup. Verification and cleanup run outside timing. Raw samples are keyed by transport and model. Report totals sum per-model medians.

| Native workload, three budgets per request | Cold median | Ready median |
|---|---:|---:|
| 14 models that reached fitting | 873.6 ms | 760.2 ms |
| 10 unsupported imports | 173.9 ms | 23.3 ms |
| All 24 models | 436.3 ms | 324.1 ms |

The largest native process reached 96.2 MiB cold and 96.6 MiB ready. For planning real builds use the first row. The overall median includes cheap refusals. The previous 200-model benchmark packs multiple models into a single invocation, so the two timing series cannot establish a compiler speedup.

The saved-file route imports each original GLB into factory-startup Blender, packs resources and saves a temporary file before timing. A single cold JSON request then fits the standard policy, including compiler startup, a fresh Blender launch, evaluation and reply decoding. Its median was **2.89 s** across 24 models. CarConcept took **130.63 s**, nearly half of the 261.90 s total. Its material baking makes it a useful optimization case. The stained-glass lamp took 30.79 s. These are single observations. Do not divide them by the native three-budget timings to claim a speed ratio.

For saved files only, `peak_bytes` samples the combined resident memory of the compiler and its descendants at approximately 10 ms intervals. The largest observed value was 1,374 MiB for ABeautifulGame. Short peaks may be missed and shared pages can be counted more than once. Scratch file hashes identify the exact saved inputs in this run. Re-saving a Blender project may produce different bytes even for identical source GLBs.

## Next experiments

- Six native imports stop at `KHR_materials_transmission`. Test explicit optical approximations against independent original-color renders before claiming support. The remaining four report diffuse transmission, emissive strength, texture transforms and a textured extension.
- All eight standard native visual refusals miss coverage even at their best IoU. The hydrant reaches 0.9481. The antique camera reaches only 0.6639. Inspect geometry, lighting-dependent foreground masks and material boundaries before tuning color.
- The drill press bottoms out at 6,320 triangles in the standard search. Measure seam-aware simplification and part consolidation against this case, retaining all five silhouette checks.

## Per-model results

The two native times cover one three-budget request. The last column covers one standard fit from a saved file, including Blender startup. Times are milliseconds. A short time on an unsupported row measures a diagnostic.

| Model | Triangles | Compact | Tight | Standard | Cold | Ready | Saved standard | Saved cold |
|---|---:|---|---|---|---:|---:|---|---:|
| `khronos-abeautifulgame` | 1,499,072 | Unsupported | Unsupported | Unsupported | 209 | 95 | Budget | 29,547 |
| `khronos-carconcept` | 213,347 | Unsupported | Unsupported | Unsupported | 196 | 32 | Budget | 130,630 |
| `khronos-sheencloth` | 115,200 | Unsupported | Unsupported | Unsupported | 176 | 13 | Visual | 12,355 |
| `ph-dead-tree-trunk` | 101,802 | Visual | Visual | Visual | 1,257 | 1,194 | Visual | 3,502 |
| `khronos-flighthelmet` | 94,722 | Unsupported | Unsupported | Unsupported | 257 | 111 | Visual | 3,853 |
| `ph-fire-hydrant` | 86,316 | Budget | Visual | Visual | 1,448 | 1,320 | Visual | 3,696 |
| `ph-chess-set` | 76,920 | Budget | Budget | Visual | 1,271 | 1,099 | Budget | 4,009 |
| `ph-book-encyclopedia-set-01` | 67,306 | Budget | Visual | Visual | 1,666 | 1,523 | Budget | 3,852 |
| `ph-tree-stump-02` | 62,345 | Visual | Pass | Pass | 566 | 454 | Pass | 1,971 |
| `ph-concrete-road-barrier` | 60,928 | Pass | Pass | Pass | 381 | 271 | Pass | 2,211 |
| `ph-drill-press-01` | 58,526 | Budget | Budget | Budget | 1,111 | 1,009 | Budget | 2,898 |
| `ph-spinning-wheel-01` | 52,023 | Budget | Visual | Visual | 1,083 | 962 | Visual | 8,373 |
| `ph-lion-head` | 47,214 | Visual | Visual | Visual | 664 | 558 | Visual | 2,217 |
| `ph-bananas` | 46,868 | Pass | Pass | Pass | 307 | 200 | Pass | 1,738 |
| `ph-tea-set-01` | 40,296 | Visual | Visual | Pass | 508 | 414 | Pass | 1,729 |
| `khronos-stainedglasslamp` | 35,132 | Unsupported | Unsupported | Unsupported | 212 | 81 | Visual | 30,790 |
| `khronos-diffusetransmissionteacup` | 28,184 | Unsupported | Unsupported | Unsupported | 168 | 14 | Pass | 2,087 |
| `ph-strawberry-chocolate-cake` | 27,054 | Visual | Visual | Pass | 491 | 377 | Pass | 1,653 |
| `khronos-scifihelmet` | 23,358 | Budget | Budget | Visual | 1,444 | 1,416 | Visual | 2,872 |
| `khronos-antiquecamera` | 20,066 | Budget | Budget | Visual | 539 | 424 | Budget | 2,009 |
| `khronos-potofcoals` | 18,223 | Unsupported | Unsupported | Unsupported | 122 | 14 | Visual | 2,559 |
| `khronos-mosquitoinamber` | 14,349 | Unsupported | Unsupported | Unsupported | 172 | 54 | Pass | 2,013 |
| `khronos-glassvaseflowers` | 14,036 | Unsupported | Unsupported | Unsupported | 118 | 7 | Pass | 3,025 |
| `khronos-glassbrokenwindow` | 987 | Unsupported | Unsupported | Unsupported | 120 | 5 | Pass | 2,310 |

## Independent checks for dense static meshes

Use the original, trusted, self-contained GLB even when the compiler went through a saved Blender file. Compare each selected module before removing temporary output. Group the policies for each source together. This keeps at most one source's five reference masks available for the next job.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/production_views.py -- jobs.json scores.json
```

Use a new destination. The input is a nonempty array of [mobile silhouette jobs](mobile-matrix.md#independent-mobile-silhouette-check), each with `id`, absolute `source` and absolute `module`. Supply `source_sha256` from the asset pin and `module_sha256` from the checked module. An optional `packet_sha256` checks the decoded packet against a separate expectation. The standalone script accepts the original three-field jobs for local controls. Unprovided digests identify the bytes observed and cannot establish their provenance.

Each valid output row repeats the ID and reports all three hashes, `source_triangles`, `module_triangles`, `directions`, `ious` and `passed`. The source count includes each visible mesh instance. A hash mismatch, malformed packet or failed import gives an `error` and no scores. Inspect every result even after exit zero. The checker verifies the module's embedded packet digest independently of the optional external hash.

### Scope

The check uses Blender 4.5's glTF importer, its own world-space geometry and the [mobile suite's projections and rasterizer](mobile-matrix.md#what-is-measured). A mesh stays indexed until a block of at most 32,768 triangles enters the five-view rasterizer. Combining block masks by union preserves two-sided opaque coverage. Source bounds include only points referenced by triangles. Each 512 × 512 view must independently reach 0.95 intersection over union. The module uses its original placement and scale. The source alone determines any edge-on replacement view.

All geometry counts as opaque, including glass, foliage cutouts and surfaces with translucent textures. This measures geometric coverage. It cannot verify materials, internal details, color, animation or actual device behavior. A visible change smaller than a pixel may escape detection. Asset imports and independent checks run outside compiler timings.

### Regression controls

On Blender 4.5.17 the WaterBottle module with 3,000 triangles matched the [five previous scores](mobile-matrix.md#local-control) exactly. Removing part of the bottle reduced the lowest IoU to 0.70008. Substituting the Lantern source produced 0.26902. A corrupted packet and individually substituted source, module and packet hashes yielded errors.

For a separate memory stress test, duplicate the WaterBottle mesh node in a scratch GLB so 225 nodes reference the same mesh at the same transform. Include all 225 node indices in the default scene. The importer counted 1,014,750 source triangles and all five scores exactly equaled the single-instance result. This checks block boundaries and overlap. The duplicate instances are excluded from the production asset count.

## Independent material checks on production scenes

Use this check to catch color and UV errors shared by a compiler's control and its reduced module. It reads a trusted, self-contained, static GLB through Blender 4.5 and reads the selected module directly. It does not need a compiler executable, its reference images or a running Studio.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/production_colors.py -- jobs.json colors.json --images review
```

Pass the same nonempty job array as [the independent silhouette check](production.md#independent-checks-for-dense-static-meshes), with an `id`, absolute `source` and absolute `module` per job. Supply `source_sha256`, `module_sha256` and optionally `packet_sha256` to check against trusted expectations. The embedded packet hash is always checked. Group jobs by source so successive budgets can share one source rendering. Keep inputs immutable throughout a run. Use fresh destinations. Omit `--images review` for JSON alone.

Read the output array in request order. Exit zero means the report was written. Every accepted row needs `passed: true`, five `colors` and five `ious`. A malformed module, unsupported input or digest mismatch yields `passed: false`, an `error` and empty score arrays. The optional images are numbered by zero-based job index and one-based view index. Each PNG shows the original, the module, and their absolute RGB difference amplified fourfold.

### Measurements

- Five orthographic views use [the mobile cameras](mobile-matrix.md#independent-mobile-silhouette-check), including the source-only replacement rule for an exactly edge-on surface. The source alone determines framing. The module retains its packed position, scale and UVs at its finest level.
- The source reader follows Blender's imported Principled base color, including constant factors, repeating sRGB byte images, affine UV transforms and nearest or bilinear sampling. The module reader uses the packed RGBA `ColorMap` and clamped bilinear sampling. Both filters operate on linear-light texels. Unsupported node layouts are errors.
- An independent CPU depth buffer selects the closest two-sided triangle at each pixel center on a 512 × 512 grid. Every view requires at least **0.95** silhouette intersection over union and at most **0.06** mean absolute error across the three normalized sRGB channels on pixels covered by both surfaces. A view with no overlap gets color error 1. Pixel-edge tie handling may differ from the separate scanline silhouette check. Keep both checks and the compiler's existing visual and resource gates.
- `scope` is `opaque_base_color`. The check deliberately treats glass and cutouts as opaque. `flags` lists declared material extensions, occlusion, emission and alpha concerns. The source's raw base color is compared with the delivered color map, so darkening from baked AO or color changes from emission approximations can register as errors. No light transport, physical surface response, antialiasing, mip selection, transparency, animation or Roblox device behavior is measured. Thin details and occluded changes can escape detection.

### Controls

Run `python -B scripts/test_production_colors.py` with Blender on PATH or `BLENDER` set to its executable. The test synthesizes a tiny textured GLB and a matching packed module independently of the compiler. It verifies tint, a texture transform, vertical orientation, repeated results and optional review images. It also checks that color replacement and UV changes fail while coverage stays unchanged, that deleting a triangle fails coverage, and that mismatched hashes produce errors. No download is needed.
