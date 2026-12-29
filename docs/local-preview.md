# Preview a static GLB without uploading assets

Use a trusted, self-contained GLB with the local BRC executable. These commands write files under your asset project. They do not launch Studio, run the embedded Luau or use the 3D Importer. If you require zero Studio network activity, keep Studio closed.

**Skip Studio’s 3D Importer.** In a local test, Studio created five cloud mesh and image assets even with **Upload to Roblox** unchecked.

## See the model offline

For an immediate CPU image with no delivery budget, use a fresh run name.

```sh
brc --input prop.glb --direct-glb --mobile --name prop-view --json
```

On exit 0, open `runs/prop-view/model/1.png` for the lit view or `runs/prop-view/model/unlit.png` for base color. The direct path also writes a module and a benchmark place. Its triangle target is soft and the default visual gate is unmeasured. Use the next workflow for a project budget. The optimizer's `result.control.reference` is a comparison image of the control. It does not show the selected module.

## Make a local play preview

From the directory containing your project's `brc.json`, request a module explicitly. Without that file BRC uses its standard defaults. Keep any requested [profile or explicit limits](fit-glb.md).

```sh
brc optimize prop.glb --format module --json
```

Continue only on exit 0 with `result.gate_passed` true. Inspect `result.selected.actual` against `result.limits`, issues and `result.selected.decisions`. If you already have a successful module build, start here. Replace `PATH` with `result.selected.module` in both commands.

```sh
brc verify "PATH" --json
brc preview "PATH" --output Preview.rbxlx --json
```

Stop on any nonzero exit. The preview command rechecks the exact module bytes it embeds, requires a new output file and reports `studio_opened: false`. Compare its `result.module_sha256` with the verification result. Omit `--output` to create the place beside the module. A GLB itself is not a valid preview argument. Keep the original file if you need to repeat the conversion.

## What persists

The local `.rbxmx` contains the scene module and its packet, including map bytes. The local `.rbxlx` contains that module and a preview client. These files persist on disk. Neither command creates a reusable Roblox mesh or image ID.

**Only with permission to run Studio**, open the generated place as a new, unpublished local file and press **F5**. The client checks for Studio, a client context and a zero place ID. It creates meshes and images from the packet for this play session. Stop Play to discard the live preview. Reopen the file and play again to recreate it. Drag to orbit, scroll to zoom and press **R** to reset. Close without saving changes or publishing. [Runtime options](runtime.md) cover memory failures and mesh or image permissions.

Opening Studio is a separate step. A local file and a check for asset references do not establish that Studio stays offline. Leave the importer out of this workflow even if its upload box is unchecked. Get explicit permission before changing permissions, uploading or publishing assets, publishing a place, or modifying a game.

## What to check

BRC normalizes size and orientation, may simplify geometry and repack maps, and can combine parts. Check thin edges, text, seams and glass. Original pivots, object hierarchy, physics and source units may be lost. Previewing pieces separately cannot show how they align or move together. A static GLB produces one pose. A CPU image, a packet check and a passing first view cannot establish Studio appearance or device performance.
