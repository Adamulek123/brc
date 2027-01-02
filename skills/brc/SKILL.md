---
name: brc
description: Use BRC for 3D asset optimization for Roblox. Fit a trusted static GLB or saved Blender frame to Roblox mobile resource limits, diagnose rejected fits, and verify the selected Scene.rbxmx or Scene.glb before a local Studio handoff.
---

# Optimize a Roblox asset

Start with `brc optimize` or `brc_optimize` for project budgets. Use fit for explicit caps. If capabilities include `start_here`, check `result.decision.scope`, `checks` and `next` after each operation. Follow a local verification request in the same project. Withhold blocked results and keep the requested limits and scoring. A file check cannot clear visual warnings or establish Studio or device performance.

Work in a trusted, writable asset directory. Use the installed `brc` binary or its absolute path. Keep inputs and dependencies stable. Check `brc doctor --json` for the installed version and native GLB support. For v0.3.0-alpha, expect `result.version` to be `0.3.0` and `result.native_glb` to be `true`. Check `brc --capabilities --json` for `result.operations`, `result.fit.schema`, `result.optimize.single_file_cli` and supported formats and targets. For GLB, run `brc inspect prop.glb --json` and review issues even on exit 0.

GLBs use the native importer. A trusted .blend needs the bundled bridge and Blender 4.5 (`BLENDER` can specify its executable). Auto-execution is disabled, but linked files may be read outside the workspace. Fit evaluates one saved frame. For animation or cloth playback, use a frame-range export and test motion separately.

## Choose the output

- Use `brc optimize "prop.glb" --json` for one prop. The CLI prefers a static GLB. Read `result.format_reason` for a module fallback. Check `result.optimize.format.default` in capabilities. BRC 0.3.0 and 0.2.2 use `auto` across targets, profiles, JSON and MCP. The older v0.2.1-alpha kit defaults to `module` with targets or profiles. Request `--format auto` to keep the GLB preference across versions. Low-level `fit` defaults to a module.
- For a script-free Studio import require `--format glb`. Verify with `brc verify "PATH" --sha256 "DIGEST" --json` using `selected.glb` and `selected.glb_sha256`. Report `selected.glb_bytes` separately from the packet budget. Check scale, pivot and shading after import. A developer can add an optional Luau controller to the imported model. BRC does not generate one for GLBs.
- For a runtime mesh require `--format module`. Verify `selected.module` before preview. Mounting the module builds geometry at runtime.
- `--json` formats CLI output. For JSON input in a fresh directory without `brc.json`, send `{"op":"optimize","input":"prop.glb","target":"roblox-mobile","format":"auto","plan":true}` to `brc --json -` on stdin for a mobile plan. Remove `plan` to build. For MCP use `brc_optimize` with the same fields except `op`. Preserve project budgets and explicit caps.

For a folder of GLBs, check that `result.optimize.out` is available. Plan `brc optimize assets --out Import1 --plan --json`. The profile also caps the whole folder unless you supply shared limits with `--combined totals.json`. Remove `--plan` to build. Deliver only on `ready` after `brc handoff Import1/handoff.json --json` passes. On re-export choose a fresh folder and compare with `--against Import1/handoff.json`. Check `delivery.sources` for stable IDs and `delivery.items` for paths. Never deliver individual rows of a blocked project.

## Choose the budget

Honor user and project limits. Resolve conflicts before building. Run the chosen command with `--plan` first, check `result.limits`, then remove `--plan` to build. Plans write nothing and have no selection.

- For explicit limits on a static GLB with no prescribed scoring method, substitute the actual numbers in `brc fit prop.glb --adaptive --coverage-control --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --plan --json`. Omit `--parts` only if uncapped.
- Use `brc profiles --json` only if `result.operations` lists `profiles`. The older v0.2.1-alpha kit lacks this command. Read the local policy and check the plan instead. For a reviewed profile in the current directory's `brc.json`, use `brc optimize prop.glb --profile tight --plan --json` with that profile name.
- Inspect `selected.decisions` for review flags. On detailed static GLBs, use the checkout's `scripts/quality_fit.py` with Blender before approval. It chooses among three fits or refuses all.
- For a general mobile request, check `result.optimize.targets["roblox-mobile"]` in capabilities. Use `brc optimize prop.glb --target roblox-mobile --format auto --plan --json` if `result.optimize.format.enum` lists `auto`. Otherwise use only formats listed by that build. Report `result.policy.source`. The built-in limits apply only without a policy file.

Default scoring checks one lit CPU view against a higher-detail compiler control. Both can share import errors. Use `--reference expected.png` for an approved matching opaque 256×256 first lit view on black. Keep the comparison method fixed across retries.

For a visual review of a verified module built from a self-contained static GLB, use Python 3.11+ and Blender 4.5 on PATH or in `BLENDER`. Substitute the kit location, selected module and a fresh output directory in `python -B BRC/review/compare_glb.py prop.glb runs/fit-example/Scene.rbxmx review-01`. Inspect the five source, module and difference strips. Report visible defects, disagreements with brightness scoring and any missing checks. This covers geometry and opaque base color. Studio and device testing remain separate.

## Read the build envelope

- **Exit 2** — Correct the reported error before retrying. Ignore partial output.
- **Exit 1** — No selection. Save the JSON reply as UTF-8 without a BOM to a fresh file and run `brc explain fit.json --json`. Inspect candidate violations and metrics. Simplify a copy for triangle or part overruns, reduce unused maps for texture or packet overruns, and inspect silhouette or shading losses for visual misses. For supported GLB defects, use `brc repair prop.glb --output prop-fixed.glb --json` with an unused sibling name and inspect the copy. Retry only after a relevant change. If blocked, report the miss. Never silently loosen limits or skip scoring.
- **Exit 0** — For a scored build require `resource_passed`, `gate_passed` and the requested `selected.module` or `selected.glb` under `result`. Null means unmeasured. Use the current reply’s exact path relative to the build directory. Never reuse an earlier selection. Verify the GLB with its digest or run `brc verify "PATH" --json` for a module. Require verification exit 0. Report actual costs from `selected.actual`, visual method and metrics, material warnings, verification status and only the selected file path. Structural verification cannot prove visual fidelity or device performance.

## MCP and Studio

Both v0.3.0-alpha kits include `plugins/BRCAudit.rbxmx`, `plugins/BRCSync.rbxmx` and `plugins/BRCPivots.rbxmx` beside the executable. Only copy trusted plugins into the Plugins Folder with Studio closed. No Python or Rojo is required.

For a verified GLB delivery with matching templates already in the place, check `result.project.local_cli.sync` in capabilities. If available, run `brc sync Import1/handoff.json --out Review1 --json`. Use a fresh output directory. In a local place copy, preview `Review1/sync.json` in Sync and require approval before applying changes.

Use `tools/list` on the local `brc mcp --root /absolute/workspace` server. Pass relative paths and explicit limits to `brc_fit` or `brc_fit_blend`, for example `{"input":"prop.glb","triangles":3000,"texture_bytes":524288,"packet_bytes":1600000,"parts":12,"plan":true}`. Read `structuredContent.exit` even on `isError`. Use `brc_verify` on the selection.

For a local preview use `--format module` or `"format":"module"` with the requested checks and limits. Run `brc preview "PATH" --json` on `selected.module` and report `result.output`. This creates a local `.rbxlx` without opening Studio. Skip the 3D Importer. It can create cloud mesh and image assets even with **Upload to Roblox** unchecked. Require explicit permission for cloud asset creation, publication or live game edits. Run authorized playtests only in a disposable local place.
