# Independent checks for dense static meshes

Use the original, trusted, self-contained GLB even when the compiler went through a saved Blender file. Compare each selected module before removing temporary output. Group the policies for each source together. This keeps at most one source's five reference masks available for the next job.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/production_views.py -- jobs.json scores.json
```

Use a new destination. The input is a nonempty array of [mobile silhouette jobs](mobile-views.md), each with `id`, absolute `source` and absolute `module`. Supply `source_sha256` from the asset pin and `module_sha256` from the checked module. An optional `packet_sha256` checks the decoded packet against a separate expectation. The standalone script accepts the original three-field jobs for local controls. Unprovided digests identify the bytes observed and cannot establish their provenance.

Each valid output row repeats the ID and reports all three hashes, `source_triangles`, `module_triangles`, `directions`, `ious` and `passed`. The source count includes each visible mesh instance. A hash mismatch, malformed packet or failed import gives an `error` and no scores. Inspect every result even after exit zero. The checker verifies the module's embedded packet digest independently of the optional external hash.

## Scope

The check uses Blender 4.5's glTF importer, its own world-space geometry and the [mobile suite's projections and rasterizer](mobile-views.md#what-is-measured). A mesh stays indexed until a block of at most 32,768 triangles enters the five-view rasterizer. Combining block masks by union preserves two-sided opaque coverage. Source bounds include only points referenced by triangles. Each 512 × 512 view must independently reach 0.95 intersection over union. The module uses its original placement and scale. The source alone determines any edge-on replacement view.

All geometry counts as opaque, including glass, foliage cutouts and surfaces with translucent textures. This measures geometric coverage. It cannot verify materials, internal details, color, animation or actual device behavior. A visible change smaller than a pixel may escape detection. Asset imports and independent checks run outside compiler timings.

## Regression controls

On Blender 4.5.17 the WaterBottle module with 3,000 triangles matched the [five previous scores](mobile-views.md#local-control) exactly. Removing part of the bottle reduced the lowest IoU to 0.70008. Substituting the Lantern source produced 0.26902. A corrupted packet and individually substituted source, module and packet hashes yielded errors.

For a separate memory stress test, duplicate the WaterBottle mesh node in a scratch GLB so 225 nodes reference the same mesh at the same transform. Include all 225 node indices in the default scene. The importer counted 1,014,750 source triangles and all five scores exactly equaled the single-instance result. This checks block boundaries and overlap. The duplicate instances are excluded from the production asset count.
