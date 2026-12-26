# Backlit glass at the mobile budget

**The [archived stained-glass lamp](measurements/visual-fittings-windows.json) failed independent lighting.** Its shade keeps more color under changing light, but the underside still loses detail and the hanging beads change shape. The base engraving passes its close-up check. The [quality search](quality-search.md) returned exit 1 and selected no module. The model stays in the test set.

## Adaptive fit in the archived screen

The [mobile release check](release-readiness.md#mobile-visual-reliability-on-windows) evaluates both the whole asset and named close-ups. The adaptive reducer keeps several points per cross-section of thin circular rails in backlit assemblies. It checks winding across welded edges so a slot in an open ring stays a slot. The [pendant close-up](measurements/visual-fittings-details-windows.json) still shows gaps in the support hardware and angular beads. Both upper views pass in bright light. The bright underside still exceeds the 0.06 color limit.

On constant-thickness glass with varying color and roughness textures, the importer reserves more atlas area and estimates a single reflection from roughness, pigment and interface loss. Uniform maps keep the plain-material treatment. Clear double-sided sheets split attenuation across the surface tint and coverage. None of these approximations bends a ray through the material. Inspect objects behind the glass and compare both a grazing view and a face-on view under bright lighting.

On filtered panels with a luminous coating, the compiler now reduces the specular contribution where the glow is strongest. Reflected light passes through the interface twice. The glow mask compensates for that attenuation because the target shares a single tint between reflection and emission. Unlit separators keep zero emission. This is an empirical approximation tested on ordinary stained glass. Check high-index materials separately.

### Isolate losses from material conversion

The [source controls](measurements/visual-interfaces-layers-windows.json) compare the original GLB with the same model after disabling individual Principled shader inputs. Each trial starts from a fresh import. Geometry and texture resolution stay unchanged. These controls use the six release views plus six additional views and do not select a module.

For the lamp pendants, changing only the random seed produced 0.03452 color error at 48 samples. Removing clearcoat alone produced 0.00812. Removing transmission alone produced **0.11040** with full silhouette overlap. That last result isolates a color problem even when every triangle survives. The actual mobile fit also loses geometry. The control measures the impact of switching a layer off, without establishing a lower bound for other approximations.

Run this from the checkout after the [production screen](release-readiness.md#mobile-visual-reliability-on-windows). The optional `--regions` flag includes the matched close-up camera for models with named regions.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/lighting_layers.py -- .local/visual .local/layers khronos-carconcept khronos-glassvaseflowers khronos-stainedglasslamp --regions
```

## Earlier atlas experiment

[Measurements](measurements/optics-windows.json) · [Previous adaptive fit](measurements/edge-adaptive-windows.json) · [Previous noise controls](measurements/edge-lighting-noise.json)

### What changed

- For constant-thickness solids, the importer estimates the fraction of light passing through two parallel interfaces at normal incidence. It computes the [glTF reflectance](https://github.com/KhronosGroup/glTF/tree/main/extensions/2.0/Khronos/KHR_materials_ior) from the index of refraction and combines transmission with tint and attenuation. For thin sheets and varying thickness it keeps the earlier estimate. This cannot reproduce background distortion, angle-dependent reflection or internal light transport.
- For an adaptive atlas with a featured backlit panel, BRC fits the glow mask to the source emission in linear RGB. For each channel the tint keeps the brighter of the surface and emitted values. The mask minimizes squared error between the requested glow and the shared tint times the mask. Differently colored light and reflected color still compete for one tint.
- In this layout BRC leaves indirect occlusion out of the color map and reports `ignored_occlusion`. Materials with only occlusion maps can share the narrow column of constant tiles. The lamp's grill, hardware and base each get 77 or 78 × 96 pixels instead of 49 or 50 × 80, including borders. The shade gives up 16 rows. Triangle allocation stays the same. Trials that moved more triangles to the base lost too much silhouette accuracy.

### Results

The lamp used 5,936 triangles, eight mesh parts, 1,310,720 decoded texture bytes and 2,111,443 packet bytes. Minimum overlap stayed at 0.95036. Worst opaque color error fell from 0.05942 to 0.05796. All six 16-sample lighting errors decreased.

| Lamp check | Previous worst RGB error | Updated | Passing views |
|---|---:|---:|---:|
| Standard screening, 16 samples | 0.09350 | 0.08797 | 2/6 → 2/6 |
| Diagnostic, 256 samples | 0.08044 | 0.07494 | 3/6 → 5/6 |

The same thresholds apply throughout. Each view needs overlap of at least 0.95 and RGB error at most 0.06. The worst lighting view is at yaw 20°, pitch −15° and full brightness. The original rendered against itself with an independent seed scored 0.01868 worst error at 256 samples. The remaining gap exceeds ordinary sampling noise.

The nine-model suite still passes eight of nine. The eight passing modules are byte-identical to the previous adaptive build. For a supplemental check, six of seven other GLBs also produced identical modules, including GlassVaseFlowers and PotOfCoals. The first prototype had worsened the vase's coverage and the coals' color. Restricting the slab estimate to uniform thickness and the glow fit to backlit assemblies removed both regressions. MosquitoInAmber changed slightly and still fails lighting. Worst error went from 0.16174 to 0.16164 and minimum overlap went from 0.95734 to 0.95722. Byte identity alone establishes no new visual passes.

## Studio Play

With `freezeStatic = true`, all nine modules mounted twice and passed the 30 FPS frame budget in Windows Studio 0.751.0.7511598. The worst per-model p95 over 120 frames was 18.05 ms on the Galaxy A06 preset and 18.24 ms on the iPhone 17 Pro preset. These are local Play timings on desktop hardware with device graphics and no memory simulation. They establish neither on-device performance nor lighting accuracy.

## Reproduce

Use the [pinned sources](edge-sources.md) and Blender 4.5.17 with Cycles. Set `BLENDER` to the executable. Use fresh evidence paths. The first command deliberately reports the remaining lighting failure with exit 1. The next two commands use its verified source and module hashes.

```sh
python scripts/edge_suite.py target/release/brc .local/optics --adaptive --require-all
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/lighting_noise.py -- .local/optics khronos-stainedglasslamp .local/optics-noise
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/edge_render.py -- .local/optics .local/optics-below --samples 48 --yaw 142 --pitch -31 --only khronos-stainedglasslamp
```

The illustrations below are 48-sample Cycles renders of the source and reconstructed module. They are separate from the scored views.

| Original | Adaptive BRC |
|---|---|
| ![Original stained glass and metal base](edge/khronos-stainedglasslamp-source.png) | ![Updated glass and simplified base](edge/optics-module.png) |
| ![Original shade viewed from below](edge/optics-below-source.png) | ![Darker interior and angular pendants](edge/optics-below-module.png) |

## Automatic mobile fit

| Source | BRC module in Cycles |
|---|---|
| ![Front of original lamp](edge/khronos-stainedglasslamp-source.png) | ![Mobile fit with glass patterns and relief restored](edge/panels-front.png) |
| ![Original seen from below](edge/optics-below-source.png) | ![Mobile fit showing simplified pendants, supports and bulbs](edge/panels-below.png) |

The adaptive importer filters each matched chart into its own part of the atlas with separate gutters. A repeated engraving on a disconnected component can share one copy of its texture across integer UV translations. Triangles crossing texture periods are ineligible for folding.

When both sides of a backlit panel match, the static single-LOD fit can keep one full-resolution grid and render it double-sided. It combines the two opacity samples as `1 − (1 − α)²` and spends spare triangles on the engraved component. The approximation loses physical thickness and cannot reproduce true refraction. Check the [measured limits](release-readiness.md#mobile-visual-reliability-on-windows) before using it.

[StainedGlassLamp](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/6927e3f720516e33929f0361d564a2c075f4b3d2/Models/StainedGlassLamp) by Eric Chadwick © Wayfair 2021, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Simplified, retextured and rendered for comparison.

## Glossy panels and thick vessel bases

On eligible static adaptive fits, the compiler samples the source normals at seven positions on each reduced triangle. Nearby triangles must face the same way, and authored shading directions must agree within about 12 degrees. The fit keeps seams split and limits changes to the vertex normals. Conflicting equal matches keep the prior sample direction. The compiler checks quantized corrections against every incident face to avoid introducing back-facing normals. It leaves triangle positions and UVs intact. A `glossy_normal_transfer` issue reports the number of adjusted vertices. The spatial search shares a six-million-operation allowance per geometry pass. A part that runs out of work keeps its original reduced normals.

For untextured dark metal under an unresolved clearcoat, the compiler now reserves part of the reflection for the dielectric coating. This reduces the darkening of neutral highlights. Saturated paint keeps the stronger of the existing pigment correction and this adjustment.

On a clear round vessel with a deep solid base, BRC varies reflection and coverage between the opening and the shoulder. Below the cavity, it tilts shading normals away from the opening to approximate the second reflection from the base. On eligible segmented shells it also moves the upper **inner wall** outward by up to 80% of the measured gap, tapering to 40% at the lip. The exterior, triangle count and texture dimensions stay fixed. The `hollow_glass_proxy` warning records `inner_wall_shift: true` when positions changed.

Missing or ambiguous surface hits, broken seams, inverted faces, possible self-intersection and work beyond the two-million-unit allowance all disable the shift. Those checks only cover the vessel itself. Inspect gaps against separate liquid meshes, decorations, stems and the highlights on the foot.

See the [independent lighting measurements](release-readiness.md#mobile-visual-reliability-on-windows) for measured limitations and additional viewing angles.

## Thin fittings and curved glazing

A low triangle count can turn a closed fastener into two opposing copies of the same triangle. On heavily reduced, static, single-level adaptive fits, BRC looks for repeated small fittings with a broad shoulder and a narrow stem on a low-resolution material. It estimates each axis from the welded source vertices and fits a five-point outline. A separate double-sided part holds the outlines. Each samples the center of the largest source triangle on its own fitting so the new faces cannot interpolate across unrelated UV islands.

The `fitting_outlines` decision tells agents to inspect these parts from the side. The proxy loses thickness and surface detail. It must fit within the displaced triangle count and leave enough mesh parts for the original material batches. With an eight-part cap, the lamp retains the old geometry. With a nine-part cap, the additional part restores 142 fittings. The beads themselves still lack physical transmission.

For reduced clear sheets, `glazing_normals` reports a separate correction. BRC averages nearby source face directions, giving larger and closer faces more weight. The seventh nearest face sets the local radius. A weak dominant direction, an incoherent neighborhood or an exhausted work allowance cancels the fit. Narrow rim triangles that would face away from a new normal get independent normals computed from the packed positions. Splitting vertices can increase packet size.

For hollow glass with a deep base, the upper inner wall reflects toward the opening. The compiler reduces the return at the lip where light can escape and adds a small contribution from the opposite wall lower in the bowl. Extending that extra light into the solid base made the underside too bright in a separate oblique view. The extra return now fades before it reaches the base.

These corrections preserve the existing maps and runtime format. Inspect the emitted module under more than one light and against both light and dark backgrounds. The [release measurements](release-readiness.md#mobile-visual-reliability-on-windows) show the remaining color and coverage misses.
