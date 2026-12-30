# Offline material fidelity

Run from a trusted BRC checkout with Python 3.11+, NumPy, Pillow, a release binary and Blender 4.5. The benchmark makes new local GLBs, invokes the actual CLI and renders in a separate factory-startup Blender process with auto-execution disabled. Use a fresh output directory.

```sh
python -B scripts/material_fidelity/test_material_fidelity.py
python -B scripts/material_fidelity/test_compiler.py target/release/brc
python -B scripts/material_fidelity/run.py runs/material-01 --brc target/release/brc --blender /path/to/blender
python -B scripts/material_fidelity/score.py runs/material-01
```

On Windows include `.exe` on both executable paths. The first command tests the fixtures and scoring. The second uses only Python's standard library and BRC. It verifies eight modules and reads their color, alpha, metalness and emission bytes. These include two cards with saturated or nearly saturated red emission and one with a stronger cyan surface. The third runs the benchmark and scores it. The fourth rechecks evidence in place without rendering. The manifest uses absolute paths, so keep the directory in place for replay. Use `--repo PATH` if running the scripts outside the checkout. The default `--repeats 2` is the minimum.

Add `--extended` to the third command for nine cases. The additional MIT fixtures include cyan and violet emission over contrasting bases, a jade vessel and an amber vessel with both horizontal axes scaled by 0.85. The last follows the earlier held-out recipe below with a new material name. Replay reads the recorded suite and requires every route and view in it.

A completed run writes `scores.json` and `summary.json` and returns 0 for a pass or 1 for any missed gate, changed output digest or unexpected export outcome. A traceback, missing scores or failed renderer invalidates the run. Only a fresh render creates `captures.sha256.json`. Replay requires that original manifest and stops before updating scores if it is missing or the capture hashes differ. Inspect raw logs and use a new directory. Current known misses are documented below. No evidence here constitutes release approval.

## Protocol

- The five default fixtures are original, redistributable under the repository MIT license. `cases.py` constructs self-contained glTF 2.0 binaries directly. Four double-sided sheets isolate opaque color, straight alpha 0.35, orange emission over a cool base and unit transmission. The fifth is a 48-sided, closed, flat-shaded vessel with separate inner and outer walls, a thicker base, transmission and colored volume attenuation. No external images or network access are needed.
- Each repeat runs `brc optimize INPUT --target roblox-mobile --format FORMAT --json` separately for `glb`, `auto` and `module`. This tests format selection under a fixed target, independent of automatic budget selection. Unsupported requires the specific material refusal, exit 2 and no selected or emitted scene. Other failures stay visible. A successful fit must pass its own resource and visual gate and standalone verification. GLB verification uses the selected SHA-256. The runner also compares each artifact digest against verification.
- `records.json` includes costs, decisions, warnings and fallback reasons. Each trial retains CLI stdout, stderr, command, timing, verification when applicable and BRC evidence. `spec.json` maps each job to its source or verified output and records the binary, script and asset hashes. Identical artifacts share captures **only within a case and repeat**. Repeats recompile, reverify and rerender independently with the same seed. This checks repeatability, not sampling uncertainty.
- `capture.py` imports GLBs at their authored meter scale so absorption retains its physical path length. It uses the checkout's `gallery_render.module` with transparency enabled to decode actual packet geometry, normals, UVs and maps. The source bounds reverse the packet's fixed basis and normalization. No candidate-dependent camera adjustment is allowed. The checkout's Cycles setup selects HIP where available. Cameras look from the front, oblique rear and above the rim with a 3.2 m orthographic width, 160 × 160 pixels, 64 samples, seed 7 and no denoising. Area lights and diffuse fill remain fixed across the dark and light pair. Camera and transmission rays see a uniform 0.02 or 0.82 linear world. The glow and opaque control also get a black world with the lights off.
- `capture.json` records geometry counts, shader node types and device. Keep the scene-linear EXRs, float arrays, independent triangle masks, `captures.sha256.json` and `blender.log`. Each verified trial gets a native-size `review.png` showing source and decoded result in pairs. Missing views, blank references, wrong backgrounds, invalid pixels, clipping and later capture digest changes invalidate scoring. References also check authored opacity and emission.

