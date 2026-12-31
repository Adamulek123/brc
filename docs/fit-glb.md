# Fit a GLB or Blender scene to a mobile budget

For explicit limits on a static GLB, start with the example below when the scoring method is open. Choose coverage before testing to avoid treating dark surfaces as background. Preserve a specified method, external reference and every cap throughout a comparison. Static GLB fitting and packet verification need only the kit.

## Export a static GLB

For one prop, `brc optimize prop.glb --json` prefers a static GLB. It uses the project’s standard limits or the built-in mobile limits if there is no `brc.json`. A `--plan` reports `format: "auto"` until BRC evaluates the source.

- If the build selects `glb`, verify the exported file. If it selects `module`, read `result.format_reason` and use `result.selected.module`. A Blender fit captures only the saved frame. Use a [frame range](scenes.md) for motion.
- Targets and profiles keep automatic selection across the CLI, JSON and MCP. For a [folder of props](project.md#deliver-a-folder-for-studio), `optimize DIR` chooses per model. The lower-level `fit` command still defaults to a module. Add `--format auto` to opt in.
- Choose `--format module` for a module preview. To require a GLB under the mobile limits, run the following commands.

```sh
brc optimize prop.glb --target roblox-mobile --format glb --json
brc verify "PATH" --sha256 "DIGEST" --json
```

On success take `PATH` and `DIGEST` from `result.selected.glb` and `result.selected.glb_sha256`. BRC writes local files. **Studio’s [3D Importer](https://create.roblox.com/docs/studio/importer) can create cloud mesh and image assets even with Upload to Roblox unchecked.** Only import with permission to create those assets. Check scale, pivot, shading and fine detail before duplicating an authorized import. For a [local preview](runtime.md#preview-a-module), use `--format module` and skip the importer.

For GLBs, `verify` reports the minimum, maximum and dimensions in meters along X, Y and Z under `result.bounds`. Use these to spot a scale or placement change before importing. `result.glb_textures` lists embedded PNG sizes and decoded RGBA8 costs per map. Packed metallic and roughness channels share one image. Uniform factors cost no image bytes. These totals describe the file and exclude Studio and GPU overhead.

- GLB export requires opaque, non-emissive geometry. For a trusted Blender 4.5 scene, apply animation, constraints and modifiers referencing other objects to a static copy first. Use one material output for all renderers. Auto keeps scene lights in a module. Explicit GLB export omits the lights and reports `ignored_lights`.
- Realize instances, apply Geometry Nodes and match render and viewport modifiers before fitting. Auto stops if either output could omit that geometry or a GLB has multiple scenes without a default. Animated GLB input still requires Blender. A failed import, budget or visual check never triggers a retry in a different format.
- By default, BRC can combine parts and bakes transforms relative to the scene origin in meters. To keep object pivots, hierarchy and mesh links from a static GLB, use [`--format glb --preserve-structure`](glb-structure.md). Varying base color, normal and metallic/roughness maps are embedded. Uniform channels can use factors.
- The same triangle, part, decoded RGBA and equivalent packet limits apply in both formats. The packet cost is calculated without writing a module. `selected.glb_bytes` gives the actual file size. Neither figure measures runtime device memory.
- The visual gate checks the fitted scene before encoding. `verify` checks the exported structure, geometry, material bindings, embedded PNGs and optional digest. Reimport to check appearance independently.

## Switch prop quality during play

**Experimental, opt-in.** Keep the single native GLB workflow above for ordinary props. For an in-game quality menu, run `brc variants Props --json` on a folder of up to 64 static GLBs, or pass one GLB or trusted saved `.blend`. Folder builds flag Blender files for individual review. Use `--plan` to check paths and budgets without building. A valid plan has a null gate and cannot certify material support.

Low, Medium and High default to `compact`, `tight` and `standard` (1,500, 3,000 and 6,000 triangles, 96, 512 and 1,280 KiB of decoded maps). If you have `brc.json`, its profiles govern all four limits per prop. Select alternatives with `--low NAME --medium NAME --high NAME`. Every cap must stay level or increase. BRC shares identical sources and reuses a verified model whenever it fits the next smaller budget.

**Native tier import is experimental and unverified.** [Local Play checks](release-readiness.md#local-quality-tier-checks) used client-built meshes with UVs and base color. Separate checks used server templates for replication and fallback. They do not establish native import scale, pivots, transparency, full material appearance, device frame rate or memory use. Keep source files and external maps stable during a build.

1. Open `result.directory`. Check `variants.json` for asset IDs, costs, visual warnings and missing tiers. Exit 1 means partial results. Inspect each rejected tier's `diagnosis` and candidates or the asset's `error`. Only rows with a `model` enter the catalog. A failed tier can use a lower approved tier. Without one, the visual is absent. Check Low before shipping.
2. Verify each distinct `Import/<model>.glb` with `brc verify PATH --sha256 DIGEST --json` using the tier's `sha256`. Insert `BRCQuality.rbxmx` into ReplicatedStorage. **Only with permission to create cloud assets**, import these GLBs as separate Models at the same scale with **Set Pivot to Scene Origin** enabled. Keep the filenames without `.glb` as Model names. Move the Models together under the BRCQuality ModuleScript. Keep only trusted, cloneable static templates there.
3. Tag each anchored gameplay Part `BRCProp`, set a string attribute `BRCAsset` to its ID from the manifest, and optionally set `BRCGroup`, e.g. `Market`. Use a transparent Part with your own collision settings at the intended pivot. Duplicate this anchor to place copies. Only the client visuals change.
4. Paste `QualityMenu.client.luau` into a LocalScript in StarterPlayerScripts for a working menu, or connect one controller to your own UI.

```luau
local Quality = require(game.ReplicatedStorage:WaitForChild("BRCQuality"))
local quality = Quality.start("Auto", {
    maxSwaps = 2,
    maxCachedTemplates = 4,
    distance = {medium = 80, low = 160, hysteresis = 8}, -- studs, optional
})
quality:SetQuality("Medium")                       -- scene
quality:SetQuality("Low", "Market")               -- group
quality:SetQuality("High", workspace.Counter)     -- tagged Part
local actual, requested = quality:GetQuality(workspace.Counter)
quality:SetQuality(nil, workspace.Counter)        -- inherit group again
quality:SetQuality("Auto")                        -- resume scene adaptation
-- Call quality:Destroy() when removing this system.
```

Prop overrides take precedence over group and scene settings. Explicit Auto follows the performance estimate even under a manual parent. `GetQuality()` returns the scene target. `Changed` signals scene target changes. For an anchor, the first return is the mounted tier (possibly nil), the second is the requested tier after the last distance scan, before fallback. Overrides and template changes take effect over multiple heartbeats.

Auto starts at Medium, ignores the first three seconds and isolated frames over half a second, then requires two slow two-second windows below 27 FPS or four above 48 FPS. Each change has a six-second cooldown. The sample menu calls `Quality.start()` with distance selection off. To enable it use the options above in that call. Only Auto props use distance as a ceiling. At 80 studs this example caps detail at Medium, at 160 at Low. Moving back in, cross below 152 and 72 studs to restore detail. Use a positive hysteresis smaller than both the medium distance and the gap between distances. The controller samples camera position every 0.2 seconds. Without a camera, only the frame estimate applies.

On re-export keep paths relative to the same input folder. For single-file builds the filename alone determines the ID. Replace the module and reuse imported Models with matching names. Changed bytes get new names. Remove obsolete templates. Replace a whole Model when changing meshes or materials in place. In Play, check each tier at the same camera angle, then remove High and confirm the prop falls back to Medium or Low. The menu shows the scene target. Use `quality:GetQuality(anchor)` for the actual tier.

### Work and memory limits

- Each client keeps one noncolliding visual per active anchor. A circular scan visits up to 64 anchors and switches up to `maxSwaps` (1–4, default 4) per heartbeat. The 1 ms time limit is soft. One clone or fallback can take longer. Initial tag and name indexing, movement, removals and teardown run outside this budget.
- Model preparation starts on demand. Anchors using the same imported Model share a sanitized clone source. A tier change that resolves to the same unchanged Model keeps the mounted instance. Missing, duplicate or empty templates fall back downward. Use a whole Model replacement to refresh property-only edits.
- The controller retains at most `maxCachedTemplates` detached Models (0–16, default 4) and 256 descendants in total, evicting least recently used copies first. Oversized copies mount directly. Set the limit to zero to disable caching. `quality:TrimCache()` frees cached copies while preserving mounted visuals. `quality:GetStats()` reports pending visits, switches, preparations, hits, evictions and retained counts. `quality:Destroy()` disconnects listeners and destroys owned copies.
- These are instance counts. [ReplicatedStorage](https://create.roblox.com/docs/reference/engine/classes/ReplicatedStorage) replicates **all** imported templates. Roblox controls downloads and content residency. Use single imports when the whole library would be too costly.

For offline regression checks run `lune run tests/test_quality.luau --bench` from the checkout. This uses simulated signals. For a separate Studio check, an operator can insert just the generated module in ReplicatedStorage in an empty unsaved place, keep the camera still and run [the Edit fixture](../scripts/test_quality.luau) from the command bar. It creates temporary synthetic MeshParts and 100 anchors, drives fixed frame intervals and cleans up. No GLB import or Play session is needed. In an authorized client test with your assets, check menu interaction, replication timing, imported scale, pivots, appearance and device performance.

## Review a module

**For a visual review**, inspect the compiled module. The control image alone cannot show lost detail. After a successful fit and `brc verify`, run the [five-view comparison](verify-asset.md) on a self-contained GLB with the actual module path. Inspect the five strips and report visible defects, including on a pass.

```sh
python -B BRC/review/compare_glb.py prop.glb runs/fit-example/Scene.rbxmx review-01
```

The kit's `blender/` directory contains bridge scripts only. The comparison finds a local Blender 4.5 executable through `BLENDER` or PATH. Leave an existing installation setting intact. If unavailable, report the single-view scope and which checks remain.

For static GLBs with rounded trim, shallow ridges or stamped details, try `--adaptive --bake-normals` with the original budget. JSON and MCP fit requests use `"adaptive": true, "bake_normals": true`. The top-level flag records the request. Look for `baked_detail_normals` in the selected issue counts to confirm that pixels actually changed.

The compiler transfers shading from the original mesh to eligible opaque texels of the reduced surface. It skips ambiguous UV overlaps, distant samples and unsupported layouts. The existing normal texture is rotated into the corrected orientation. A uniform map may grow to a full tile and hit a byte limit. A normal map cannot restore a silhouette, fill holes or recover unreadable text. Use [quality search](quality-search.md) to compare all three strategies and [local detail checks](detail-scoring.md) for individual features.

Adaptive glass can report `glass_specular_proxy`. For eligible transmitting surfaces this uses the metalness channel to approximate the share of light reflected instead of diffusely scattered. The generated value is a rendering approximation. Do not interpret it as the source metalness or accurate refraction.

## Review adaptive decisions

The mobile optimizer makes these decisions from the source geometry and materials. The independent camera views and reference images are used only for evaluation.

- **Cutout glass.** `reflective_cutout` reserves alpha for the holes in a masked sheet. The surviving pixels reflect light and can hide objects behind the pane. Check against a background that matters to the scene. Clear sheets and tinted volumes use separate approximations for reflected light and absorption. Curved glass can still look too bright.
- **Hollow glass.** Check `selected.decisions.hollow_glass` and the `hollow_glass_proxy` issue. Clear vessels can use [separate inner and outer wall shading](optics.md#glossy-panels-and-thick-vessel-bases). For [uniform tinted walls](../scripts/material_fidelity/README.md#uniform-tinted-walls), `thickness: "uniform"` means BRC split one wall's opacity across two interfaces without moving geometry. The part keeps its original face culling. Inspect the rim from above, look through the side at an object behind the glass and check the foot against light and dark backgrounds. Refraction and internal reflections remain approximations.
- **Emission.** Check `selected.decisions.review_emission` on surfaces with different base and glow hues. Strong, constant emission on plain opaque dielectrics can use a mask fitted to the encoded tint. The two hues still share one color map. Compare the surface with and without lighting.
- **Repeated fabric.** `periodic_texture` preserves the phase of a repeated pattern across triangle edges. An eligible single-material opaque sheen mesh can also report `periodic_surface_fit` when the optimizer redistributes triangles over the surface. Ambiguous overlapping charts skip the surface fit. Check `sheen_roughness_only` and `ignored_occlusion` for lost layer color or an independently mapped occlusion texture.
- **Coated metal.** The optimizer redistributes some colored metal response to approximate the neutral coat reflection. It can soften unresolved normal detail. A single roughness value cannot reproduce both highlights independently.
- **Small attachments.** The reducer compares projected area loss before accepting extra anchors. Raised labels and their backing faces keep dedicated constraints because even a small change in depth can hide lettering. Check those details close up.

Static GLBs also support [adaptive fitting and independent quality search](quality-search.md). Use these when preserving small features matters more than a single fast conversion.

Use [the quick start](quickstart.md) with `--format module` for a trusted static GLB or the saved frame of a `.blend` file. Use [scene import](scenes.md) for animation, rigs, unusual shaders and explicit frame ranges.

```sh
brc fit prop.glb --adaptive --coverage-control --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --plan --json
brc fit prop.glb --adaptive --coverage-control --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --brief --json
```

These example limits apply to the selected fit. Get the policy from the game. Keep source files and adjacent images stable during a request. Use a writable work directory. There is no publishing step.

1. Preflight checks options, paths and any provided reference. It makes no writes and cannot guarantee source compatibility, Blender availability or quality.
2. The native GLB importer decodes once per fit. Blender runs headless once and shares evaluation across the requested atlas sizes. It leaves extraction stages under `runs`. A fit can stop early during compilation even though Blender already painted the atlases.
3. The default control is a 512px atlas, one level and a high triangle target of two million. This checks loss from reduction within the compiler. It can share importer errors with every candidate. Supply `--reference expected.png` to replace it with an approved opaque 256×256 PNG on black matching the first lit camera. Use `--budget-only` only when a visual verdict is explicitly unnecessary.
4. Candidates use 256, 128, 64 and 32 pixel atlases in that order. The target starts at the caller's triangle ceiling, then halves and quarters with a floor of 16. The maximum is 6,000. Duplicate targets are removed. Atlas sizes without room for all materials are skipped. The search favors geometry and stops at the first passing variant. This finite search does not establish that no other configuration could fit.
5. The compiler checks actual triangles and runtime mesh chunks, decoded RGBA map bytes, then serialized packet bytes. Null cost means an earlier check ruled the candidate out. The packet excludes the XML and runtime code. The optional part limit counts runtime chunks including splits at 16,000 triangles per mesh. Resource-eligible candidates must also clear first-view silhouette IoU ≥ 0.95 and foreground color error ≤ 0.06 when scored. A miss produces no deliverable.
6. Read `result.selected.module` or `result.selected.glb` relative to the working directory. Report actual costs, visual status and issue codes. Look in the evidence directory for the complete manifest. Brief responses keep the winner under `selected` and only earlier misses under `candidates`. Full responses include the winner in both. `resource_passed` means at least one candidate met every resource limit. A null visual gate means unscored.

| Exit | Agent action |
|---|---|
| 0 | Report the read-only plan or the selected profile, costs and output path. |
| 1 | No candidate passed. Inspect violations, metrics and the suggested next step. Preserve caller limits. |
| 2 | Correct paths, malformed options or unsupported input. If static import fails, open the asset in Blender and save a .blend copy for evaluation. |

For several assets or multiple budgets, [group GLB fits](agents.md#fit-an-asset-pack). For repeated saved-frame builds, [keep Blender open](agents.md#repeat-blender-fits) when the host can retain the idle scene.

## Check five source views

Use `brc optimize prop.glb --target roblox-mobile --multi-angle --json` or add `--multi-angle` to a static GLB fit. The option requires a generated lit control and conflicts with `--fast`, `--budget-only` and `--reference`. The default remains one lit view.

Candidates that pass the budget and lit check must also match the decoded GLB in five 512×512 orthographic views. Each needs silhouette IoU ≥ 0.95 and mean absolute sRGB error ≤ 0.06 over shared pixels. Black counts as covered. The plan lists directions and fixed fallbacks for empty edge-on projections. A failed view stops that candidate before output. Its direction and scores appear in `multi_angle.views` on the candidate and in the manifest comparison.

These extra CPU renders treat surfaces as opaque and compare base color. They share the importer and its texture limits. Use the [independent verifier](verify-asset.md) for sign-off and inspect transparency, lighting and fine detail separately.

## Check dark surfaces

The default lit comparison estimates foreground by brightness. On a dark asset a small change in shading can move many pixels across that cutoff. Use `--coverage-control` on `brc fit` or `"coverage_control":true` in a fit request to measure the silhouette from the renderer's four covered samples per pixel. Choose the comparison method before testing. This option requires an automatic control and conflicts with both `reference` and `budget_only`.

The alternative requires IoU ≥ 0.95 and lit RGB error ≤ 0.06 over the coverage union. It uses the smaller covered count for intersection, the larger for union and weights each pixel's absolute color error by the union count. The report names the method in `visual` and retains the original brightness verdict under `brightness` for each scored attempt. A control without visible foreground still fails validation. Partial transparency counts as geometric coverage. Check the [independent views and lighting](verify-asset.md) before relying on a fit, especially for transmissive materials.

## How static fitting handles a tight budget

For multi-object fits the default allocation uses 75% source triangle count and 25% world-space surface area. With eight or more objects and a reduction of at least 64×, fit allocates by area alone, capping each object's weight at 4.5 times the median positive area (upper median for even counts). This protects smaller objects when a single large panel dominates the scene. Small groups retain a floor. A stalled reduction can retry from the original mesh with lower normal weights and higher geometric tolerance while protecting UV seams and checking extent. For overruns up to 25%, fit can redistribute the target up to three times before trying a smaller profile. Look for `redistributed_budget` in the issues.

On the native GLB fit route, shorter columns of the material grid stretch vertically to use spare atlas space. Each tile retains a two-pixel gutter. Fit filters color textures less aggressively to preserve details through the second sampling step on the mesh. The atlas size and byte ceilings stay fixed. For an independent check of a module against its GLB, use the [five-view verifier](verify-asset.md) from a source checkout.

For static fits, collapsed bevels can leave normals pointing away from the simplified face. When area-weighted alignment falls below 0.9 on a reduced part, the compiler recalculates its normals with squared face-area weights and keeps split vertices separate. A native GLB fit also approximates the substrate and clearcoat reflections with a single roughness value. This cannot preserve two distinct highlights.

Two issue codes identify additional approximations on dense assets.

- `component_proxies` identifies clusters of small, closed, untextured solids reduced with double-sided geometry. Inspect the result from multiple directions, especially at close range. Large, flat, open and irregular components fall back to ordinary simplification.
- `paired_uv_panels` identifies a transmissive, emissive mesh with opposed regular grids and similar sampled color and opacity. The compiler shares paired texture coordinates, simplifies columns together and reserves extra atlas and triangle space for patterned surfaces. It preserves the surface tint and uses the emissive mask for intensity. Subtle inner-face variations, secondary materials and rim detail can lose fidelity. This does not model refraction.

If the part cap is exceeded and the atlas is fully opaque, fit can combine static parts with the same material and sidedness up to 16,000 triangles per combined part. A merged part retains the first name and has coarser culling. Look for `merged_static_parts`. Use a normal direct export when you need separate objects. The [mobile matrix](mobile-matrix.md) checks the selected module against the original GLB from five angles.

## If nothing fits

On exit 1, `result.recovery.failures` cites an example candidate for each failed check, including the measured value, applicable limit and action when available. Auto detail can enforce a lower triangle limit at an intermediate step. Read the candidate index before combining findings. Null costs are unmeasured.

For a static GLB, add `--probe-recovery` to `fit` or `optimize` (JSON or MCP `probe_recovery: true`). Only a refusal triggers probes. They try at most two explicit configurations, up to four atlas sizes each, stopping at the first pass per configuration. Smaller meshes can lose outlines. Using source normals can flatten fine relief. The original caps and scoring mode still apply, including unscored drafts. Trials retain manifests and never write modules.

The original request still exits 1 with no selection. `smallest_tested_pass` ranks passing trials by measured packet bytes only. It makes no claim about untested configurations. If `recovery.retry` is present, pass that JSON object to `brc --json -` in the same project with unchanged inputs. It uses explicit fit limits, so recheck the project policy if it changed. Check the new verdict and verify the selected file. A null retry means no tested alternative is offered.

If a probe stops early, `recovery.probe_error` explains why. The status is `probe_error` unless an earlier trial passed. In that case the status stays `tested_pass` and the measured retry remains available.

| Symptom | Next action |
|---|---|
| Too many triangles or parts | Inspect hard edges, UV seams, disconnected pieces and material boundaries. Simplify a copy upstream. Merge compatible static pieces only after checking pivots, materials and culling. |
| Large textures | Reduce atlas dimensions or remove unused channels at the source. Halving each dimension quarters a full-size map's byte count. |
| Large packet | Inspect vertex duplication, maps and animation samples. The packet excludes the XML wrapper and runtime. |
| Visual miss | Compare the first failed view with full detail. Preserve thin features or texture detail and rerun. The static thresholds are silhouette IoU ≥ 0.95 and foreground color error ≤ 0.06. |
| Compiler peak too high | Try a single profile and downsize source images before import. Output budgets do not cap import memory. |

## Fitting several texture sizes

For a saved Blender scene the fit exporter reads eligible, unmodified file textures into a float buffer. While that buffer is live it gathers the pixel centers needed by smaller atlas sizes directly from the original texture. It retains at most 8 MiB of pending tile pixels for the current export. This is separate from the full source image, Blender's own buffers and the current atlas. Dirty and generated images use the ordinary read path. A tile that cannot fit is sampled on demand. No tile survives into another request, including a request using `keep_blender`.

For several mobile budgets on the same static GLB, put them next to each other in [one agent request](agents.md#fit-an-asset-pack). Use the same input path throughout. This shares source decoding and the generated reference and still returns each job's limits, scores and module independently.

## Check a pass and a refusal

The [mobile benchmark](mobile-benchmark.md) records both kinds of result on verified library inputs. Run it before changing the search order or visual thresholds. In a checkout, the older Python helper remains for scripts depending on its original four-profile, optional-scoring contract. New work should use native fit.

For custom scheduling use [the worker API](agents.md#plan-glb-exports) and [resource definitions](generation.md#enforce-module-limits). Decoded texture bytes exclude mesh memory, temporary allocations and runtime overhead. Check [runtime setup](runtime.md) for client integration.
