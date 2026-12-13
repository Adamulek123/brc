# Contact and material validation

## Cloth

Build a release binary and set BLENDER as described in [scene setup](scenes.md). Run from the compiler repository root with a fresh name.

```powershell
python scripts/test_contacts.py --name cloth-physics
pwsh -File scripts/studio-session.ps1 Start -Run cloth-physics -Owner compiler
```

[The Blender generator](../blender/contact_probe.py) creates three original scenes. The harness checks the exported tracks and part metadata, rejects a truncated animation and inserts the emitted game modules into a disposable local bench. The moving scenes use 13 samples across 37 Blender frames at 30 fps. The folded sheet uses just one pose.

Follow [managed capture](studio.md). Match the registered local file in Edit mode. Run [test_contacts.luau](../scripts/test_contacts.luau) through the Studio adapter, keep the returned JSON, then run [show_contacts.luau](../scripts/show_contacts.luau) and inspect a screenshot after rendering settles. Check that all three cloth surfaces are visible. Destroy only the probe's `workspace.ContactReview` folder before the standard managed capture of the initial pose. The wrapper stops the owned process. Retain the screenshot separately. No playtest or upload is needed.

- The folded strip is connected across a curved hinge and split across materials. The test samples the actual EditableMesh upper panel inside the fixed lower panel footprint every step. It requires a positive clearance above 0.05 studs and an unambiguous crossing in the disabled control.
- The striped sheets meet a lifting sphere or rotating cuboid. The probe checks the posed mesh in collider space at vertices, triangle edge midpoints and centroids over 72 fixed steps. It requires movement, contact, pin stability, a height change relative to the disabled control and less than 0.0001 studs of sampled overlap.
- The external control feeds world-space sphere transforms into a translated and rotated instance. Collider dimensions and playback details are in [the runtime guide](runtime.md).

The checks are discrete. They do not prove a continuous collision guarantee or equivalence to Blender's cloth solver. Measure live performance separately. `stepMs` excludes probe sampling and rendering.

## View-dependent shading

```powershell
python scripts/test_surfaces.py --name angular --views
target/release/brc --input .local/surfaces/CompareMetallic.glb --native-materials-only --name metal
```

The [17 pinned source models](../assets/surfaces.json) exercise metallic/roughness, anisotropy, clearcoat, dispersion, iridescence, sheen, specular and transmission. The script downloads the original GLBs, verifies SHA-256, compiles all of them, then checks the strict policy against each stage. The three basic metallic/roughness sources must produce identical strict and permissive packet digests. The other fourteen must give a diagnostic and no strict game module. In particular, iridescence remains visible in the source audit even if Blender drops it during glTF import.

The optional [view renderer](../blender/surface_views.py) makes three independent 256px Cycles renders per asset with fixed studio lighting and a moving camera. It checks for nonblank and distinct frames. Inspect the views under `runs/<name>` alongside `report.json`. These images reflect Blender's interpretation of the imported model. Missing importer features and differences from Studio lighting limit their use for parity claims. No rendered image is used to generate a mesh or texture. These are development cases, separate from the held-out model suite.

## Sources and permissions

The GLBs come from [Khronos glTF Sample Assets at the pinned revision](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models). Original files, local texture conversions, reduced meshes and renders remain outside Git. Keep the corresponding model README and license notices if sharing an adaptation. The Compare models and candle holder include logos covered by separate trademark notices.

| Assets | Creator and terms |
|---|---|
| AnisotropyDiscTest, ClearCoatCarPaint, ClearcoatWicker | Eric Chadwick, [CC0](https://creativecommons.org/publicdomain/zero/1.0/) |
| CompareAnisotropy, CompareClearcoat, CompareDispersion, CompareIridescence, CompareMetallic, CompareSheen, CompareSpecular, CompareTransmission | Eric Chadwick and DGG, CC0, with Khronos glTF mark |
| MetalRoughSpheresNoTextures | Krill Gavrilov, Open CASCADE Draw Harness, CC0 |
| MetalRoughSpheres | Ed Mackey, © 2017 Analytical Graphics, Inc., [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| DispersionTest | Ed Mackey, © 2023 AGI, CC BY 4.0 |
| GlassHurricaneCandleHolder | Eric Chadwick, © 2021 Wayfair, LLC, CC BY 4.0, with Khronos marks |
| IridescenceAbalone | Abby Crawford © 2015, materials by Eric Chadwick © 2023, CC BY 4.0 |
| IridescenceLamp | Eric Chadwick, © 2022 Wayfair, LLC, CC BY 4.0 |
