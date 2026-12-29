# Optimize a model for Roblox mobile

[Install BRC](distribution.md) and open a terminal in your asset project. For a portable kit, replace `brc` with the full path to its executable. Keep the kit together.

For an [offline image or local play preview](local-preview.md), keep Studio closed during conversion and skip the importer. Choose `--format module` for a local place.

## Build

Replace `prop.glb` with your model. Static GLBs need only BRC. For a trusted `.blend` file, install Blender 4.5 and set `BLENDER` to its executable if needed. BRC reads the saved frame with script auto-execution disabled.

```sh
brc optimize prop.glb --json
```

BRC prefers a [static GLB](fit-glb.md#export-a-static-glb) for Studio. If a feature such as transparency or a scene light requires a module, `result.format_reason` explains why. Use `--format module` or `--format glb` to require one format.

BRC uses the standard profile in the current folder's `brc.json`. Without that file the example limits are 6,000 triangles, 24 mesh parts, 1,310,720 decoded texture bytes and 3,200,000 packet bytes. Check `result.policy.source` and `result.limits`.

For a named [project budget](project.md), add `--profile NAME`. Targets and profiles keep automatic format selection. For explicit limits, [fit](fit-glb.md) defaults to modules and accepts `--format auto`. A `--plan` checks the budget before evaluating the model.

For an unchecked draft, add `--fast` to the mobile command. It keeps every cap and skips visual checks, adaptive GLB layout and normal transfer. A successful draft has a null `gate_passed`.

## Check the result

Open [the local comparison report](asset-report.md) at `result.asset_report` in a browser. A single-file build saves this HTML file on a pass or refusal. It shows the measured costs, warnings and any views BRC scored. Plans and input errors have no report.

- **Exit 0** · After a build, check `result.selected.actual`, warnings and decisions. Copy the path from `result.selected.glb` or `result.selected.module`. A plan produces no file.
- **Exit 1** · No candidate passed. Check `result.candidates` for costs and failed checks. Keep the requested limits. A null score means unmeasured.
- **Exit 2** · Read the error and correct the input or command.

Replace `PATH` below with the selected file. For a GLB, add `--sha256` followed by `result.selected.glb_sha256`.

```sh
brc verify "PATH" --json
```

## Preview without uploading

**Avoid Studio’s 3D Importer for local work.** It can create cloud mesh and image assets even when **Upload to Roblox** is unchecked. Import only with permission to create those assets.

If you already have a selected module, use it directly. Otherwise rerun the original build with `--format module` and the same limits and checks. After it passes, replace `PATH` with `result.selected.module`.

```sh
brc preview "PATH" --json
```

BRC verifies the module and writes a new `.rbxlx` without opening Studio. For an authorized playtest, open `result.output` as a local place and press **F5**. Close it without publishing. See [preview options and limitations](runtime.md#preview-a-module).

## Review quality

The default screen compares one lit CPU view with a 512px atlas control. For a module built from a self-contained GLB, [compare five views in Blender](verify-asset.md#installed-kit) to check lettering, seams and glass. Test the result in Studio and on the target device before shipping.

See [automation](agents.md) for JSON, workers and MCP.
