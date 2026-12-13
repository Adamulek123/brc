# Using a compiled scene

A direct import writes an inert `Scene.rbxmx` containing a ModuleScript named `CompiledScene` and its data. The separate `Benchmark.rbxlx` is a disposable local inspection place. Only the module belongs in an experience. These examples assume a trusted import and that the module is in ReplicatedStorage.

```luau
-- LocalScript, for an animated import
local create = require(game.ReplicatedStorage.CompiledScene)
local instance = create("new", {
    parent = workspace,
    pivot = CFrame.new(0, 3, -6),
    level = 1,
})
instance("play", 1)
-- When the owning system unloads this scene
-- instance("clear")
```

Construction yields during asset creation. Wrap it in pcall and have a lower-detail asset ready for allocation failures. Each handle owns its meshes, images, model and Heartbeat connection. Concurrent instances can share decoded input data. The client API leaves the camera and Lighting alone. Parts are anchored visuals with collision, touch and ray queries disabled. Use separate gameplay proxies. The pivot transforms the normalized geometry, particles and returned joint frames. The original Blender units and object hierarchy are not preserved.

- `handle("model")` returns the Model. `handle("clear")` disconnects and destroys it and owned resources. Destroying the model also releases resources. Use clear when removing it from the hierarchy.
- `handle("seek", seconds)` pauses playback and samples the animation. `handle("play", rate)` loops and `handle("stop")` pauses. A static scene needs no play command. `handle("joint", "Rig/Bone")` returns a world CFrame for the given packet name.
- The package has been tested with local Studio Edit-mode assets. Before shipping, check [EditableMesh](https://create.roblox.com/docs/reference/engine/classes/EditableMesh) and [EditableImage](https://create.roblox.com/docs/reference/engine/classes/EditableImage) permissions, device memory limits and actual client performance. No server state, gameplay collisions, multiplayer replication, publishing or live-client validation is included.

## Native animation

```powershell
pwsh -File scripts/rigs.ps1 -Native -FetchOnly
target/release/brc --input .local/rigs/glb/Fox.glb --clip Walk --frames 0:12:2 --atlas-size 128 --name fox-native
```

The exporter accepts a single armature modifier, up to 200 joints and one to four vertex influences. It reconstructs linear blend skinning with quantized weights and compares all sampled vertex positions with Blender's evaluated mesh. A maximum deviation above 0.001 normalized studs, an incompatible stack or an invalid bind switches the object to sampled playback and produces a `sampled_rig` diagnostic. Error checks cover sampled positions. Intermediate rotations and shading can differ.

A native part carries mesh-space rest transforms and 30 bytes per bind vertex before base64 encoding. Three little-endian float32 positions and three signed normalized 16-bit normals precede four pairs of byte bone index and unsigned 16-bit weight. Bone indices start at one and zero denotes padding. The player creates EditableMesh bones and matching Bone descendants, then interpolates joint CFrames. Sampled poses remain in the packet for inspection and for clients using `sampled=true` at construction. Inspect `skinned_parts` and each part's `skin.max_error`. See [rig credits](rigs.md).

## Interactive cloth

```luau
local create = require(game.ReplicatedStorage.CompiledScene)
local flag = create("new", {live=true, wind=Vector3.new(4,0,0)})
flag("play")
flag("wind", Vector3.new(-4,0,1))
flag("stop")
flag("step", 1/60)
print(flag("stats"))
flag("clear")
```

Use a mesh with Blender's Cloth modifier and optional pin group. Default playback follows Blender's samples. In live mode the first pose defines the rest shape. An independent solver welds split vertices by source ID, applies gravity and wind in scene coordinates, projects distance and bending constraints, collides against exported static spheres, and recomputes normals. It accepts up to 4,096 welded points, integrates at 60 Hz with five constraint iterations and caps catch-up at four steps. Wind magnitude is limited to 100. Seeking and the animation rate affect the sampled tracks only. Recreate the instance to reset the solver.

Use a sufficiently dense level. Simplification can remove pins. Animated anchors, moving or arbitrary colliders, self-collision, cloth tearing and matching Blender's material coefficients are outside this solver. Stats record vertex penetration only. Faces can still intersect an obstacle.

## Materials and static combined lighting

The default path translates Principled, diffuse and emission inputs and flattens nested Mix Shader nodes up to five levels using alpha-weighted material channels. Unsupported procedural inputs can use Cycles channel bakes. Transmission is approximated with opacity, coat with roughness, sheen with tint and emission with base color and a mask. Glass, directional highlights, HDR and view-dependent effects can differ. Check the manifest for fallback surfaces and approximate lobes.

```powershell
target/release/brc --input path/to/lit.blend --bake-lighting --atlas-size 512 --name lit
```

Use this option on a single opaque pose of a polygon scene with node materials and authored lighting. The exporter packs a second UV set, runs a 32-sample combined Cycles bake across the scene, and outputs a color atlas with a full emissive mask. This freezes illumination and shadows. Studio lighting can brighten the result. Transparent surfaces are made opaque. A scene without illumination may bake black. Avoid this option for animated lighting, refraction or a moving character.

## Validation

Run `python scripts/test_scene.py target/release/brc.exe` after the native asset fetch. The test generates its own Blender scenes, checks layered conversion, and compares a static bake with an independent 64-sample Cycles camera render of the original materials and light. The gate uses the existing 0.95 silhouette and 0.06 color limits. This is a CPU preview check. Use fresh run names for each invocation of the Studio probe below.

```powershell
$probe = (New-Item -ItemType Directory .local/runtime-probe).FullName
& $env:BLENDER -b --factory-startup --disable-autoexec --python-exit-code 1 --python blender/scene_probe.py -- $probe
& $env:BLENDER -b --factory-startup --disable-autoexec --python-exit-code 1 --python blender/lighting_probe.py -- $probe
target/release/brc --input "$probe/lit.blend" --bake-lighting --name light-demo
target/release/brc --input "$probe/motion.blend" --atlas-size 128 --name cloth-demo
target/release/brc --input .local/rigs/glb/CesiumMan.glb --frames 1:24:3 --atlas-size 256 --name rig-demo
python scripts/runtime_probe.py light-demo cloth-demo rig-demo runtime-demo
pwsh -File scripts/studio-session.ps1 Start -Run runtime-demo -Owner compiler
```

Follow [managed Studio validation](studio.md). Only in the matching local Edit session, run [the Luau probe](../scripts/test_runtime.luau) through the Studio adapter before managed capture. It exercises two independent live cloth instances, opposite winds over 90 steps, obstacle contact, pin stability, a second-level native rig, camera isolation and cleanup. Record returned JSON separately. Managed capture checks the lighting preview. The two inserted modules keep their own data and run without the inspection API.

## Additional model pool

Six CC0 packs from Kenney are hash-locked in [holdout.py](../scripts/holdout.py). Each retains its own palette. The 87 development models come from [Commercial](https://kenney.nl/assets/city-kit-commercial) and [Watercraft](https://kenney.nl/assets/watercraft-kit). All 333 validation models come from [Suburban](https://kenney.nl/assets/city-kit-suburban), [Fantasy Town](https://kenney.nl/assets/fantasy-town-kit), [Castle](https://kenney.nl/assets/castle-kit) and [Car](https://kenney.nl/assets/car-kit). There are no matching GLB hashes in the older 669-model pool. The split holds out whole libraries. Local files are visible to agents with checkout access.

```powershell
python scripts/holdout.py development --fresh --name second-dev
python scripts/score_holdout.py development second-dev second-dev-check --fresh
python scripts/holdout.py private --fresh --name second-private
python scripts/score_holdout.py private second-private second-private-check --fresh
```

The flag selects this fixed collection. A repeated run is a regression test. Reserve new packs for future independent evaluations. The scorer reports first-view unlit appearance and silhouette, with Blender preparation excluded from worker time.
