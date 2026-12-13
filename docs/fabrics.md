# Cloth and feathers

[The generator](../blender/fabrics.py) builds all geometry, patterns and animation from scratch. These are original procedural assets made for redistribution with the benchmark. They have no downloaded dependencies or third-party source art.

| Case | Motion and visual challenge | Triangles per frame | Largest JSON in bytes |
|---|---|---:|---:|
| weave | A tapestry hangs from two corners. The hem catches on an offset striped sphere, compressing a stepped diamond pattern. | 5,564 | 271,087 |
| dropped | A tilted plaid scarf falls freely. Its edges curl around the rim of a turned stand, hiding the top and part of the stem. | 4,940 | 243,512 |
| plume | A peacock feather bends, tilts and twists. The eye pattern crosses 168 separate barbs. Another 26 fine filaments curl around the tapered shaft. | 6,084 | 508,889 |
| wingbeat | Four overlapping rows of 19 feathers roll and lift with a delay at the tips. Each has two curved vanes and a raised shaft. | 5,472 | 348,427 |

Both cloth cases use Blender Cloth on 45 × 49 vertices, with an explicit collision modifier on the obstacle. Each simulation starts from its own rest pose and advances every frame from 1 to 32. The source quads get a fixed diagonal **after** simulation so the triangle indices and material assignments stay constant. As a control, removing the obstacle's collision modifier left frames 1 and 8 unchanged in both tests. By frame 32 the largest vertex displacements from the control were 1.98 and 2.09 Blender units for weave and dropped respectively.

The bird cases use analytic deformations. Plume uses a local random generator seeded with 31 for repeatable variation. Each sample stores world-space vertices and indexed triangles with linear emission colors. The fixed camera sits at (0, −8, 0), faces +Y and has a 36° field of view. Cycles uses 32 samples, seed 187, Standard color management, black surroundings and no denoising, adaptive sampling or dithering.

## Reproduce

Run from the repository root with Blender 4.5.17 LTS (build 2f5ec98689b8). Use an empty staging directory under the checkout. The generator writes only the four case directories beneath its output argument.

```powershell
$blender = (Get-ChildItem "$env:LOCALAPPDATA/Programs/Blender Foundation/*4.5*/blender.exe" |
    Select-Object -First 1).FullName
$stage = ".local/fabrics/$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Force "$stage/tmp" | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path "$stage/tmp").Path
& $blender -b --factory-startup --disable-autoexec -t 4 --python-exit-code 1 --python blender/fabrics.py -- "$stage/fixtures"
```

Compare exact JSON and decoded 256 × 256 RGB pixels for frames 1, 8, 16, 24 and 32. PNG metadata can vary. The table gives SHA-256 over each case's five JSON files concatenated in that frame order with no separators.

| Case | SHA-256 |
|---|---|
| weave | `fb91741e8ae16dac886e27cb386f08db208827cc1d906f42d453c89b4e09090f` |
| dropped | `0f1896b35a944fa98ff904f915292feb32497e804747366a58882725d93a3f7d` |
| plume | `f24a3eeff400840da5da6a979f6b8b23aac0d99b0b44068c3bec2dcbb12587be` |
| wingbeat | `23df9b8a106b0698274eeb907b10e29a931b0d563b0a9d2f1d8c36df63203bf3` |

## Limits

These snapshots test pose transfer, contact silhouettes, occlusion and sampling of thin edges. They do not measure solver accuracy in Roblox, continuous playback, rig fidelity, lighting or material response. Cloth self-collision is off. Feather strips have no thickness and can intersect. Subpixel strands are sensitive to rasterizer coverage. Solver and render results can drift across Blender builds or hardware. Compare Studio captures separately before drawing conclusions about target quality.
