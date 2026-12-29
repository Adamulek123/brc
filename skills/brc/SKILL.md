---
name: brc
description: Use BRC to fit a trusted static GLB or saved Blender frame to Roblox mobile resource limits, diagnose rejected fits, and verify the selected Scene.rbxmx or Scene.glb before a local Studio handoff.
---

# Fit a Roblox asset

Work in a trusted, writable asset directory. Use the installed `brc` binary or its absolute path. Keep inputs and dependencies stable. Run `brc --capabilities --json` and `brc doctor --json`. Check `result.operations`, `result.fit.schema` and available targets. For GLB, run `brc inspect prop.glb --json` and review issues even on exit 0.

GLBs use the native importer. A trusted .blend needs the bundled bridge and Blender 4.5 (`BLENDER` can specify its executable). Auto-execution is disabled, but linked files may be read outside the workspace. Fit evaluates one saved frame. For animation or cloth playback, use a frame-range export and test motion separately.

Use `brc optimize prop.glb --json` for a single prop. It prefers a static GLB. Read `result.format_reason` on module fallback. Targets, profiles, JSON and MCP use the same default. For older builds check `result.optimize.format.default` and request `auto` explicitly where supported. Low-level `fit` still defaults to a module. Require `--format glb` for a Studio import or `--format module` for module preview. Verify `selected.glb` with `--sha256` and `selected.glb_sha256`. Report `selected.glb_bytes` separately from the packet budget. Inspect the imported scale, pivot and shading in Studio.

For a folder of GLBs, check that `result.optimize.out` is available. Plan `brc optimize assets --out Import1 --plan --json`. The profile also caps the whole folder unless you supply shared limits with `--combined totals.json`. Remove `--plan` to build. Deliver only on `ready` after `brc handoff Import1/handoff.json --json` passes. On re-export choose a fresh folder and compare with `--against Import1/handoff.json`. Check `delivery.sources` for stable IDs and `delivery.items` for paths. Never deliver individual rows of a blocked project.

## Choose the budget

Honor user and project limits. Resolve conflicts before building. Run the chosen command with `--plan` first, check `result.limits`, then remove `--plan` to build. Plans write nothing and have no selection.

- For explicit limits on a static GLB with no prescribed scoring method, substitute the actual numbers in `brc fit prop.glb --adaptive --coverage-control --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --plan --json`. Omit `--parts` only if uncapped.
- List available budgets with `brc profiles --json`. For a reviewed profile in the current directory's `brc.json`, use `brc optimize prop.glb --profile tight --plan --json` with that profile name.
- Inspect `selected.decisions` for review flags. On detailed static GLBs, use the checkout's `scripts/quality_fit.py` with Blender before approval. It chooses among three fits or refuses all.
- For a general mobile request, check `result.optimize.targets["roblox-mobile"]` in capabilities. Use `brc optimize prop.glb --target roblox-mobile --plan --json` for the mobile ceiling. Report `result.policy.source`. The built-in limits apply only without a policy file.

Default scoring checks one lit CPU view against a higher-detail compiler control. Both can share import errors. Use `--reference expected.png` for an approved matching opaque 256×256 first lit view on black. Keep the comparison method fixed across retries.

For a visual review of a verified, self-contained static GLB fit, use Python 3.11+ and Blender 4.5 on PATH or in `BLENDER`. Substitute the kit location, selected module and a fresh output directory in `python -B BRC/review/compare_glb.py prop.glb runs/fit-example/Scene.rbxmx review-01`. Inspect the five source, module and difference strips. Report visible defects, disagreements with brightness scoring and any missing checks. This covers geometry and opaque base color. Studio and device testing remain separate.

## Read the build envelope

- **Exit 2** — Correct the reported error before retrying. Ignore partial output.
- **Exit 1** — No selection. Save the JSON reply to a fresh file and run `brc explain fit.json --json`. Inspect candidate violations and metrics. Simplify a copy for triangle or part overruns, reduce unused maps for texture or packet overruns, and inspect silhouette or shading losses for visual misses. For supported GLB defects, use `brc repair prop.glb --output prop-fixed.glb --json` with an unused sibling name and inspect the copy. Retry only after a relevant change. If blocked, report the miss. Never silently loosen limits or skip scoring.
- **Exit 0** — For a scored build require `resource_passed`, `gate_passed` and the requested `selected.module` or `selected.glb` under `result`. Null means unmeasured. Run `brc verify "PATH" --json` on that exact file relative to the build directory. Report actual costs from `selected.actual`, visual method and metrics, material warnings, verification status and only the selected file path. Structural verification cannot prove visual fidelity or device performance.

## MCP and Studio

Use `tools/list` on the local `brc mcp --root /absolute/workspace` server. Pass relative paths and explicit limits to `brc_fit` or `brc_fit_blend`, for example `{"input":"prop.glb","triangles":3000,"texture_bytes":524288,"packet_bytes":1600000,"parts":12,"plan":true}`. Read `structuredContent.exit` even on `isError`. Use `brc_verify` on the selection.

For a local preview use `--format module` or `"format":"module"` with the requested checks and limits. Run `brc preview "PATH" --json` on `selected.module` and report `result.output`. This creates a local `.rbxlx` without opening Studio. Skip the 3D Importer. It can create cloud mesh and image assets even with **Upload to Roblox** unchecked. Require explicit permission for cloud asset creation, publication or live game edits. Run authorized playtests only in a disposable local place.
