# Cloth, shader and client validation

Use the [scene setup](scenes.md) with a release build, Python, Pillow and NumPy. Keep evidence in fresh run directories. The two Studio workflows below use different places. The visual benchmark stays in Edit mode. The local client probe has its own entry point, scripts and session name.

## Contact and material controls

```powershell
cargo build --release --locked
python scripts/test_contacts.py --name physics
python scripts/test_advanced.py --base physics --name extended
pwsh -File scripts/studio-session.ps1 Start -Run extended -Owner compiler
```

In the exact owned local editor, run [the original contact controls](../scripts/test_contacts.luau) and [the new controls](../scripts/test_advanced.luau). Save both returned JSON strings and finish through [managed capture](studio.md). The new test reads the resulting mesh positions after each of 72 fixed steps. Each positive case has a disabled control.

- Two narrow perpendicular strips cross between vertices. Measure the height of both moving edges where they intersect the lower strip's centerline.
- A moving concave trough tests two-sided mesh contacts at a crease. Independently interpolate its displayed profile under the sheet vertices.
- A translating bone drives a pin group on a sail. Compare the displayed seam to the relative joint transform. The error limit is 0.001 studs.

[The original Blender generator](../blender/advanced_probe.py) also builds five shader cases. The native-only build must collapse identical branches and constant endpoints, match a hand-authored dielectric blend byte for byte, and reject a pair that differs in roughness.

## Calibrated studio fitting

Use `target/release/brc --input <opaque.glb> --fit-studio-lighting --name product` for a static product turntable. The worker key is `fit_studio_lighting`. Use a single sample and an atlas of 32 to 512 pixels per side. The compiler rejects combinations with `--native-materials-only` or `--bake-lighting`. To refit an extracted stage, give the compiler just the `.brcstage` input and a fresh name. Keep the 32 probe PNGs beside it.

1. Blender packs a separate UV set. It adds two area lights and a gray world, then measures each texel with Cycles from 32 evenly spaced directions. The fit assumes a fixed rig. Use an asset without other scene lights. The probes sample the material in UV space. The compiler has no access to the evaluation images or camera list.
2. Rust rejects back-facing samples and inverts the response measured from a grayscale ramp in Studio. It estimates the base from the lower eighth of the measurements. It fits up to three positive RGB reflection lobes per texel with a second pass to correct overlaps. The candidate shapes use GGX effective roughness or a flat peak for a rectangular light. The fitted widths include light size and tone mapping. They do not recover unique source roughness or metalness values.
3. One packet contains the base, sparse lobe parameters and a shared lookup table. The client evaluates these parameters into one EditableImage when the camera crosses an azimuth bin (256 per revolution). All three captures use the same mounted instance. Neither the source probes nor separate camera textures ship in the packet.

Use white Ambient and OutdoorAmbient, zero Brightness, ExposureCompensation, EnvironmentDiffuseScale and EnvironmentSpecularScale, and disable GlobalShadows. The managed test sets these in its disposable place. The emitted module leaves global lighting alone. The baked response assumes a dielectric carrier with roughness 1 and metalness 0. To check calibration, render a 256-column grayscale ramp on that carrier at neutral exposure and sample columns 4, 12, …, 252. Compare them with the response table in [lighting.rs](../src/scene/lighting.rs). Keep black and white endpoints pinned.

The fit targets a horizontal orbit at about 14 degrees elevation and a radius of 1.5 times the scene diagonal. It cannot follow new lights, moving geometry, arbitrary camera elevations or transmission. The appearance is view-dependent. The unlit CPU preview and exported ColorMap show the base layer only. Fitting adds offline renders, packet size and a client pixel update on camera motion. Profile before deploying on mobile.

## Three-view comparisons

Fetch the [pinned GLBs](contacts.md) first with `python scripts/test_surfaces.py --name fetched`. The following command accepts one or more distinct model names. Omit the names for the default three models. Use opaque models for the two-backdrop silhouette test.

```powershell
python scripts/angles.py build orbit CompareMetallic CompareClearcoat CompareSheen
python scripts/test_light_fit.py orbit
pwsh -File scripts/studio-session.ps1 Start -Run orbit -Owner compiler
```

The benchmark defaults to the fitted 512-pixel atlas. The optional second command validates lobe offsets, checks native-only rejection and verifies packet hashes after a fresh Rust fit. Append `--no-fit-studio-lighting` to the build command and skip the second command for the original 256-pixel material export and default Studio lighting. In the [managed capture example](studio.md) use the following capture callback with the registered session and the new run name. Keep reuse off.

```js
const orbit = await read("angle_capture")
const normal = await read("studio-capture")
const capture = async options => {
    await orbit(options)
    return normal(options)
}
```

After the wrapper closes the session run `python scripts/angles.py score orbit --gate`. Exit 1 indicates a metric miss. Without `--gate` the command writes the same report for exploratory work. Treat missing evidence or exceptions as invalid runs. Inspect `angles.json`, the raw light and dark JPEGs and each `-diff.png`. Magenta indicates silhouette differences. Other colors represent absolute RGB differences within the overlap.

Camera transforms come from the original Cycles scene and the exported normalization matrix. World up is aligned once for the whole orbit. The scorer crops the central square, estimates foreground from the difference between black and white backdrops, and reports silhouette IoU and mean absolute sRGB error over the shared foreground. Limits are 0.95 and 0.06 respectively. They are diagnostic goals for lit comparisons. Cycles area lights, world illumination, exposure and reflections differ from Studio. A miss can come from the lighting environment, shader translation or both. Keep these reports separate from the unlit baseline. No camera or score data enters the compiler.

## Client timing

```powershell
python scripts/client_probe.py local-client physics-fold_contact extended-trough extended-sail
pwsh -File scripts/client-session.ps1 Start -Run local-client
```

This creates a separate unpublished ClientProbe place using only the emitted game modules and a small profiler. The launcher uses the workspace's shared `scripts/studio-runtime.ps1` process manager. Match the exact ClientProbe filename and verify PlaceId zero. Run its local client, read the JSON records printed under BRCProfile or the client ReplicatedStorage attributes after Finished equals the module count, then stop the client. Repeat with Studio device presets, restoring the default afterwards. Close only the registered process via `pwsh -File scripts/client-session.ps1 Stop -RunId <id>`. Never put the runner in a game or start Play in Benchmark.

The [profiler](../scripts/client_profile.luau) mounts one scene at a time, warms up for 30 heartbeats and measures 120 fixed solver steps by default. It records mounting time, step and heartbeat distributions, viewport, touch capability and process-wide memory snapshots. The 60 Hz check covers solver time only. GPU cost, other scripts and scheduling also affect frame rate. Process memory includes unrelated loading and collection. Studio device simulation changes input and viewport and still runs on desktop hardware.

For measurements in an authorized test client, the profiler itself can be called from a LocalScript with `require(profileModule)(sceneModule, {live=true}, 600)`. It returns a table and clears its own scene. Check the studio and running fields, device model and actual viewport when interpreting the result. Do not mix Studio and physical-device observations.
