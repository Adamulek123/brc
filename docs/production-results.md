# Mobile production results

## Native visual reliability · revision 4

**18 of 24 standard mobile candidates passed every independent view**, up from 14. These are regression results on known assets. Each model had at most 6,000 triangles, 24 runtime mesh parts, 1,310,720 decoded map bytes and 3,200,000 packet bytes. Each view required at least 0.95 silhouette overlap and at most 0.06 mean absolute RGB error. A single miss fails the corresponding group.

| Same standard budget and independent tests | Revision 3 | Revision 4 |
|---|---:|---:|
| Within all four resource limits | 24 | 24 |
| All five silhouettes | 23 | 24 |
| All five silhouettes and base colors | 22 | 23 |
| All six Cycles lighting views | 15 | 19 |
| All independent checks | 14 | 18 |
| Default fit and all independent checks | 6 | 8 |

[The diagnostic](measurements/production-v4-diagnostic-windows.json) tests the first candidate that fits the budget, even if the compiler would reject its appearance. Lighting improved from 106 to 115 passing views out of 144. ABeautifulGame, FlightHelmet, PotOfCoals and Strawberry Chocolate Cake now pass all six. Correcting normals after bevel collapse and accounting for the reflecting layer beneath a clear coat helped retain highlights. No previously passing lighting view failed.

The [default fit](measurements/production-v4-windows.json) uses the original brightness cutoff. After five-view verification, 5 compact, 7 tight and 11 standard fits passed. No previously passing fit was lost. Of the 11 standard passes, CarConcept, GlassBrokenWindow and GlassVaseFlowers missed at least one Cycles view. Ten independently passing candidates were rejected by the default control.

