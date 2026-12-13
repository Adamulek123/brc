# Fit a large GLB to a mobile budget

**Goal** — deliver a Roblox `Scene.rbxmx` from a trusted static GLB. The result is a Roblox module. For an optimized GLB, choose a glTF optimizer. For rigs, animation, baked lighting, unusual shaders or unsupported inputs use the [Blender route](scenes.md) from the full checkout.

## Run from the extracted kit or project root

Use Python 3.10+ with the standard library. The Windows kit includes `brc.exe`. In a checkout, build once with `cargo build --release --locked` and a C++ compiler. Pass `--brc path/to/brc` to select another executable. Use a writable directory. No Blender, Studio, network or account is required for this static path.

The numbers below are an example project policy. Obtain the actual limits from the target game. Keep the GLB and adjacent images unchanged while running.

```powershell
python scripts/fit_glb.py "C:/assets/prop.glb" --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --plan
python scripts/fit_glb.py "C:/assets/prop.glb" --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12
```

Add `--reference "C:/assets/prop-lit.png"` to require a matching first lit view. Use an opaque 256×256 PNG on black with the same camera. An approved full-detail CPU preview can test loss from reduction. It cannot certify Blender or Roblox fidelity. For that check use independent images and then test in Studio and on the target device.

1. The helper starts one local worker and checks capabilities and paths. `--plan` stops before geometry evaluation or writes. The four jobs should report the same `decode_job`.
2. With no `--plan`, it tries the requested budget at 256 and 128 pixels, half at 128 and a quarter at 64. Targets range from 16 to 6,000. Duplicate variants are removed. A hard limit checks actual output because simplification can stall. Each job writes a manifest under a fresh `runs/fit-*` directory. Only resource passes produce a module.
3. Use **only** `selected.module` relative to the working directory. Selection returns the first passing profile in this order. Other modules can exist even after a visual miss. `visual_passed: null` means unscored. Review `issues` and the manifest in `evidence` before using the result. No publishing is performed.

| Exit | Agent action |
|---|---|
| 0 | Read the plan or selected profile. Report actual costs, visual status and the module path. |
| 1 | No candidate passed. Inspect violations and visual metrics. Leave limits unchanged unless the project policy changes. |
| 2 | Correct the path, options or unsupported source. After partial execution use new run names. |

## If nothing fits

| Symptom | Next action |
|---|---|
| Too many triangles or parts | Inspect hard edges, UV seams, disconnected pieces and material boundaries. Simplify a copy upstream. Merge compatible static pieces only after checking pivots, materials and culling. |
| Large textures | Reduce atlas dimensions or remove unused channels at the source. Halving each dimension quarters a full-size map's byte count. |
| Large packet | Inspect vertex duplication, maps and animation samples. The packet excludes the XML wrapper and runtime. |
| Visual miss | Compare the first failed view with full detail. Preserve thin features or texture detail and rerun. The static thresholds are silhouette IoU ≥ 0.95 and foreground color error ≤ 0.06. |
| Compiler peak too high | Try a single profile and downsize source images before import. Output budgets do not cap import memory. |

## Two examples with the same quality gate

These use the pinned Khronos models. To check degradation against the original, generate a full-detail preview once with a fresh name. For a known source and camera, an approved reference can replace this step.

```powershell
.\brc.exe --input "C:/assets/WaterBottle.glb" --direct-glb --relightable --lods 1 --budget 2000000 --name bottle-base
python scripts/fit_glb.py "C:/assets/WaterBottle.glb" --triangles 3000 --texture-bytes 1310720 --packet-bytes 2400000 --parts 12 --reference runs/bottle-base/model/1.png
```

WaterBottle went from 4,510 to 3,000 triangles. Decoded maps dropped from 5 MiB to 1.25 MiB. The selected 256px profile scored 0.972 IoU and 0.0054 color error. Its manifest also reported approximate material lobes. Keep these warnings visible when reporting success.

Reducing BoomBox from 6,036 to 3,000 triangles and from 5 MiB to 320 KiB of decoded maps fits the tighter limits in the first example. Its lit view scored only 0.825 IoU against the full-detail preview. The reference check correctly returned no selection. A byte budget by itself cannot guarantee a good result.

For custom scheduling use [the worker API](agents.md#plan-glb-exports) and [resource definitions](generation.md#enforce-module-limits). Decoded texture bytes exclude mesh memory, temporary allocations and runtime overhead. Check [runtime setup](runtime.md) for client integration.
