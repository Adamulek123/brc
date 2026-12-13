# Emissive effects

[effects.py](../blender/effects.py) generates four original sequences from code. All geometry, motion and palettes originate in that script. No external models, textures, caches or downloads are needed. The checked-in fixtures were rendered with Blender 4.5.17 LTS for sample IDs 2, 6, 10, 14 and 18.

| Case | Source of motion | What changes across samples | Triangles per sample |
| --- | --- | --- | ---: |
| thunder | Authored, seeded recursive subdivision | A forked discharge links a moving source and impact. Fine branches split off the main stroke and cross sparks and rotating arcs. | 2,010–2,058 |
| chain | Analytical node orbits and seeded discharges | A pulse advances around five moving nodes. Secondary paths break away and rejoin links at different depths. | 2,716–2,940 |
| vortex | Analytical spiral with seeded scatter | Three tilted arms shear around a central opening. Hundreds of two-tone shards move inward, disappear and respawn along broken ribbons. | 3,498–3,536 |
| comet | Blender Newtonian particle simulation with authored mesh details | Particles emerge from staggered lanes, accelerate under gravity and expire at varying ages. Nested trails follow each live particle's position history. | 1,428–1,614 |

The comet emitter uses seed 37, 24 births over Blender frames 1–46 and a nominal lifetime of 17 frames with 12% randomness. The generator advances every tick at the factory default 24 fps. An 18-frame warm-up gives sample 2 an existing shower. Sample IDs map to simulation ticks 20, 24, 28, 32 and 36. Only live particles contribute to the exported effect. Each trail uses up to 13 recorded positions. The star field, heads and wake fragments are procedural decorations.

## Rebuild in isolation

Run from the repository root in PowerShell. Pass a staging directory after the double dash. The script creates four case directories there and writes only numbered JSON and PNG pairs.

```powershell
$blender = (Get-ChildItem "$env:LOCALAPPDATA/Programs/Blender Foundation/*4.5*/blender.exe" |
    Select-Object -First 1).FullName
$stage = ".local/effects/$([guid]::NewGuid().ToString('N'))"
$env:TEMP = $env:TMP = (New-Item -ItemType Directory -Force "$stage/tmp").FullName
& $blender -b --factory-startup --disable-autoexec -t 4 --python-exit-code 1 --python blender/effects.py -- "$stage/fixtures"
if ($LASTEXITCODE -ne 0) { throw 'Effects build failed' }
```

Compare the exact JSON bytes and decoded RGB pixels against the matching four fixture directories. Blender can change PNG metadata between runs. Inspect any drift before accepting a rebuild.

## Scope of the test

Each scene uses the same fixed camera at (0, −8, 0), 36° field of view, 256 × 256 opaque black background and Standard view transform. Cycles uses 48 samples per pixel without denoising, adaptive sampling or bloom. The script converts palette entries from sRGB to linear RGB and supplies the same values to emission shaders and the exported material slots. The evaluated mesh provides world-space vertices and indexed loop triangles. Each JSON file stays below 1,700,000 bytes and 6,000 triangles.

The flat colors, tapered ribbons and small facets stress coverage, depth ordering and temporal differences. Many strokes face the reference camera. These samples cover a fixed view and discrete poses. They do not measure free-camera appearance, interpolation, live particle playback, native beam rendering, transparency or runtime cost.
