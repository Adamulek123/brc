# Sampled skeletal animation

The [rig manifest](../assets/rigs/cases.json) contains six samples per clip. Frame numbers are Blender frames at 24 fps, with frame 0 at the start of the imported action. Both Fox sequences stop before the loop repeats. RiggedFigure includes both endpoints.

| Case | Model and action | Frames | Triangles per frame | Motion |
|---|---|---|---:|---|
| rig_run | Fox · Run | 0, 5, 10, 15, 20, 25 | 576 | Side view of a running stride, with legs crossing under the body |
| rig_survey | Fox · Survey | 0, 14, 28, 42, 56, 70 | 576 | Three-quarter view of head turns and tail movement |
| rig_figure | RiggedFigure · Anim_0 | 0, 6, 12, 18, 24, 30 | 256 | A jointed figure lifts both arms and tilts its head |

## Credits and license

The fetch script also verifies two more sources for native skinning tests. [CesiumMan](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/CesiumMan/README.md) and [RiggedSimple](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/RiggedSimple/README.md) are © 2017 Cesium under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The Cesium logo is subject to the separate notice in CesiumMan's credits. Local tests convert them into normalized, quantized Roblox parts, atlas textures and bone tracks. The source models and conversions stay outside Git.

The [source lock](../assets/rigs/sources.json) pins both original Khronos glTF Sample Assets by revision and SHA-256. The derived meshes, albedos and renders in these three fixture directories are distributed under [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/legalcode). Retain these credits and the description of changes when redistributing the adaptations.

**Fox** · [Original GLB](https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/Fox/glTF-Binary/Fox.glb) · [Khronos notice](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/Fox/README.md)

- [PixelMannen](https://opengameart.org/content/fox-and-shiba) created the base model, © 2014 Public, [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/legalcode).
- [tomkranis](https://sketchfab.com/3d-models/low-poly-fox-by-pixelmannen-animated-371dea88d7e04a76af5763f2a36866bc) created the rig and animations, © 2014 tomkranis, CC BY 4.0.
- [@AsoboStudio and @scurest](https://github.com/KhronosGroup/glTF-Sample-Models/pull/150#issuecomment-406300118) converted the asset to glTF, © 2017 @AsoboStudio and @scurest, CC BY 4.0.

**Rigged Figure** · [Original GLB](https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/RiggedFigure/glTF-Binary/RiggedFigure.glb) · [Khronos notice](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/RiggedFigure/README.md)

Cesium created the complete asset, © 2017 Cesium, CC BY 4.0. Blender names its single unnamed animation `Anim_0`.

## Adaptations and scope

The [generator](../blender/rigs.py) selects one imported armature action and disables NLA blending. It fits one parent transform to the evaluated vertices of all six poses, preserving the bind transforms and all source triangles. Yaw about Z and pitch about X come from the source lock. The camera stays at (0, −8, 0), facing +Y with a 36° field of view. Each pose fits inside the central 88% of the image.

Each snapshot contains the evaluated world positions and triangle indices. Fox retains its per-corner UVs and uses a 512×512 RGB albedo downsampled from the original 1024×1024 texture. Blender reloads the exported PNG for rendering. RiggedFigure uses its original uniform linear base color of approximately (0.8, 0.8, 0.8). Both use emission in place of PBR shading. Cycles renders opaque 256×256 RGB on black with the Standard view transform, 32 fixed samples, no lights and no denoising.

The snapshots test pose transfer and visible differences between samples. They omit joint weights and animation curves. They cannot establish runtime skinning, interpolation quality or playback speed.

## Rebuild

Use PowerShell 7, Blender 4.5.17 LTS and Python 3.10+ with Pillow from the repository root. Set `BLENDER` to the executable if needed.

```powershell
pwsh -File scripts/rigs.ps1
```

The [wrapper](../scripts/rigs.ps1) checks both downloaded and cached GLBs in `.local/rigs/glb`. Use `-FetchOnly` to prepare this cache. A full run launches Blender with factory startup and auto-execution disabled, then stages fixtures and a log under a fresh `.local/rigs/build-*` directory. Existing fixtures remain untouched.

The [verifier](../assets/rigs/verify.py) compares exact JSON bytes and decoded RGB pixels, ignoring Blender's time-dependent PNG metadata. It checks projected bounds, image margins, distinct views and changes in distances between vertices to rule out rigid motion alone. Other Blender versions or hardware can produce differences.