## Independent checks

Every view must pass each applicable check. The thresholds are local screening choices. They do not change BRC's compiler gates.

| Measurement | Gate | Definition |
|---|---:|---|
| Geometry | ≥ 0.95 | Intersection over union of opaque triangle silhouettes rasterized independently of materials using the camera axes |
| Appearance | ≤ 0.06 | Mean absolute difference in clipped sRGB on each background, over the union of the silhouettes |
| Background response | ≤ 0.08 | Mean absolute per-pixel, per-channel error in `(light − dark) / 0.80` in scene-linear RGB over the same union |
| Emission | ≤ 0.04 | Mean absolute scene-linear RGB error with all lighting off, over the same union |

Response includes optical transmission, reflections along transmitted paths and coverage at edges. It need not equal one minus alpha for refractive glass. Uniform backgrounds cannot measure refraction displacement. The original pane has one interface and no volume. The original vessel's facets, path-dependent absorption and noisy highlights in Cycles are present in the reference. These are Blender comparisons of a glTF import and a decoded surface approximation. Studio alpha ordering, face culling, lighting, bloom, runtime memory and mobile performance remain unmeasured.

## Baseline before the wall correction

[Compact results](measured.json) came from BRC `15f56164b345696998fdbc251af46e99839b4d23`, release 0.2.1, Blender 4.5.17 LTS on HIP Radeon RX 6700 XT, Python 3.12.10, NumPy 2.5.4 and Pillow 12.3.0. The sample records source and output SHA-256 values, per-route extrema and repeat spread. It is descriptive and never read by the runner.

Both repeats selected the same output bytes. Across 30 requests, 22 outputs verified. The eight explicit GLB requests for alpha, glow, pane and tumbler were unsupported. Auto returned modules for those materials with the opaque, non-emissive requirement as the reason. Auto and explicit GLB matched on the opaque sheet. There were 162 Cycles images and 66 scored route/view pairs, including shared captures. The 24 missed pairs were the glow and tumbler on every view of both successful routes and repeats.

| Output | Min IoU | Max dark | Max light | Max response error | Max unlit |
|---|---:|---:|---:|---:|---:|
| Opaque GLB | 1 | 0.00065 | 0.00064 | <0.00001 | 0 |
| Opaque module | 1 | 0.00073 | 0.00072 | <0.00001 | 0 |
| Alpha module | 1 | 0.00235 | 0.00171 | 0.00337 | — |
| Glow module | 1 | 0.04016 | 0.03950 | <0.00001 | **0.04915** |
| Pane module | 1 | 0.03727 | 0.01726 | 0.04755 | — |
| Tumbler module | 0.99920 | **0.21176** | **0.29606** | **0.55037** | — |

The mobile limits were 6,000 triangles, 24 parts, 1,310,720 decoded RGBA bytes and 3,200,000 equivalent packet bytes. All fits used one part. The four sheets used two triangles each. Their packet costs in table order were 744, 744, 743, 786 and 742 bytes. Each cost 16 decoded map bytes except glow at 20. The opaque GLB itself used 1,132 bytes and no embedded images. The tumbler used 672 triangles, 16 decoded map bytes and an 86,097-byte packet.

## Uniform tinted walls

The current fit estimates transmission through two walls. For each linear RGB channel, it squares the slab throughput including absorption. The fourth root of their mean gives the neutral throughput per interface. This preserves mean transmitted energy across four visible interfaces. A runtime that culls the exit faces can show more background. The metalness proxy reserves a share of covered light for the dielectric reflection at normal incidence. Look for `interface_alpha` and `interface_metalness` in the `hollow_glass_proxy` issue.

