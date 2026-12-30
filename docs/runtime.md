# Using a compiled scene

## Preview a module

Use a trusted scene or pack. Replace `PATH` with the selected module path. Starting from a GLB? Follow the [offline preview guide](local-preview.md) to create a module with `--format module`. Skip Studio’s 3D Importer, which can create cloud assets even with **Upload to Roblox** unchecked.

```sh
brc preview "PATH" --json
```

`preview` verifies the module and embeds it in a new local `.rbxlx` beside it. Read `result.output` and `result.studio_opened` (false). Use `--output NAME.rbxlx` to choose another unused path. These commands work offline. They do not open Studio or upload assets.

For an authorized playtest, open the local place in Studio and press **F5**. On Windows, `brc-studio.ps1 PATH -Open` can create and open the place in one step. Drag to orbit, scroll to zoom and press **R** to reset. Check Output for permission errors. If a static scene runs out of editable mesh memory, try `--freeze-static` with a fresh output name. Packs do not support this option. Inspect glass for unexpected opacity. Close the preview without publishing it.

## Use the module in a game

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

Construction yields during asset creation. Wrap it in pcall and have a lower-detail asset ready for allocation failures. Each handle owns its model, writable resources and Heartbeat connection. Concurrent instances can share decoded input data. The client API leaves the camera and Lighting alone. Parts are anchored visuals with collision, touch and ray queries disabled. Use separate gameplay proxies. The pivot transforms the normalized geometry, lights, particles and returned joint frames. The original Blender units and object hierarchy are not preserved.

