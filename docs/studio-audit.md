# Find shared assets in Studio

Use this read-only inventory to choose one group of placements to investigate. It works on ordinary Roblox instances. It needs no BRC export, plugin, HTTP access or upload. Run it outside your profiling window because traversal, sorting and JSON encoding also take time.

## Run without installing anything in the place

1. Open a trusted local place. Open Output and the multiline [Command Bar](https://create.roblox.com/docs/studio/overview). If needed, enable Multi-line Command Bar under Studio's beta features.
2. Paste the complete [Audit.luau](../studio/Audit/Audit.luau) into the bar. Replace just the last line, `return Audit`, with the following call and click **Run**.

```lua
print(Audit.json(game, workspace, 5, false))
```

3. Copy the JSON message from Output. Remove any log prefix before parsing. Check the [v1 schema](../studio/Audit/report.schema.json). Treat names, paths and asset IDs as private project data.

For a smaller scan, use a specific model as the second argument, for example `assert(workspace:FindFirstChild("Market"))`. The root itself is included. Only instances present in that session are visible. A streaming client may have only part of the place. The third argument limits **returned groups per kind** to 1–100, default 5. All descendants still count. Narrow the root if Output truncates a line or the scene is large. Never parse a partial report.

To reuse the audit, click **Save** in the Command Bar and reopen the command from the **Saved** tab. For a local tooling project you can also install the unmodified file as a ModuleScript named `Audit` in that project's tools folder. Require the module from your own code and call `Audit.report(game, root, limit, sampleViewport)` for a Luau table or `Audit.json` with the same arguments for one JSON string. No script needs to run in the shipped experience.

## Interpret the report

- `mesh` and `texture` each count unique numeric asset `ids` and already-bound `objects` separately. IDs are decimal strings, including very large IDs. An `object:1` label is local to that kind and scan. Never match it across runs.
- `references` counts resolved property slots. `placements` counts distinct (asset, owner) pairs. The owner is the part itself, the immediate parent part for attachments such as a decal, or otherwise the referencing instance. Three maps using the same ID on two parts can yield six references and two placements. Distinct assets on one part each count once.
- `repeated` counts groups with multiple placements. `groups` are ordered by placements, then references, then ID. `omitted` counts groups outside the limit. Reuse can be beneficial. These counts do not measure instancing, visible geometry, memory or FPS.
- Each group shows up to two owner examples with the referencing path and `#property`. Paths start at the scan root. `Seat[2]` is the second same-name sibling in child enumeration order. Reserved characters `% / [ ] #` and control bytes are percent-escaped. Recheck paths after edits. They are hints for Explorer, never executable code.
- The scan covers MeshPart, FileMesh including file-mode SpecialMesh, SurfaceAppearance and Decal/Texture maps, and ParticleEmitter, Beam and Trail texture slots. It checks authored bindings even if hidden, overridden or disabled. It skips empty slots. `unresolved` includes unreadable slots and unrecognized URIs, including built-in paths and versioned URLs. It recognizes decimal, `rbxassetid://` and common Roblox asset URLs with a single ID. It never downloads content, follows links or infers equivalence between different IDs. UI images, clothing, terrain materials and indirect MaterialVariant bindings are outside scope.

### Read the evidence separately

| Field | What you can conclude |
| --- | --- |
| `review.preciseCollision` and `defaultCollision` | These TriangleMeshParts use PreciseConvexDecomposition or Default. Both are [worth checking for physics memory](https://create.roblox.com/docs/performance-optimization/improve). `collidableCandidates` counts those with CanCollide enabled. Per-mesh `collisionCandidates` appears when positive. `unknownCollision` includes unreadable or unclassified modes. No contact rate or memory usage was measured. |
| `review.partialTransparency` and `alphaMode` | Parts and decals with authored transparency strictly between 0 and 1, plus a separate count of SurfaceAppearance transparency modes. `fullyTransparent` counts parts and decals at 1. Pixel alpha, local overrides, overlap and overdraw are unmeasured. |
| `operations` | Sum of readable PartOperation.TriangleCount values over placements, with the largest known example. Compare `measured` with `placements` before using `knownTriangles`. A zero sum with zero measured provides no geometry evidence. |
| `groups[].faces` or `width` and `height` | Face count for an accessible bound EditableMesh or pixel dimensions of an EditableImage. Missing fields mean unknown. Ordinary IDs have no inferred triangle or texture byte cost. |
| `viewport` | By default `skipped`. Pass `true` last in a Studio client test to request [Scene Analysis](https://create.roblox.com/docs/performance-optimization/scene-analysis) triangle and draw-call counters by render pass. This may yield. `measured` describes the **entire main viewport**, even for a subtree scan. It confirms the service returned counters. Check that the viewport is rendering and the counters respond to a scene change before trusting them. `unavailable` means the call failed or the response was unusable. Never allocate pass totals to individual assets. |

## Verify one cause

1. Record the client or server, device, graphics settings, viewport, camera route, streaming state and workload. Use the same warm-up each time. Capture several baseline [MicroProfiler](https://create.roblox.com/docs/performance-optimization/microprofiler) traces with the audit idle. Check slow frames against typical frames. Identify the long render, physics or script work on the timeline.
2. Match the hypothesis to the evidence. For expensive transparent rendering, use the sample paths to locate overlapping surfaces and compare the Transparent pass. For physics work, inspect collidable candidates, contact activity and PhysicsParts memory. A script spike needs script evidence.
3. In a disposable local copy, change only the suspected factor for that group. For example, test opaque surfaces at fixed geometry, or simpler collision with visuals unchanged. The audit makes no edits. Repeat the same captures and restore the baseline for another run.
4. Save both sets of traces, the changed paths and comparable frame times in milliseconds, including slow frames. Check whether the relevant task time changes consistently beyond run-to-run variation and returns on restoration. Verify appearance, contacts, touch and raycast behavior. If evidence disagrees, leave the cause unresolved. Report Studio, emulator and physical client results separately.

## Offline checks in a source checkout

With Lune on PATH, run `lune run tests/test_studio_audit.luau` to print fixture reports. With Python 3.11+ and `jsonschema` 4.x, `python tests/check_studio_audit.py` runs the fixtures and validates both accepted and rejected examples. These tests use synthetic instances and service responses. They provide no live Studio or device measurements.