The [separate coverage run](measurements/production-v4-coverage-windows.json) used [rasterized coverage](fit-glb.md#check-dark-surfaces) for the compiler control. All 24 standard assets passed that internal check. After independent shape and color testing, 7 compact, 13 tight and 23 standard fits passed. All 24 standard module hashes matched the diagnostic. A fresh client probe rebuilt the 18 independently passing modules with matching packet and module hashes. Each of the six remaining assets was refused before generating a probe when the lighting report was required. This measures offline reconstruction. No new Roblox Studio or device captures were taken.

### Remaining misses

| Asset | Failing comparison | Worst error |
|---|---|---:|
| SheenCloth | Base color | 0.151 |
| CarConcept | Relighting | 0.109 |
| GlassBrokenWindow | Relighting | 0.284 |
| GlassVaseFlowers | Relighting and lit coverage (0.875 IoU) | 0.138 |
| MosquitoInAmber | Relighting | 0.167 |
| StainedGlassLamp | Relighting | 0.207 |

SheenCloth repeats a high-contrast pattern 30 times and has separately scaled occlusion. An experimental tiled reparameterization reduced the worst error to 0.101 at 5,999 triangles. It still missed the limit and was excluded. All five lighting misses use transmission. The current material approximation and Cycles reconstruction cannot reproduce full refraction, volume absorption and view-dependent highlights. Alpha blending alone also lost silhouette coverage in exploratory renders. StainedGlassLamp's 5,936-triangle model now retains enough small solids and patterned panels to reach 0.95036 overlap and 0.05864 color error in the five opaque views. Its margin is small.

### Reproduce the strict comparison

Use the [corpus setup](#reproduce) below and fresh report names. These Windows runs used Blender 4.5.17, HIP and the same release executable. Timings came from concurrent validation with one trial per transport. They do not measure speedup.

```sh
python scripts/production_suite.py target/release/brc .local/production/default4.json --colors --trials 1
python scripts/production_suite.py target/release/brc .local/production/coverage4.json --colors --trials 1 --coverage-control
python scripts/production_diagnostic.py target/release/brc .local/production/light4.json --lit --require-all
python scripts/production_client.py target/release/brc .local/production/coverage4.json check-light4 ph-drill-press-01 --lighting-report .local/production/light4.json
python scripts/test_production.py
```

The first three commands save reports and exit 1 for the recorded misses. The fourth verifies one passing standard module and prepares an unpublished probe. With `--lighting-report`, all requested assets must match the measured binary, corpus, renderer, budgets, views and module identities. The final command audits the committed reports offline.

## Revision 3 native run

**22 of 24 standard-budget candidates passed five independent shape and base-color comparisons, up from 18.** The compiler still accepts 10 of 24 through its normal fit and independent verification. Its lit comparison rejects 14 before publication. All 24 have at least one candidate within the four resource limits. The same 24 assets were used during development, so these results measure regression coverage.

| Standard mobile checks | Previous | Current |
|---|---:|---:|
| Within all resource limits | 24 | 24 |
| Five independent silhouettes | 22 | 23 |
| Five silhouettes and five base-color views | 18 | 22 |
| Normal fit including its lit check, followed by independent verification | 10 | 10 |

The [native report](measurements/production-v3-windows.json) includes the regular compact, tight and standard runs. Those passed 3, 7 and 10 assets respectively. Cold and ready workers agreed on output. Timings are a single trial under concurrent load. The [diagnostic report](measurements/production-v3-diagnostic-windows.json) separately examines the first standard candidate that fits the resource limits. It uses temporary modules and never publishes one. Both reports use the same release executable. See [fit](fit-glb.md) for the allocation rules.

- ABeautifulGame went from 1,499,072 to 5,978 triangles. Limiting the share of the budget spent on broad flat surfaces raised the worst silhouette overlap from 0.917 to 0.951. The cutoff is 0.95.
- Less filtering and filling unused atlas space reduced worst-view color error on Chess Set from 0.0685 to 0.0429, Book Encyclopedia Set from 0.0675 to 0.0542 and AntiqueCamera from 0.0793 to 0.0593. The limit is 0.06.
- SheenCloth retained the silhouette but lost the fine repeating pattern (0.151 color error). StainedGlassLamp lost detail in the silhouette (0.926 overlap) and color (0.151 error). The opaque comparison cannot measure refraction.
- Drill Press had 0.739 overlap by brightness and 0.985 by covered samples. The latter counts rasterized subpixels, including dark surfaces. Only StainedGlassLamp missed the coverage threshold on its first eligible standard candidate. Use `brc explain` to distinguish coverage loss from a lighting mismatch. This diagnostic leaves the original gate unchanged.

### Revision 3 independent relighting

The [optional lighting test](verify-asset.md#check-lighting) ran on every standard diagnostic candidate. It compared 144 pairs of Cycles renders across three orientations and two light strengths. **15 of 24** passed all six comparisons. **14** also passed all five geometry and base-color views. These results measure Blender reconstructions. The opaque approximation is especially limited for glass and transmission.

| Independent shape, color and Cycles checks | Fit accepted | Fit rejected |
|---|---:|---:|
| Passed | 6 | 8 |
| Failed | 4 | 6 |

Eight rejected candidates passed every independent test, including Drill Press, Dead Tree Trunk and the encyclopedia set. Four accepted modules missed at least one additional lighting comparison. These were Strawberry Chocolate Cake, GlassBrokenWindow, GlassVaseFlowers and PotOfCoals. The ten accepted module hashes match the diagnostic candidates. A single internal lit view is insufficient for either diagnosis or release testing. Keep both sets of results and inspect the target in Roblox.

In the diagnostic JSON, `lit_gate_evaluated: false` describes the skipped internal fit check. `independent_only` records geometry and base color, and `cycles.passed` records the separate six-view check. The [gallery](gallery/README.md) shows a different experiment on four licensed assets.

## Previous release candidate and saved Blender comparison

**10 of 24 native standard fits passed all offline gates**, up from five in the [original benchmark](production.md). The saved Blender route passed nine, including CarConcept, which the native route rejected. Across both routes 11 distinct models passed at standard quality. Start with native GLB for static assets. If its fit fails, check whether a saved Blender export handles the material better before increasing the budget.

| Route | Original passes | Current passes | Over budget | Lit view failed | Independent color failed |
|---|---:|---:|---:|---:|---:|
| Native compact | 2 | 3 | 5 | 16 | 0 |
| Native tight | 3 | 7 | 4 | 13 | 0 |
| Native standard | 5 | 10 | 0 | 14 | 0 |
| Saved Blender standard | 9 | 9 | 1 | 13 | 1 |

Every row covers the same 24 public sources. The original native importer rejected ten assets as unsupported. The updated importer could evaluate all 24. Transmission, clearcoat, sheen and emission are approximations. The checks cannot establish refraction or exact lighting in Roblox. See [material behavior](generation.md) and [Blender sampling](#tiled-textures-in-blender-exports).

The original resource limits and lit-view criteria still apply. The lit view compares each fit with a high-detail 512px control generated through its own route, so importer changes can change both. The new suite also requires [five independent color and coverage checks](production.md#independent-material-checks-on-production-scenes) alongside the original five geometry checks. A failed gate counts once at the first rejection. Saved Blender gained CarConcept and lost MosquitoInAmber. SheenCloth cleared the lit check and failed the new color check with a worst-view error of 0.163 against a 0.06 limit.

The ten passing standard native inputs went from 385,237 to 54,633 triangles in aggregate, a 7.05× reduction. Their atlas payloads went from 38,797,328 decoded RGBA bytes in the controls to 9,699,344 bytes, a 4× reduction. Those figures exclude rejected assets. They describe the module contents, not total client RAM.

## Diagnose a rejection

The [independent diagnostic](measurements/production-diagnostic-windows.json) tests the first candidate that fits the standard resource limits. It uses `budget_only` in a temporary directory, removes the modules afterward and never marks them ready to ship. This candidate may differ from one selected by the normal search.

- All 24 candidates fit 6,000 triangles, 24 mesh parts, 1,310,720 decoded map bytes and 3,200,000 packet bytes.
- 22 passed all five silhouettes. ABeautifulGame and StainedGlassLamp had minimum IoU of 0.917 and 0.926. Inspect disconnected pieces and silhouettes before reducing these further.
- 18 passed both silhouette and base color. Chess Set, Book Encyclopedia Set, AntiqueCamera and SheenCloth lost too much base-color detail despite passing silhouettes.
- A lit-view failure can still occur on a good silhouette. The compiler segments lit foreground at a brightness threshold. Dark areas can cross that threshold as textures and normals change. Inspect the render and lighting before blaming geometry.

## Studio client checks on the previous build

**20 of 20 visible runs met the frame budget.** None of the 121 window checks found Studio minimized. The slower intervals in the background run show why keeping the window visible matters for this measurement.

| Studio preset | Original successful mounts | Current successful mounts | Current worst model p95 | Background runs within budget |
|---|---:|---:|---:|---:|
| Samsung Galaxy A06 | 4/5 | 10/10 | 18.02 ms | 3/10 |
| iPhone 17 Pro | 4/5 | 10/10 | 18.18 ms | 0/10 |

The [client measurements](measurements/production-client-windows.json) cover every passing native standard module in each build. Both runs use an unpublished local Studio Play client on Windows with the Samsung Galaxy A06 and iPhone 17 Pro device presets. Each successful mount contributes 120 frame samples. A p95 frame interval at or below 33.33 ms meets the 30 FPS budget. The memory counters cover the whole process. Device simulation changes viewport and input behavior. It cannot establish physical mobile GPU speed, memory capacity, thermal performance or visual parity.

The original tea set used ten runtime meshes and failed editable mesh allocation on both presets. The new one uses a single mesh. Bananas went from five meshes to one. The new probe also includes five more complex assets. Compare specific models rather than adding up these two different workloads.

The first ten-model probe timed out before it could record a complete profile. A longer run recorded all mounts. Windows reported a minimized Studio window during that run, with frame intervals near 67 ms across otherwise different assets. Its readings are retained as `background`. A separate session replayed the byte-identical place while sampling the window state every 500 ms. Each module was inspected against its recorded packet and module hashes before assembly. The raw report hashes identify the original files on Windows and the LF-normalized hashes support verification after Git checkout.

## Reproduce

Follow the [source preparation steps](production.md). Use a release build, set `BLENDER` to Blender 4.5, and give each command a fresh output path. Use `target/release/brc.exe` on Windows.

```sh
python scripts/production_suite.py target/release/brc .local/production/native.json --trials 1 --colors
python scripts/production_suite.py target/release/brc .local/production/saved.json --trials 1 --colors --saved-blend
python scripts/production_diagnostic.py target/release/brc .local/production/diagnostic.json --lit
python scripts/test_production.py
```

For Studio, build a local probe from a trusted native report made with the same executable. The example uses two of the recorded models. Pass all passing standard model IDs to reproduce the full set.

```powershell
python scripts/production_client.py target/release/brc.exe .local/production/native.json production-check ph-bananas ph-tea-set-01
$probe = & scripts/client-session.ps1 Start -Run production-check
```

Use the registered `ClientProbe-<RunId>.rbxlx` with [the client runner](../scripts/relight_client.js), the exact session ID, run name and presets `samsung_galaxy_a06` and `iphone_17_pro`. Keep the window visible. Always stop that specific lease with `& scripts/client-session.ps1 Stop -RunId $probe.RunId` when done. Avoid benchmarking with other workloads active.

The first two commands return 1 for the recorded misses. The diagnostic returns zero on complete measurements regardless of visual results. The last command audits the checked-in reports offline. The [native](measurements/production-v2-windows.json) and [saved Blender](measurements/production-v2-blend-windows.json) reports contain raw samples, per-asset outcomes, build hashes and budgets. Native cold and ready workers independently generated matching results. This validation used one trial per transport with concurrent workloads on Windows. Do not infer a speedup from its timing samples. Native peak working set and sampled Blender process-tree memory have different scopes.

## Tiled textures in Blender exports

The Blender bridge can evaluate repeated and transformed file textures directly
while building the PBR atlas. The compiler reports `sampled_uv_texture` for each
material using this path. An individual material can also report `cycles_bake`
when a different channel needs Blender's shader evaluator.

The bridge recovers source UVs from each material's normalization bounds, then
applies a Point Mapping node's scale, rotation about Z and translation. The
optimized path accepts unmodified mesh users with matching UVs, flat repeating
byte images up to 4096 pixels per side, Channel Packed alpha and sRGB or
Non-Color data. Unsupported transforms, projections, image types and UV
dependencies on this path fall back to Cycles. Combined lighting still uses
Cycles.

Closest filtering preserves hard texel boundaries. Linear filtering wraps
neighbors at seams and converts RGB to scene-linear values before interpolation.
Where a target texel spans more than two source texels along a mapped axis,
the bridge averages four bilinear samples before applying alpha cutoffs. This
reduces aliasing on repeating textiles. It can still miss subpixel details and
does not reproduce Cycles' per-face bake coverage or margin dilation. Each
profile samples the original image independently, with up to 8 MiB of
request-local storage for smaller tiles. The working set also includes Blender's
image and a float RGBA readback.

Transmission, coat, sheen and emission remain approximations in the exported
maps. Check `material_audit` and `approximate_lobe` diagnostics before treating
a visual pass as sufficient. A silhouette check alone cannot certify these
effects.

### Verification

Run from the repository root with Blender 4.5 on the path.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/test_uv_atlas.py
```

With the production Khronos inputs downloaded, add `-- --production`. This
packs and reopens CarConcept, StainedGlassLamp, SheenCloth, GlassBrokenWindow
and GlassVaseFlowers. It compares grouped and standalone 64-pixel atlas bytes
and verifies that optical warnings survive. The synthetic checks use an
independent scalar sampler, including mirrored coordinates, rotation, wrapping,
minification and alpha cutoffs. Use the full saved-project benchmark separately
for geometry, resource limits and view scores.
