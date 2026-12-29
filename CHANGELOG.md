# Changelog

## Unreleased

- `optimize` now prefers static GLB across targets, profiles, JSON, MCP and folders. Pin `--format module` or `"format":"module"` for scripts that read `selected.module`. Low-level `fit` still defaults to modules. See [migration guidance](docs/agents.md#first-conversion) for budget defaults and fallback reporting.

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
