# Changelog

## 0.3.0-alpha (unreleased)

### Upgrading from 0.2.2

- Both the unsigned Windows x64 kit and Linux x64 test kit include [prebuilt Studio plugins](docs/distribution.md#install-a-prebuilt-plugin) in `plugins/`. Copy the desired files manually with Studio closed. Updating BRC leaves installed plugins alone. No Python or Rojo is needed for the plugins or native Sync index preparation.
- `optimize` still prefers a static GLB. Keep `--format module` or `"format":"module"` for callers that require `selected.module`. Keep the project limits, inspect advisories and verify each selected file. A successful build alone cannot certify a Studio import.
- For an existing place, review costs and preview eligible shadow changes with [Audit](docs/studio-audit.md), update placements from matching templates with [Sync](studio/Sync/README.md) or restore compatible [Model pivots](docs/glb-structure.md#restore-imported-studio-pivots). Work in a local copy. The 3D Importer can create cloud assets even with **Upload to Roblox** unchecked.

### Review and revise assets

- [Compare two supported static GLBs](docs/asset-report.md#compare-two-glb-files) with `brc compare original.glb Scene.glb --out Views1 --json`. The CLI writes a five-view CPU report with a heatmap and optional region checks. Keep the fit and verification results. The PNG comparison interface is unchanged.
- [Audit a project](docs/project.md#run-a-local-project) with `brc audit Props --json`. For a verified delivery with GLBs, `brc sync Import1/handoff.json --out Review1 --json` writes a compatible `sync.json`. Applying it in Studio is a separate manual step. [Studio Edit tests](docs/release-readiness.md#studio-import-and-local-plugins) covered Audit cancellation and Sync Undo and Redo through modules. Check the installed controls and file transfers separately.
- [Reuse verified folder fits](docs/project.md#rebuild-changed-props) with `--cache-dir .brc-cache`. Keep the cache and run evidence separate from inputs and fresh delivery folders. Each folder must still pass its checks.
- [Deliver several groups together](docs/project.md#deliver-several-budgeted-groups-together) with `brc optimize inputs --groups --out Import1 --brief --compact-reply --json`. Configure up to eight groups of up to 64 GLBs each in `brc.json`. Every group has its own budget. A failed group blocks the whole delivery. Use `brc explain` on the detailed report to identify group overruns.
- [Audit and watch the same groups](docs/project.md#audit-and-watch-a-grouped-project) with `--groups`. Watch can reuse verified fits with `--cache-dir`. Add `--compare` for five CPU views or `--audit studio.json` to also match placement IDs. In an [offline 500-model test](docs/release-readiness.md#offline-watch-check), three edits produced three proposed updates for four recorded placements. Watch leaves the place untouched. Preview and approve updates in Sync.
- [Build optional quality tiers](docs/fit-glb.md#switch-prop-quality-during-play) with `brc variants Props --json`. Native import of quality tiers remains experimental and unverified. Check every tier for [visible defects found in local Play](docs/release-readiness.md#local-quality-tier-checks). All imported templates replicate. Start with one optimized native mesh per prop and Automatic render fidelity. The [Studio results](docs/studio-residency.md#december-30-studio-results) establish neither an adaptive memory saving nor an FPS gain. Phone performance remains unverified.
- Build [Beacon Reach](examples/showcase/README.md) from the source checkout with Python and Blender to compare two lighthouse builds, inspect a paint revision and try cloth and wing motion.

[Hollow tinted glass](docs/release-readiness.md#hollow-tinted-glass) remains outside strict visual acceptance. All three hollow vessels failed the offline comparison. Native Glass failed all six amber and jade view checks and lost the transparent backing.

## 0.2.2-alpha

### Upgrading from 0.2.1

- **Check scripts that read `selected.module`.** The single-file CLI already preferred static GLB. Now `optimize` also chooses per asset for explicit targets, profiles, folders, JSON Lines and MCP. To keep module output, pass `--format module` or `"format":"module"`. Low-level `fit` still defaults to modules.
- Without a target or profile, `optimize` uses the project's `standard` budget or built-in mobile limits when `brc.json` is absent. Pin `--target roblox-mobile` to enforce the 6,000-triangle ceiling. Run `brc profiles --json` to check your policy. Use a regular file and keep every profile within 16–16,000 triangles.
- For a GLB, run `brc verify "PATH" --sha256 "DIGEST" --json` with `result.selected.glb` and `result.selected.glb_sha256`. For a module, check `result.format_reason` on fallback and run `brc verify "PATH" --json` with `result.selected.module`. A failed budget or visual check still blocks delivery.
- Studio's 3D Importer can create cloud assets even with **Upload to Roblox** unchecked. For a [local preview](docs/local-preview.md), request a module and run `brc preview "PATH" --json` after verification.
- Rebuild Scene and Pack modules to pick up [uniform transparency](docs/scenes.md#uniform-transparency) for single-texel maps with fractional alpha. Preserve the initial MeshPart transparency when fading a placement. Mixed-opacity textures still require inspection.
- Check [`shared_emission_tint`](docs/agents.md#review-visual-risks) and `selected.decisions.review_emission`. Strong constant glow can change the fitted color of a plain opaque surface. Inspect both lit and unlit views.

### New workflows

- [Deliver a folder](docs/project.md#deliver-a-folder-for-studio) with `brc optimize Props --out Import1 --json`. Require exit 0 and `result.status` of `ready`, then run `brc handoff Import1/handoff.json --json`. Add `--compact-reply` to the build for a short receipt. Add `--against` to the handoff check to compare revisions.
- Keep pivots, hierarchy and shared meshes in the exported GLB with [`--format glb --preserve-structure`](docs/glb-structure.md). Each placement counts against the limits.
- Check `result.diagnosis` for [failed optimizations](docs/optimize-failures.md). Single-file CLI builds also save a [local comparison report](docs/asset-report.md), including on exit 1. Review paths and images before sharing it.

### Studio import limits

[Hollow tinted glass](docs/release-readiness.md#hollow-tinted-glass) remains experimental and outside strict visual acceptance. The native Glass experiment failed all six amber and jade view checks and lost the transparent backing. BRC does not automatically substitute native Glass. The uniform-opacity fix applies to single-texel Scene and Pack maps.

In one native door import, Studio created four meshes and one image with **Upload to Roblox** unchecked. Both hinges had centered pivots instead of the intended axes, and the linked handles received distinct mesh IDs. Check the imported scale, rotate each hinge and inspect mesh sharing before relying on the result. A successful GLB verification covers the exported file only.

Both kits include [buildable local plugins](docs/distribution.md#build-local-studio-plugins). Use Pivots for compatible existing imports and [Sync](studio/Sync/README.md) for revisions using existing templates. Installation is manual. Check the [Studio replay results and limits](docs/release-readiness.md#studio-import-and-local-plugins) before use.

For repeated static props, start with optimized native meshes and Automatic render fidelity. The [desktop Studio benchmark](docs/studio-residency.md#december-30-studio-results) found higher setup costs for extra tiers and did not establish memory savings or an FPS gain.

## 0.2.1-alpha

- Run `brc optimize prop.glb` or `brc optimize prop.blend` to [choose the output automatically](docs/fit-glb.md#export-a-static-glb). BRC prefers a Studio-ready GLB for opaque static props. When a feature requires a module, `result.format_reason` explains the choice. A Blender fit captures the saved frame.
- **Upgrading scripts** — Pin `--format module` if you rely on the previous single-file CLI default, including with `--json`. Explicit targets, named profiles, `fit`, JSON requests and MCP still default to modules. Use `--format auto` or `"format":"auto"` for automatic selection on one asset.
- Keep project and quality limits in force for either output. Reject Blender geometry that could disappear during automatic export, including mismatched render and viewport modifiers on parents that drive placement.
- Reduce temporary memory for large GLBs with shared vertex buffers and skip repeated vertex lookups during mesh processing.

## 0.2.0-alpha

- [Export an opaque static prop](docs/fit-glb.md#export-a-static-glb) from a GLB or trusted Blender scene with `brc optimize prop.glb --target roblox-mobile --format glb`. Import the result in Studio without a BRC runtime script. Module output stays the default.
- Use `"format":"glb"` in JSON or MCP fits. The selection includes the file path, byte count and SHA-256. `brc verify` checks the exported mesh, textures and optional digest offline.
- Retry temporary download failures when fetching pinned benchmark assets.

Static exports flatten transforms relative to the scene origin. Check individual pivots, fine text and materials after import. Transparency, transmission, emission and dynamic meshes are outside this export mode.

## 0.1.0-alpha

- [Install the unsigned Windows x64 alpha or Linux x64 test kit](docs/distribution.md). Windows supports single-file offline setup and rollback to a cached kit.
- Check the installation offline with `brc doctor --probe --json`. It builds a module from a temporary triangle GLB and verifies it.
- Fit static GLBs and saved Blender scenes to project limits on triangles, mesh parts, textures and packet size. Automate builds through JSON Lines or MCP.
- Review [visual risk advisories](docs/agents.md#review-visual-risks) for transparency, small parts and fine texture detail. They do not change the fit verdict.
- If BRC rejects a static GLB fit, [`--probe-recovery`](docs/fit-glb.md#if-nothing-fits) tests alternatives under the same limits and scoring mode. It can suggest a retry. The original request still exits 1 without a module.
- Build shared scene packs, compare modules with source renders and preview verified scenes in a local Studio place.
- Approximate glTF specular materials through roughness. See the [30-prop comparison](docs/production-props.md) for known misses.

Six of 24 models failed the [independent visual checks](docs/production-results.md). Inspect repeating cloth textures and glass manually. Clock glass can appear opaque.
