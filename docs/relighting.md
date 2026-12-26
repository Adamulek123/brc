# Dynamic relighting

Use this path when lights or the camera will move in a game. Import one copy of the scene and change light properties at runtime. Both profiles use native SurfaceAppearance maps. Neither evaluates a camera-dependent texture nor reads a reference render during conversion.

```powershell
cargo build --release --locked
target/release/brc --input room.blend --relightable --frames 1:25:2 --name room-full
target/release/brc --input room.blend --mobile --frames 1:25:2 --name room-small
```

A worker accepts the same options in snake case. For example, send `{"input":"room.blend","frames":"1:25:2","mobile":true,"name":"small2"}`. Use a new run name each time. Reuse an extracted .brcstage only if it includes the lights and already has the required atlas size. Older stages reporting unsupported light objects need fresh extraction. The compiler rejects combined lighting, studio fits and their source probes for dynamic jobs. Add `--native-materials-only` to reject known material approximations. Check both `material_blockers` and `issues`.

| Policy | --relightable | --mobile |
|---|---:|---:|
| Default atlas side | 512 | 256 maximum |
| Default triangle target | 18,000 | 6,000 maximum target |
| Default LOD count | 3 | 1 required |
| Imported local shadows | Source setting | Off by default |

A target is soft. Check `triangles[0]` and `budget_limited` for topology the simplifier had to preserve. `texture_rgba_bytes` sums decoded RGBA8 map pixels including 1×1 constants. It excludes mipmaps, meshes, JSON, runtime copies, renderer overhead and allocation limits. `packet_bytes` measures serialized model data. Use the actual profile name and these costs to choose a package before mounting. Shipping both packages in ReplicatedStorage incurs both payloads.

## Playback and control

Insert the emitted Scene.rbxmx as described in the [runtime guide](runtime.md). This example assumes a light named Key and a sun named Day. Only a host that owns global Lighting should run the sun block.

```luau
local create = require(game.ReplicatedStorage.CompiledScene)
local h = create("new", {parent=workspace, pivot=CFrame.new(0, 3, 0)})
h("seek", 0.5)
local key = h("lights").Key
if key then
    key.Color = Color3.fromRGB(180, 220, 255)
    key.Brightness *= 0.5
    key.Parent.CFrame = CFrame.lookAt(Vector3.new(2, 5, 0), Vector3.new(0, 3, 0))
end
local sun = h("suns").Day
if sun and sun.daylight then
    local lighting = game:GetService("Lighting")
    lighting.GeographicLatitude = sun.geographicLatitude
    lighting.ClockTime = sun.clockTime
    lighting.Brightness = sun.brightness
end
-- Call h("clear") when unloading.
```

- A handle owns its local lights. The next seek or playback tick writes the sampled properties again. Use `h("play", 1)` for the whole clip or use a game clock to seek, then apply custom overrides. A paused scene still responds to external light changes. Set `lights=false` at construction to skip all imported lights. Use `lightShadows=false` to suppress local shadows or `lightShadows=true` to honor the source setting on mobile. Scene mounts leave Lighting and the camera alone.
- Point, spot and area sources become PointLight, SpotLight and SurfaceLight on invisible anchored parts. Positions and orientations include the mount pivot. The exporter samples evaluated light transforms, RGB, power, cutoff, cone and panel dimensions at the requested frames. RGB samples convert from linear to sRGB. The player interpolates the sampled properties. Use dense sampling for sharp changes. Shadow flags use the initial state.
- A sun returns a mutable record with world direction toward the source, display color, brightness and the daytime clock and latitude settings. The clock inversion includes the 23.5° tilt. Check `daylight` before using the settings. A game has one global sun. The host chooses how to blend multiple sources, handle a below-horizon direction and translate tint into its own lighting and atmosphere. Restore the game's settings when leaving a preview.
- Concurrent dynamic mounts of one module share immutable images and static EditableMesh data per LOD. The last clear releases them. Animated meshes, skin, live cloth, mesh obstacles and local light state remain per instance. Construction can yield and allocations can fail. Keep a smaller fallback and avoid mounting many unique scenes in a single frame.

## What translates

Sun energy is calibrated to approximately π/2 Blender units per Studio brightness unit under direct white daylight. Local brightness uses one empirical gain per kind, scaled by the squared ratio of model normalization to range. Custom ranges are normalized to studs, with 12 studs as the default and 60 as the maximum. Inspect `approximate_falloff` and `sun_metadata`. Treat large changes in model scale, cutoff or cone angle as new calibration cases.

Native rendering responds to changing environment, exposure, shadows and camera angle. Rectangular panels approximate discs and ellipses. Soft shadows, penumbra, emission profiles, light nodes, light linking, world shaders, indirect bounce, transmission and layered BRDFs can differ from Cycles. The direct-light tests isolate these effects using a black environment with specular response enabled. The harness selects Realistic lighting with prioritized quality in a disposable place. Games control these settings independently.

## Reproduce the lighting sweep

Use the release build, Python with NumPy and Pillow, Blender 4.5 and the [pinned GLBs](contacts.md). Fetch the GLBs first with `python scripts/test_surfaces.py --name fetched` if needed.

```powershell
python scripts/relight.py build lighting
python scripts/test_relight.py lighting
pwsh -File scripts/studio-session.ps1 Start -Run lighting -Owner compiler
```

