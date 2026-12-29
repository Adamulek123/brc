# Keep hinges, attachment markers and mesh links

Use this option when you need to move parts independently after importing an opaque static model. Prepare one GLB scene with a node at each pivot. For example, put the door leaf and its handle under a hinge node, then put a named empty node at the grip. Link repeated geometry to the same glTF mesh.

```sh
brc optimize doors.glb --target roblox-mobile --format glb --preserve-structure --json
brc verify "PATH" --sha256 "DIGEST" --json
```

Take `PATH` and `DIGEST` from `result.selected.glb` and `result.selected.glb_sha256`. Use the same flags with [explicit fit limits](fit-glb.md). For JSON or MCP, set `"format":"glb","preserve_structure":true` on a single-file optimize or fit request. A plan checks the request and limits. It does not evaluate the hierarchy.

## What survives

- Scene roots, node and mesh names (including duplicates), child order, meshless nodes and local translation, rotation, scale or matrix. A pivot is the node's local origin. Mesh indices determine sharing, so two identically named meshes remain distinct.
- Each mesh retains its primitive boundaries. BRC simplifies each primitive once and keeps its surviving source-local positions and normals. Material baking can replace materials, UVs and textures. This mode uses the standard atlas without adaptive allocation or normal transfer.
- `selected.structure` and `verify` report nodes, unique meshes, mesh instances, stored primitives and stored triangles. The triangle and part caps charge **every placement**. Two nodes using a mesh with two primitives cost four mesh parts. Empty nodes cost no triangles or parts. BRC measures the equivalent packet with expanded geometry, plus the usual decoded texture costs. The hierarchy is GLB metadata. Use `selected.glb_bytes` for actual storage.

The ordinary [flat export](fit-glb.md#export-a-static-glb) can combine compatible draws. A structured fit that exceeds a limit can fail where a flat prop fits. BRC never switches to a flat prop or module to rescue a structured request.

## Input and import checks

Use a single static GLB with all nodes and meshes reachable. The usual opaque, non-emissive GLB requirements apply. The limit is 4,096 nodes, 64 levels, 256 meshes and 256 primitive instances. Each node, mesh or material name can use up to 1,024 UTF-8 bytes. Expanded input may reference up to one million position rows and one million triangles. The file and JSON limits are 256 MiB and 8 MiB respectively.

Avoid rigs, animation, morphs, node extensions, cameras, singular transforms and local shear. Extremely uneven parent scales can make child axes nearly parallel. BRC rejects unstable transforms to protect triangle winding. Supply UVs for varying vertex colors. Geometry that collapses on the packet grid can prevent a fit. Custom extras, constraints, scripts, physics and Blender-specific metadata are outside the contract.

For Blender, export a static GLB first. Preserve parent nodes, empties and linked meshes in that export. Check the exported GLB before fitting. BRC cannot restore pivots that were baked into world coordinates. Direct `.blend` evaluation does not support this mode.

BRC scores the static placement using its quantized preview geometry. It checks the encoded GLB and expanded counts before writing. Verification measures world bounds from transformed vertices. Neither check simulates motion or proves what Studio imports. Check the imported hierarchy, scale, shared geometry and pivot axes. Rotate a hinge, inspect its children and test the opposite leaf. Recreate attachments or joints in Studio as needed. A named empty node is a marker, with no Roblox behavior attached.
