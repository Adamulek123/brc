# Hang a rigid sign in the wind

Use two native meshes and one optional client [ModuleScript](../studio/Motion/WindSign.luau). The brass rail stays fixed and the teal panel swings about its top edge. For a static prop, skip the controller. There is no startup script, tag scanner or BRC runtime dependency.

## Make the two meshes

The [generator](../examples/wind-sign/generate.py) uses only Python 3.11+ and original geometry under the repository license. Run from a writable asset project with BRC on PATH. Replace `<kit>` with the absolute path to the folder containing the native executable, or the checkout root. On Linux use `python3`.

```sh
python -B "<kit>/examples/wind-sign/generate.py" runs/wind-sign
brc fit runs/wind-sign/Rail.glb --format glb --triangles 32 --parts 1 --texture-bytes 65536 --packet-bytes 32768 --json
brc fit runs/wind-sign/Panel.glb --format glb --triangles 32 --parts 1 --texture-bytes 65536 --packet-bytes 32768 --json
```

These example caps apply **per file**. Respect lower project limits. Add `--plan` to each fit to check the limits first. Keep each result with its input name since both outputs may be called `Scene.glb`. For each exit-zero build, check `result.selected.decisions` and run `brc verify "PATH" --sha256 "DIGEST" --json` with that result's `selected.glb` and `selected.glb_sha256`. Only use verified outputs.

## Set up the hinge once

[Static export](fit-glb.md#export-a-static-glb) can combine parts and bake away pivots. Export the support and moving mesh independently, including for your own art. A single merged MeshPart cannot swing just its bottom half.

1. In a disposable local place, start with two existing MeshParts you can use. The example GLBs share a meter scale, Y up and a common origin at the hinge. Only import new files with permission to upload their underlying assets. The 3D Importer's **Upload to Roblox** checkbox can leave individual mesh and image uploads enabled even when unchecked.
2. Group the two MeshParts directly in a Model. Name them as shown below. Anchor both and leave them separate, without welds, constraints or scripts. Disable CanCollide, then CanTouch and CanQuery on both. Set the model's PrimaryPart to Rail.
3. Align the panel's top edge through the center of the rail if the imports were recentered. The panel is 2 m wide and 1.3 m tall. The rail is 2.4 m wide. Add an Attachment called Hinge at the center of Rail. Point its local +X along the bar, +Y up and −Z out of the sign face. This is the rotation frame. Leave the panel pivot wherever it was authored.
4. Pose the panel at rest and move the model into ReplicatedStorage. Add a Motion folder and copy the controller into a ModuleScript named WindSign.

```text
ReplicatedStorage
  Sign (Model)
    Rail (MeshPart)
      Hinge (Attachment)
    Panel (MeshPart)
  Motion (Folder)
    WindSign (ModuleScript)
```

## Opt in on one client

Try this LocalScript in StarterPlayerScripts. It mounts one local copy for 15 seconds. In the test place, set Workspace.GlobalWind to (0, 0, −15) for an unrotated sign, then reverse it or set it to zero. The controller only reads wind.

```luau
local storage = game:GetService("ReplicatedStorage")
local WindSign = require(storage:WaitForChild("Motion"):WaitForChild("WindSign"))
local template = storage:WaitForChild("Sign")
template:WaitForChild("Rail"):WaitForChild("Hinge")
template:WaitForChild("Panel")
local sign = template:Clone()
sign:PivotTo(CFrame.new(0, 9, -12))
sign.Parent = workspace
local stop = WindSign.attach(sign)

task.wait(15) -- replace this with the owning scene's unload event
stop()
sign:Destroy()
```

Call `attach(model)` once per fully assembled local copy. It captures the current [panel pivot](https://create.roblox.com/docs/reference/engine/classes/PVInstance#GetPivot) relative to Hinge. Each update applies the swing to that fixed offset, so a rotated or off-center panel keeps its authored pose without accumulating transforms. Stop before editing or scaling. The returned function restores the rest pose at the current hinge and is safe to call twice. Removing a model or breaking the hierarchy drops its registration on the next update. A reparented or newly interactive panel is left alone. Keep any gameplay collision separate.

One shared Heartbeat per required module runs only while attached. It accepts up to 32 signs, each with one moving MeshPart. At most 30 updates per second issue up to 32 pivot writes each, with no catch-up loop and at most 100 ms of motion per update. A settled, stationary sign skips writes. Wind projected onto the hinge's forward direction reaches full strength at 20 studs/s. A four-second gust varies the deflection within ±25°. Measure actual device cost separately.

## Check the result

Run `lune run tests/test_wind_sign.luau` from the checkout root with Lune 0.10.4. This offline fixture uses CFrame math and simulated services. In a separate client check, inspect the top edge from the side, rotate a second sign by 90°, reverse the wind, then unload both. Check that the rail stays fixed, edge-on wind settles, the panel returns to rest and the server has no moving copy.

For a fabric flag whose points must bend, fold or hit obstacles, use [interactive cloth](runtime.md#interactive-cloth) with a Blender Cloth modifier, pins and the existing live module wind API. This example only rotates a rigid mesh.