The build script verifies source hashes, renders Cycles references separately and produces a disposable Benchmark file. The default models are an original six-material rig and the Khronos metallic, clearcoat and sheen tests. For a smaller batch append just `CompareMetallic` to the build command. The worker test checks malformed tracks, budget conflicts, deterministic stage replay and the plain import path.

Use the [managed capture procedure](studio.md) with the exact returned Benchmark filename in Edit mode. Supply the following callback in place of its capture callback. Use a fresh profile label describing the actual viewport and quality. Leave reuse off.

Record `settings().Rendering.EditQualityLevel` in the owned editor before the sweep. Realistic lighting alone does not ensure high-quality rendering. At Level01 the six-sphere calibration scene lost metallic highlights on both editable and static meshes. Compare a Level21 desktop run separately, and restore the original editor level after testing. Low-quality failures still matter for players on those settings.

```js
const sweep = await read("relight_capture")
const normal = await read("studio-capture")
const capture = async options => {
    await sweep(options)
    return normal(options)
}
```

After the wrapper closes the owned process, run `python scripts/ingest.py runs/lighting` for the standard verification frame and `python scripts/relight.py score lighting` for the lighting sweep. Inspect `runs/lighting/relight-scores.json`, the raw captures and the independent Cycles PNGs. Never substitute a CPU preview. A missing capture, changed packet, changed foreground framing or invalid matte invalidates a run.

The full sweep takes 88 Studio JPEGs including 20 backdrop images. It verifies the second rig instance survives clearing the first, checks the sun transform, then keeps the same model mounted throughout each sweep.

- 46 Cycles comparisons cover sun direction, brightness, elevated views and isolated local lights on the rig, plus three daylight directions per library asset, at both budgets. Direct references use Blender Standard, no indirect bounces and transparent film.
- 34 comparisons measure the difference between exports under identical Studio quality and shadow settings. They include mixed lights, an occluder, environment response and exposure. These extra conditions check responsiveness and cross-profile consistency. They have no Cycles ground truth.
- The minimum silhouette IoU is 0.95 and mean absolute sRGB error over the shared foreground must be at most 0.06 for every pair. Additional gates check that lights contribute, color and power overrides work, the blocker changes the image and restoring the original lighting restores the image. The visual sweep enables local shadows on both profiles to isolate export differences. Default shadow cost is measured separately in Play.

## Profile the running client

```powershell
python scripts/client_probe.py --relight phone lighting-R0desktop lighting-R0mobile lighting-R1desktop lighting-R1mobile lighting-R2desktop lighting-R2mobile lighting-R3desktop lighting-R3mobile
pwsh -File scripts/client-session.ps1 Start -Run phone
```

Use a fresh name and the exact ClientProbe filename. Verify that the device is at its default and that the place is local. Never run Play in Benchmark. Using the same `read` helper as above, bind `ownedId` and `runId` to this client session. Run the following in functions.exec.

```js
const profile = await read("relight_client")
text(await profile({studio_id:ownedId,session:runId,root,run:"phone",
    presets:["samsung_galaxy_a06","iphone_17_pro","amazon_fire_hd10_2023","default"]}))
```

The helper checks the owned file and hash, starts and stops Play per preset, saves the raw trials with the preset and place SHA-256, and restores the default simulator. Always close the owned session in a finally block with `pwsh -File scripts/client-session.ps1 Stop -RunId <id>`.

Run `python scripts/score_relight_client.py phone lighting` to produce `client-scores.json`. To test a subset, pass the same preset names after the two run names. All exports in the source plan must be present. Older captures lack the preset and place hash. Rebuild the probe with `client_probe.py --relight` under a fresh name and recapture those trials.

Each measurement mounts the package twice, removes the first copy and moves the camera through a full orbit while seeking the clip. After 30 warmup frames, 120 PreRender intervals measure frame pacing. The step timer covers camera assignment and scene seeking only. The gate requires every p95 interval to fit 30 fps and the p95 script step to fit 60 Hz. Review cold and repeat mount time separately. Startup and initialization order can dominate the first mount. Process memory snapshots include unrelated allocations and garbage collection.

Studio device presets simulate input and viewport on the workstation. For a hardware release test, call the [profiler](../scripts/relight_profile.luau) from an authorized client on real devices, record device, graphics level, thermal state, frame pacing and allocation failures, and repeat under sustained game load. Keep hardware evidence separate from these Studio reports. The probe place and its runner are local tools only.

## Initial validation

The default sweep on Studio 0.750.0.7502041 used 1920×890 JPEGs and Blender 4.5 Cycles references. The local runs are `lighting-verified` and `lighting-client`. All 46 direct comparisons and 34 profile comparisons passed. The worst direct color error was 0.04788 on mobile clearcoat under west light. The lowest silhouette IoU was 0.99637. The largest cross-profile color error was 0.02115 on clearcoat with environment lighting. Restoring daylight produced zero measured difference for every export.

All 32 Studio Play records passed on desktop hardware. The slowest mobile export p95 frame interval was 18.28 ms and the slowest p95 camera and seek step was 0.0891 ms. The first desktop mount took up to 1.63 seconds. Desktop always loaded first, so these runs cannot establish a cold-start speedup. The mobile exports totaled 4.26 MB of packet data and 2.88 MB of decoded textures across the four scenes. Full exports totaled 15.90 MB and 11.53 MB respectively. All four models already fit under the mobile triangle target. This sweep measures atlas and LOD savings and does not establish quality under aggressive geometry reduction.