### First correction in #189

The original front view averaged 0.63825 background response in the source and 0.10350 in the module. The slab model put 129/255 alpha on every face. A view through the vessel crosses the exterior and interior of the near wall, then the interior and exterior of the far wall. Applying a full slab loss at each interface darkened the light background and exaggerated reflections against dark backgrounds.

The adaptive static fit can split the loss across each pair of interfaces. It keeps the original weakest-channel slab throughput `T` and uses `1 − sqrt(T)` coverage at each face. Two faces then transmit `T` before quantization. This changes only the alpha channel in the vessel's own atlas rectangle. The source control and all gates stay unchanged. Look for `hollow_glass_proxy` with `thickness: "uniform"` and `interface_alpha` in the fit issues.

This approximation requires a single closed round shell, a cavity at least 75% of its height, paired thin walls, and an exclusive tile. It targets smooth, untextured, fully transmissive, single-sided dielectrics with constant thickness and moderate colored absorption. The existing clear glass proxy with a varying thickness map stays separate. Open, shared, strongly absorbing or ambiguous volumes keep ordinary handling. One scalar still cannot reproduce colored transmission, refraction or a thicker base. Check both backgrounds and the rim in Studio.

### Results with the correction

The [repeat run](corrected.json) used the same five inputs, CLI requests, cameras, thresholds and HIP device. Only the tumbler module and its auto equivalent changed bytes. The two repeats agreed on each digest. The new alpha is 76/255. The tumbler still uses 672 triangles, one part, 16 decoded texture bytes and 86,097 packet bytes.

| Tumbler view | Dark error before → after | Light error before → after | Response error before → after |
|---|---:|---:|---:|
| Front | 0.19780 → 0.19162 | 0.28187 → 0.17011 | 0.55037 → 0.40070 |
| Rear | 0.18803 → 0.16725 | 0.29606 → 0.18736 | 0.53083 → 0.38469 |
| Rim | 0.21176 → 0.17580 | 0.23669 → 0.15906 | 0.45804 → 0.31827 |

Front response rose to 0.29897 against 0.63825 in the source. The minimum geometric IoU stayed at 0.99920. **All three views still miss the independent appearance and response thresholds.** Glow still misses the unlit limit. The benchmark exits 1 with the same 24 missed comparisons across both repeats.

The active BRC coverage comparison passed with IoU 1 and color error 0.04927 against the unchanged compiler control. The secondary brightness IoU fell from 1 to 0.90676, below 0.95. Inspect this advisory alongside the independent images. A prior experiment with mean-channel attenuation failed the active color check at 0.11018 and fell back to the original material on a smaller atlas. The correction retains the weakest channel.

An additional held-out vessel used the same profile with X and Z multiplied by 0.85, base RGBA `[1, 0.97, 0.90, 1]`, attenuation RGB `[0.8, 0.51, 0.4]`, distance 1.0 and thickness 0.2. Its SHA-256 was `06ac88ad27e98618f7c2137ac8fee5f70c0074d7be5022784f6b8239ca476377`. Across two repeats the worst response error fell from 0.47826 to 0.28526. Worst dark and light errors fell from 0.20721 and 0.21265 to 0.15963 and 0.12005. These still miss the independent limits. Geometry IoU was 1 and the secondary brightness IoU was 0.91139. This separate check is outside the five-case results above.

## Extended comparison after #189

The [nine-case results](extended.json) compare against a fresh run of `dea61456aacf8423f4a900e5f1970c97a57424b8` with the same extended harness. Both runs used Blender 4.5.17 LTS on the same HIP device. Each made 54 requests, verified 38 outputs, rendered 282 images and scored 114 route/view pairs. All source GLBs, CPU control digests and limits matched between builds. Each repeat reproduced the output bytes. No scored metric varied by more than 0.000001 across repeats. The opaque, alpha and thin-pane outputs stayed byte-identical.

