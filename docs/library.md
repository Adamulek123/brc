# Textured library turntables

The [library manifest](../assets/library/cases.json) defines four samples per model. The [source lock](../assets/library/sources.json) records the exact SHA-256 of each original GLB, the model directory, starting yaw, pitch and upstream revision. The test exercises UV interpolation, fine texture detail and self-occlusion on real geometry.

## Provenance

All four model notices below specify [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/legalcode). Meshes, albedos and rendered views derive from the uncompressed `glTF-Binary` variants of [Khronos glTF Sample Assets at e124e8d8](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models). Each download URL follows `https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/{revision}/Models/{name}/glTF-Binary/{name}.glb`.

| Case | Model and legal notice | Upstream credit | Triangles | Detail |
|---|---|---|---:|---|
| lib_bottle | [WaterBottle](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/WaterBottle/README.md) | © 2017 Public, Microsoft | 4,510 | Curved label, lettering, lower sleeve |
| lib_boombox | [BoomBox](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/BoomBox/README.md) | © 2017 Public, Microsoft | 6,036 | Grille pattern, handle and antenna |
| lib_lantern | [Lantern](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/Lantern/README.md) | © 2017 Microsoft, sbtron | 5,394 | Post, chain and hanging lamp sharing one atlas |
| lib_fish | [BarramundiFish](https://github.com/KhronosGroup/glTF-Sample-Assets/blob/e124e8d8d7330a5372bc2b4d00d39a4a9d7997ea/Models/BarramundiFish/README.md) | © 2017 Public, Microsoft | 3,864 | Scales, thin fins and a foreshortened view |

Lantern also credits Frank Galligan (2018, CC0) for its separate Draco variant. This pack uses the original mesh.

## Rebuild and compare

From the repository root, use PowerShell 7, Blender 4.5.17 LTS and Python with Pillow. Set `BLENDER` to the Blender executable if discovery fails.

```powershell
pwsh -File scripts/library.ps1
```

The [wrapper](../scripts/library.ps1) checks SHA-256 on downloads and cache hits. Use `-FetchOnly` to populate the ignored `.local/library/glb` directory without rendering. The first fetch requires network access. The full command stages output and a Blender log in a fresh `.local/library/build-*` directory and compares exact JSON bytes and decoded RGB pixels against the fixtures. It leaves existing fixtures untouched. Blender stamps PNG metadata, so PNG file hashes can differ. Blender versions and hardware can also affect the render.

The [generator](../blender/library.py) accepts a destination directory after `--`. For a standalone render after fetching, set `TEMP` and `TMP` to the local scratch directory and provide an unused output path.

```powershell
$env:TEMP = $env:TMP = (Resolve-Path .local/library/tmp).Path
& $env:BLENDER -b --factory-startup --disable-autoexec -t 4 --python-exit-code 1 --python blender/library.py -- .local/library/manual
```

## Extraction and limits

Blender bakes the imported world transforms into the mesh coordinates, centers the combined bounding box, rotates about Z by the starting yaw plus 55° per step, then pitches about X. Frame IDs 1–4 represent turntable steps, starting at step zero. One uniform scale per model fits all four projected views inside the central 88% of the square. The camera stays at (0, −8, 0), looking along +Y with a 36° field of view.

All source triangles survive. Each JSON holds evaluated world vertices, triangle indices with material slot zero, and three original Blender UV pairs per triangle in the unit square. Each case uses one 512×512 RGB base-color PNG. Blender follows the imported Base Color socket, resizes the image, saves it and reloads that exact file for the emission shader. Cycles renders opaque 256×256 RGB on black with Standard color management, 32 fixed samples, no denoising and no lights.

These are rigid snapshots. The renders omit original emissive effects, normal maps, metallic response, occlusion, shadows and animation. Dark surface regions can fall below the benchmark foreground threshold, especially on the radio and fish. The third fish and lamp views deliberately show strong foreshortening.
