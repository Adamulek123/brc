# Optimize a model for Roblox mobile

[Install BRC](distribution.md) and open a terminal in your asset project. For a portable kit, replace `brc` with the full path to its executable. Keep the kit together.

## Build

Replace `prop.glb` with your model. Static GLBs need only BRC. For a trusted `.blend` file, install Blender 4.5 and set `BLENDER` to its executable if needed. BRC reads the saved frame with script auto-execution disabled.

```sh
brc optimize prop.glb --target roblox-mobile --json
```

For a static opaque prop, add [`--format glb`](fit-glb.md#export-a-static-glb) to export a file for Studio’s 3D Importer. Use `result.selected.glb` for verification and skip the module preview step.

BRC uses the standard profile in the current folder's `brc.json`. Without that file the example limits are 6,000 triangles, 24 mesh parts, 1,310,720 decoded texture bytes and 3,200,000 packet bytes. Check `result.policy.source` and `result.limits`.

For a named [project budget](project.md), replace the target with `--profile NAME`. Use [fit](fit-glb.md) for explicit caps. Add `--plan` to check the budget without building.

For an unchecked draft, add `--fast` to the mobile command. It keeps every cap and skips visual checks, adaptive GLB layout and normal transfer. A successful draft has a null `gate_passed`.

## Check the result

- **Exit 0** · After a build, check `result.selected.actual`, warnings and decisions. Copy the path from `result.selected.module`. A plan produces no module.
- **Exit 1** · No candidate passed. Check `result.candidates` for costs and failed checks. Keep the requested limits. A null score means unmeasured.
- **Exit 2** · Read the error and correct the input or command.

Replace `PATH` below with the selected module path. The preview command verifies the module again and creates a new local place without opening Studio.

```sh
brc verify "PATH" --json
brc preview "PATH" --json
```

Open the place in Studio and press **F5**. See [preview options and game integration](runtime.md). Texture and packet costs exclude device overhead.

## Review quality

The default screen compares one lit CPU view with a 512px atlas control. For a self-contained GLB, [compare five views in Blender](verify-asset.md#installed-kit) to check lettering, seams and glass. Test the result in Studio and on the target device before shipping.

See [automation](agents.md) for JSON, workers and MCP.