- `handle("model")` returns the Model. The player controls particle visibility. Leave particle parts’ `Transparency` unchanged because seeks skip parts the player already hid.
- `handle("clear")` disconnects and destroys the model and owned resources. Destroying the model also releases resources. Use clear when removing it from the hierarchy.
- `handle("seek", seconds)` pauses playback and samples the animation. `handle("play", rate)` loops and `handle("stop")` pauses. A static scene needs no play command. `handle("joint", "Rig/Bone")` returns a world CFrame for the given packet name.
- The package has been exercised in Studio Edit mode and a standalone local Studio client. Before shipping, check [EditableMesh](https://create.roblox.com/docs/reference/engine/classes/EditableMesh) and [EditableImage](https://create.roblox.com/docs/reference/engine/classes/EditableImage) permissions, device memory limits and actual client performance. A simulated phone viewport still runs on desktop hardware. Server state, multiplayer replication and published games are outside these tests.

## Reducing editable memory

For repeated static props, use `create("new", {shareStatic = true})` when you can treat mesh and map content as read-only. Overlapping handles reuse image maps across detail levels and mesh content within each level. Each gets its own Model, parts, pivot and SurfaceAppearance clones. **Do not edit or destroy shared content**, including editable objects reached through `MeshContent.Object`. Clear each handle normally. The last release frees the pool, so a later mount builds fresh content.

Without a light rig, sharing is opt-in even if other handles already share the same prop. It requires a single pose per part, no skinning, bones, cloth, colliders, obstacles or particles, and no live simulation. Repeated samples of the same pose qualify. [Relightable profiles](relighting.md) continue to share maps and static meshes by default while keeping lights and deforming meshes private. Fitted camera-dependent lighting always uses private resources.

For static scenery, try `local handle = create("new", {freezeStatic = true})` in a protected call. The default remains editable. This option converts each finished static mesh to [session-scoped content](https://devforum.roblox.com/t/4541898) and immediately destroys its editable copy. It keeps one temporary editable mesh per sequential mount. Existing rigged, sampled, cloth and collider meshes keep their editable storage, as do the image maps required by `CreateSurfaceAppearanceAsync`. The two modes have separate sharing pools. Use the same mode for repeated instances.

Conversion can take extra time at first mount and has a separate storage limit. It cannot help if the first editable allocation already fails. If an asset exceeds the device budget, use the mobile profile, reduce atlas resolution, lower the triangle budget or split the environment into sections that can unload independently. Keep repeated props as instances. A single merged mesh can force offscreen details to render and still needs its vertices and textures. Display parts use box collision geometry with collision, queries and touch disabled. Cloth contacts use the simulation's own geometry.

For the static relighting suite, add `--freeze-static` to `scripts/client_probe.py --relight` and use a new probe name. The probe checks the mesh content type after releasing one of two instances. Total Studio process memory includes other systems and does not measure editable asset budget.

On the eight lighting modules in Studio Play, freezing converted all 26 static pieces. Median first mount grew from 22 ms to 101 ms in a pilot. Median repeat mount stayed below 0.3 ms. Use it when editable mesh capacity is the constraint and preload outside the gameplay loop. Test memory and frame times on your target device.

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
-- Keep the handle live for the contact example below.
```

Use a mesh with Blender's Cloth modifier and optional pin group. Default playback follows Blender's samples. In live mode the first pose defines the rest shape. The solver welds split vertices by source ID, applies gravity and wind in scene coordinates, projects distance and bending constraints, resolves contacts and recomputes normals. It accepts up to 4,096 welded points, integrates at 60 Hz with five constraint iterations and caps catch-up at four steps. Wind magnitude is limited to 100. Recreate the instance to reset the solver.

### Contact settings

Enable self-collision in the Blender Cloth modifier or request `selfCollision=true` when creating a live handle. Blender's self-distance is converted into normalized scene units. An explicit `thickness` overrides it in studs. The fallback is 0.035 studs. A spatial grid finds nearby panels within the same source object, including across material and UV splits. Nonadjacent vertex/triangle pairs are projected onto the previous side of the cloth with barycentric pin weights. Set `selfCollision=false` for a control.

Add Collision modifiers to visible sphere and cuboid mesh objects. Export a frame range to capture movement. Uniformly scaled spheres and eight-corner boxes support translation, rotation and changes of size. Unsupported shapes produce `unsupported_collider`. The player interpolates the primitive's position, rotation and dimensions at fixed physics steps. Rigid collider meshes follow the same frame as the solver. A manual step advances the sampled tracks up to the last key. Play loops them. Seeking or wrapping moves the obstacles directly to the new sample. The live sheet retains its state. Set `collisions=false` to skip imported obstacles.

Use the live `flag` handle above to supply external proxies before each step. The list replaces the prior list and uses stable array indices for swept motion. Pass an empty list to detach all proxies. The client owns the actual gameplay objects. This example uses a spherical part and a box.

```luau
flag("obstacles", {
    {frame = ball.CFrame, radius = ball.Size.X/2},
    {frame = platform.CFrame, size = platform.Size},
})
flag("step", 1/60)
-- When unloading the cloth
flag("clear")
```

Proxy CFrames are in world space. Up to 32 external obstacles are accepted. Sphere and box contacts use relative vertex sweeps plus triangle closest-point and separating-axis tests. `stats` exposes cumulative correction counts in `contacts`, `faceContacts` and `selfContacts`. The runtime penetration statistic measures vertices. The independent probe additionally samples mesh edges and face interiors.

Self-collision includes nonadjacent edge interiors. `edgeCollision=false` disables just the segment pass. The `edgeContacts` counter tracks corrections. Near-parallel segments and endpoint contacts rely on the vertex/face solver. Self-contact is discrete. Fast folds, isolated grazing edges and large rotations between samples can tunnel.

Visible mesh obstacles that cannot be represented by a sphere or box use the compiled triangles at the selected LOD. A bounding volume hierarchy follows the sampled pose. The two-sided test checks moving cloth vertices against triangles, including relative plane crossings. It can miss cloth faces spanning narrow projections. Native skinned obstacles and live cloth as an external obstacle are unsupported. `mesh_colliders` counts source objects and `meshContacts` counts vertex corrections. The penetration statistic covers primitive shapes only.

For skeletal attachments place an Armature modifier before Cloth, set a cloth pin group and export the animated frame range. Pin targets interpolate the evaluated vertex positions. Free points still simulate. Use `animatedPins=false` to keep anchors at the initial pose. Pin drift is relative to the current target. These are sampled attachments, so a separate character animation playing outside the package will not retarget them. Use dense enough geometry to preserve pins. Profile the intended devices with the [client probe](advanced.md).

## Materials and static combined lighting

To keep view-dependent lighting in Roblox's renderer, use `--native-materials-only` or the worker field `native_materials_only`. The compiler keeps view-independent color, normal, metalness and roughness channels for [SurfaceAppearance](https://create.roblox.com/docs/reference/engine/classes/SurfaceAppearance). These maps can include static procedural channel bakes. The flag conflicts with `--bake-lighting`. It checks source glTF material extensions before they can disappear from the imported graph and traverses connected Blender shader nodes. It conservatively rejects unsupported features including Fresnel inputs, groups, transmission, non-default IOR, iridescence, anisotropy, sheen, mixed surfaces and camera-space coordinates. Direct preflight failures return exit 2 and list the reasons in `stage/material-blockers.json`. Old stages without an audit must be re-extracted. A permissive build records `material_blockers` in the manifest.

Before auditing, a root Mix Shader can collapse identical branches, an unlinked factor of zero or one, or two otherwise equal opaque dielectric Principled shaders with different constant base colors. The latter uses a scene-linear color blend with the same roughness and reflection parameters. The `simplified_pbr` diagnostic identifies the rule. Different roughnesses remain a mix. This is a compatibility check for known losses. It cannot certify pixel equivalence. Roblox controls the actual lighting model, exposure and reflections. For an unsupported material, author a native alternative or render the required camera views offline in Blender. A single static map cannot preserve the angular response for a freely moving camera. See [additional validation assets](contacts.md).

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

Follow [managed Studio validation](studio.md). Only in the matching local Edit session, run [the Luau probe](../tests/test_runtime.luau) through the Studio adapter before managed capture. It exercises two independent live cloth instances, opposite winds over 90 steps, obstacle contact, pin stability, a second-level native rig, camera isolation and cleanup. Record returned JSON separately. Managed capture checks the lighting preview. The two inserted modules keep their own data and run without the inspection API.

## Additional model pool

Six CC0 packs from Kenney are hash-locked in [holdout.py](../scripts/holdout.py). Each retains its own palette. The 87 development models come from [Commercial](https://kenney.nl/assets/city-kit-commercial) and [Watercraft](https://kenney.nl/assets/watercraft-kit). All 333 validation models come from [Suburban](https://kenney.nl/assets/city-kit-suburban), [Fantasy Town](https://kenney.nl/assets/fantasy-town-kit), [Castle](https://kenney.nl/assets/castle-kit) and [Car](https://kenney.nl/assets/car-kit). There are no matching GLB hashes in the older 669-model pool. The split holds out whole libraries. Local files are visible to agents with checkout access.

```powershell
python scripts/holdout.py development --fresh --name second-dev
python scripts/score_holdout.py development second-dev second-dev-check --fresh
python scripts/holdout.py private --fresh --name second-private
python scripts/score_holdout.py private second-private second-private-check --fresh
```

The flag selects this fixed collection. A repeated run is a regression test. Reserve new packs for future independent evaluations. The scorer reports first-view unlit appearance and silhouette, with Blender preparation excluded from worker time.
