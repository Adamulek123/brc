# Changelog

## 0.2.2-alpha (unreleased)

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
