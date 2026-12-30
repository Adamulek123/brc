# Reproduce a pivot repair

The original MIT-licensed BRC door comes from revision 1 of `scripts/lifecycle_door.py` at commit `3d13a82` on `test/studio-asset-lifecycle`. The export used `brc optimize Door.glb --target roblox-mobile --format glb --preserve-structure --multi-angle --out Import`. The included 6,932-byte GLB has SHA-256 `26130e31081de39794dab287efda4d6956b34cb0a27e15dd599def1f16b4aac5`.

`capture.json` contains measurements from one Studio 0.751.0.7511605 import with scene-origin pivots. Rows contain the one-based parent row (zero for the root), name and XYZ pivot. Every orientation was identity. MeshParts had identity PivotOffset and identical Size and MeshSize. Their rows append those three dimensions and the first row with the same mesh reference. This preserves reference equality without retaining asset IDs. No native import is needed to reproduce the tests.

From the checkout root with Rojo 7.6.1, Lune 0.10.4 and Python 3.11+, create the `runs` directory if needed. Use a fresh output directory for the place.

```sh
rojo build studio/Pivots -o runs/BRCPivots.rbxmx
lune run studio/Pivots/tests/pivots.luau runs/BRCPivots.rbxmx
python -B studio/Pivots/tests/packet.py runs/BRCPivots.rbxmx runs/pivot-check
```

The offline replay exercises the shipped modules with local instances and simulated history. The separate `replica.luau` probe uses unparented blank parts and substitutes the captured mesh properties and recording service. Neither establishes Studio undo behavior.

Only the designated [Studio operator](../../../docs/studio-owner.md) runs the Edit integration. Use the generated SHA-256 to identify a fresh, registered [disposable place](../../../docs/studio.md). Keep selection empty. No upload, importer, installation, playtest, save or history reset.

Run `return require(game.ReplicatedStorage.PivotTest)()` once to schedule the check. Wait for the command's recording to close and the test to finish, then repeat the call to retrieve JSON. A response of `scheduled` or `running` is incomplete. Keep the result and require both `ok` and `cleaned`. The check builds real session-only EditableMeshes from GLB triangles and replays the captured hierarchy through the packaged modules. It tests selection, size and object references, unchanged transforms, native undo and redo, idempotence and independent swings. It releases its objects on success or failure. Always stop only the registered RunId. Use a new packet for retries. Toolbar interaction, file picking and saved-place persistence need separate evidence.

Keep fixture creation in its own committed recording. In Studio 0.751.0.7511605 the first run with unrecorded setup failed the left pivot assertion after Undo. With setup recorded separately and time for Studio to settle, the same assertions passed through Undo and Redo. Seven pivots changed, all five parts retained their transforms and each 70° swing measured zero hinge drift. This used session mesh objects and the recorded poses. Only the original import established the asset reference split.