The table shows worst errors across views and repeats. Cyan and amber informed development. Violet and jade were held out for this comparison.

| Module | Dark before → after | Light before → after | Response before → after | Unlit before → after |
|---|---:|---:|---:|---:|
| Glow | 0.04016 → 0.02353 | 0.03950 → 0.02314 | <0.00001 both | 0.04915 → 0.02540 |
| Cyan | 0.04305 → 0.05246 | 0.04283 → 0.05223 | <0.00001 both | 0.09384 → 0.03774 |
| Violet | 0.04576 → 0.01988 | 0.04520 → 0.01946 | <0.00001 both | 0.03426 → 0.02608 |
| Tumbler | 0.19162 → 0.15639 | 0.18736 → 0.13047 | 0.40070 → 0.22898 | — |
| Amber | 0.15963 → 0.13068 | 0.12005 → 0.10151 | 0.28526 → 0.19345 | — |
| Jade | 0.16385 → 0.14363 | 0.11547 → 0.11197 | 0.26614 → 0.19137 | — |

Strong constant glow on a plain opaque dielectric shares a tint with the reflective surface. The fit requires the glow to exceed the surface in both the peak and the sum of the linear RGB channels. It blends toward the surface in channels with more emission headroom, then projects the desired glow onto the quantized tint in linear RGB. The fit keeps the original bytes unless the new color and mask reduce the mean absolute error in linear emission. All emission views pass. Cyan is brighter under lighting and has higher lit error in each view.

For glass, the fit reduces the neutral portion of the tint where the diffuse and metallic proxies overlap. The tumbler's interface alpha went from 76 to 34 and metalness from 255 to 69. The active CPU check passed with IoU 1 and color error 0.04993. Its secondary brightness IoU decreased from 0.90676 to 0.90296. Amber and jade now pass the secondary check. Jade's dark rim error rose from 0.13585 to 0.14363.

**Both runs exit 1.** Failures fell from 60 to 36. Every vessel still fails dark, light and response on all three views, both output routes and both repeats. The bases remain too pale and the rims lose contrast. The vessels each use 672 triangles, one part, 16 decoded texture bytes and 86,094–86,099 packet bytes. Each luminous card uses two triangles, one part, 20 decoded texture bytes and 786–788 packet bytes. All costs match the baseline.

## Representational limits

Each view reports `scalar_response_floor` alongside the measured response error. It applies to a straight-alpha blend whose reflected lighting stays fixed across the two backgrounds. At each pixel a neutral filter could choose the median source response. Even that ideal choice would leave a mean absolute error of `(max − min) / 3` over RGB. We average this over the same silhouette union as the gate. The diagnostic includes sampling noise in the source and never participates in compilation or acceptance.

The union always contains the entire reference silhouette. At IoU ≥ 0.95 its area is at most the source area divided by 0.95. Therefore `scalar_response_floor_at_min_iou` multiplies the source-only bound by 0.95. The tumbler's front, rear and rim still require at least 0.10895, 0.10088 and 0.08657 respectively. All exceed the frozen 0.08 gate. Compare `output_response_chroma` for the actual decoded surface. It measures the average output channel range divided by three. Correcting colored absorption would require a renderer that applies independent RGB transmission along the light path. The current decoder ignores the packet's sidedness flag. These bounds describe this Cycles protocol only.

1. **Tinted hollow volumes.** Inspect the pale base and rim, gray walls and missing depth-dependent color on light backgrounds. Straight alpha also depends on which surfaces the importer renders.
2. **Emission with a different base hue.** The `shared_emission_tint` advisory calls for both lit and unlit inspection. The adaptive fit can adjust a constant glow that dominates a plain opaque dielectric. It fits the scalar mask in linear light after sRGB quantization. Independent hues would require a separate emission color.
3. **Passing pane.** The slight cool cast on the light background is lost and the front is brighter against dark. Preserve the existing transparency advisory. Verify overlapping panes in Studio before changing the sheet policy.
