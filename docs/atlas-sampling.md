# Tiled textures in Blender exports

The Blender bridge can evaluate repeated and transformed file textures directly
while building the PBR atlas. The compiler reports `sampled_uv_texture` for each
material using this path. An individual material can also report `cycles_bake`
when a different channel needs Blender's shader evaluator.

The bridge recovers source UVs from each material's normalization bounds, then
applies a Point Mapping node's scale, rotation about Z and translation. The
optimized path accepts unmodified mesh users with matching UVs, flat repeating
byte images up to 4096 pixels per side, Channel Packed alpha and sRGB or
Non-Color data. Unsupported transforms, projections, image types and UV
dependencies on this path fall back to Cycles. Combined lighting still uses
Cycles.

Closest filtering preserves hard texel boundaries. Linear filtering wraps
neighbors at seams and converts RGB to scene-linear values before interpolation.
Where a target texel spans more than two source texels along a mapped axis,
the bridge averages four bilinear samples before applying alpha cutoffs. This
reduces aliasing on repeating textiles. It can still miss subpixel details and
does not reproduce Cycles' per-face bake coverage or margin dilation. Each
profile samples the original image independently, with up to 8 MiB of
request-local storage for smaller tiles. The working set also includes Blender's
image and a float RGBA readback.

Transmission, coat, sheen and emission remain approximations in the exported
maps. Check `material_audit` and `approximate_lobe` diagnostics before treating
a visual pass as sufficient. A silhouette check alone cannot certify these
effects.

## Verification

Run from the repository root with Blender 4.5 on the path.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/test_uv_atlas.py
```

With the production Khronos inputs downloaded, add `-- --production`. This
packs and reopens CarConcept, StainedGlassLamp, SheenCloth, GlassBrokenWindow
and GlassVaseFlowers. It compares grouped and standalone 64-pixel atlas bytes
and verifies that optical warnings survive. The synthetic checks use an
independent scalar sampler, including mirrored coordinates, rotation, wrapping,
minification and alpha cutoffs. Use the full saved-project benchmark separately
for geometry, resource limits and view scores.
