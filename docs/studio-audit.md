# Review asset costs in Studio

Use **BRC Audit** in Edit mode to find a costly area, select the objects behind a finding and preview a local shadow change. For an inventory without installing a plugin, use the [read-only Command Bar version](#run-without-installing-anything-in-the-place). Both work on ordinary Roblox instances without HTTP access, downloads by the tool, uploads or an installed runtime. Keep names, paths and asset IDs private.

## Review a local copy

1. [Install the prebuilt plugin](distribution.md#install-a-prebuilt-plugin) from `plugins/BRCAudit.rbxmx` in either v0.3.0-alpha kit. To rebuild from a checkout, run `rojo build studio/Audit -o BRCAudit.rbxmx` with Rojo 7.6.1.
2. Open a disposable local copy and choose **BRC Audit → Audit**. Enter whole review limits in triangles and MiB of decoded RGBA8 maps. The initial 16,000 triangles and 16 MiB are examples. They do not read or change project limits. Scan **Workspace**, or select up to 1,000 Workspace descendants in Explorer and click **Selection**. An ancestor includes its selected descendants once. Multiple independent roots share a virtual folder called `Selection`, counted in `visited`.
3. Click **All** and choose **Areas**. Each direct Model or Folder with parts shows a breakdown when clicked. The click selects that area. Click **Selection** to recompute budgets and recommendations for it. To compare several areas, select their roots together in Explorer. These are hierarchy boundaries, independent of visibility and physics queries.
4. Click a finding to select its objects and read the suggested check below. Amber highlights individual overages, collidable candidates and duplicate local content. The panel ranks individual overages first, then collision and duplicate reviews, costs and areas, other checks and reuse. **Previous** and **Next** page through ten rows at a time. Groups select up to the first 100 examples. Narrow the scope to inspect the rest.

Keep the scene still while scanning. Closing the panel cancels a scan and clears results. Rescan after edits. The plugin checks for cancellation during traversal and sorting. It limits each scan to 100,000 nodes, about 16 MB of aggregate paths and 20,000 identities of either kind, and probes at most 512 bound editable objects per kind in placement order. Larger scenes need smaller scopes. Individual engine calls and JSON encoding can still pause the editor. Run audits outside profiling windows.

### Read the budgets

- **Cost** sums readable CSG triangles plus bound EditableMesh faces times placements. Each measured EditableImage contributes `width × height × 4` bytes once per scope. The same image can appear in several areas. Never add those area totals together. The separate unknown counts include unmeasured geometry placements or image identities and unresolved slots. The plugin can include groups beyond the raw report's first 100. Ordinary primitives, empty bindings and other unsupported content are outside the totals.
- **OVER** means a known subtotal exceeds your limit. Equality is allowed. A total below the limit with missing costs cannot establish a fit. The panel does not measure rendered triangles, mipmaps, GPU residency, frame time or physics cost.
- **Physics** separates PreciseConvexDecomposition, Default and unknown modes, splitting out collidable parts. Check collision hulls, character movement, touch and raycasts before considering simpler proxies. Audit never changes collision.
- **Reuse** groups repeated mesh and texture bindings across placements. A shared ID may already be beneficial. Different IDs can still reference identical content. The plugin never fetches those assets to compare them.

### Match original sources

With a checkout or executable supporting [project audit](project.md), run the following in the asset project. Use the same input root as your folder build. Save the complete successful JSON reply as UTF-8, for example in PowerShell 7 or a Linux shell.

```sh
brc audit Props --json > project-audit.json
```

Choose **Open project**, pick that file and rescan. Cancel the picker to clear the project. **Sources** joins the exact string attribute `BRCAsset` on a Model or part to the path-derived ID in the local report. [Sync](../studio/Sync/README.md) already assigns this to its hosts. For other placements establish provenance first and assign the ID to the host yourself. The scanner counts each host once and flags invalid or nested bindings within the scan. Selecting only a child omits its host. Names and Roblox asset IDs never substitute for the binding.

The loader accepts up to 4 MiB and 5,000 assets from a successful `brc.project-audit.v1` reply. Source triangles are multiplied by matched placements. Header-based RGBA8 image estimates count once per distinct source content hash. A missing texture cost stays unknown. Shared images across different sources can be counted more than once. Keep these estimates separate from Studio counts. Equal `content_sha256` for different matched IDs confirms duplicate source content in that trusted report, including external images. It does not prove that the placed assets match those bytes or that removing anything is safe. Refresh the report after revisions.

Choose **Raw JSON** for the unchanged `brc.studio-audit.v1` format or **CLI handoff** for `brc.studio-handoff.v1` with one raw report in `reports` and a `placements` array of `{id, path}` rows. Copy all the text in the box. For multiple chunks, use **Next** and concatenate in order without separators. Click **Close** in the page controls to return. Exports above 2 MiB require a smaller scope. Save the complete handoff as `studio.json` in the project and run

```sh
brc audit studio.json --input Props --json
```

For a [grouped project](project.md#audit-and-watch-a-grouped-project), use the same common root and add `--groups` to both Audit commands. For example, use `brc audit inputs --groups --json` for the inventory and `brc audit studio.json --input inputs --groups --json` for the join. Give Watch the **CLI handoff** with `--audit studio.json` to review affected placements.

Inspect unmatched IDs and review the reported costs. A placement path is a snapshot hint. Never use one to apply edits by name.

### Preview optimized replacements on the audited hosts

Use the Audit and Sync plugins **built from this checkout**, Python 3.11+ and a release BRC executable. This opt-in route is for existing [Sync placements](../studio/Sync/README.md#associate-templates-and-placements) in a disposable local copy. It requires trusted opaque static GLBs with embedded images and existing managed `BRCVisual` children. Keep gameplay scripts, connections, tags and collision on the hosts or outside those visuals. Leave unbound objects, arbitrary MeshParts and unknown sources for manual review.

1. Generate and open `project-audit.json` as above. Each placement needs its established `BRCAsset` and a stable, Workspace-unique string attribute `BRCPlacement`, such as `gate-12` (1–64 ASCII letters, digits, underscores or hyphens). The plugins never assign this key. Multiple hosts may share one asset. Review the **Sources** findings, then select just the intended host roots in Explorer.
2. Click **Replacement**. Audit rescans that selection and exports a private `brc.replacement-audit.v1` snapshot with the ordinary CLI handoff, source content digests, outgoing GLB digests, pivots and scales. Join all text chunks as above and save as `snapshot.json`. Keep the scene and source files still.
3. From the asset project, run the following command with the checkout's absolute path and a fresh top-level output name. Set `--brc PATH` if needed. The default is `--target roblox-mobile`. To select an existing project budget use `--profile NAME`. Use the same `--studs-per-meter` as the original delivery (default 1).

```sh
python -B /path/to/checkout/scripts/replacement.py snapshot.json --input Props --out Review
```

The [helper](../scripts/replacement.py) runs the native Audit join, plans and builds one [structured GLB](glb-structure.md) per distinct selected source, verifies both selected and delivered bytes, checks the handoff, runs independent five-view Compare and prepares Sync rows. It preserves project IDs for nested files and aliases. The same profile bounds each fit and the sum across selected source paths, counting aliases separately. A failed sum blocks the batch without redistributing the budget. Grouped projects require the [grouped workflow](project.md#audit-and-watch-a-grouped-project). The handoff and snapshot each have a 2 MiB limit. The prepared index has a 1 MiB limit.

4. On any failure stop and keep diagnostics. Only a successful run produces `Review/replacement.json`. Open **Review/index.html** locally. Check each GLB against its source in all five CPU views and heatmaps, inspect the fit's decisions, limits and warnings, and check each placement's old and new SHA-256. The triangle chart counts every selected placement. A source may differ from the outgoing visual. This chart cannot establish device savings.
5. In the disposable copy, confirm the provenance of each matching **existing** template, including axes, scene pivot, nested pivots and mesh reuse. Stop if missing or uncertain. Never use the importer for this local preview. It may upload assets. Open **replacement.json** in Sync, leave the binding blank, select exactly the audited hosts and choose **Preview selection**. Check the keys, scales, positions and digests. Preview does not modify the scene.
6. Only after approval, **Apply** in the local copy. Sync permits KEEP and REPLACE only. It rejects duplicate keys, partial batches, moved or rebound hosts and unexpected outgoing digests, and checks again for all KEEP before committing the undo recording. A fully updated batch can be previewed again. Check pivot motion, scripts, collision and appearance in context, then use **Undo** and confirm restoration. On rollback error discard the copy. A changed source, budget or placement requires a fresh audit and review.

Keep all JSON files private and trusted. Sync checks the selected instances and metadata. It cannot authenticate matching geometry in Studio, detect every script dependency or see later disk changes.

#### Reproduce the offline example

From the checkout root with Pillow, Rojo 7.6.1 and Lune 0.10.4 on PATH, use a fresh output directory. On Windows append `.exe` to the executable path.

```sh
cargo build --locked --release --bin brc
python -B scripts/test_replacement.py --brc target/release/brc --out runs/replacement
```

The [MIT fixture](../scripts/test_replacement.py) subdivides the [original hinged door](../scripts/lifecycle_door.py) into a 12 × 12 grid per box face. Source SHA-256 is `1919136940a4148917f70266e68ec799d0c0355a8ddf10e3dc6911b05e99bd13`. Open `runs/replacement/Review/index.html` and the linked comparison. One Windows release run measured the following.

| Measure | Source | Optimized |
|---|---:|---:|
| Triangles per door | 8,640 | 600 |
| Triangles across six doors | 51,840 | 3,600 |
| Scene nodes / unique meshes / mesh instances per GLB | 8 / 3 / 5 | 8 / 3 / 5 |
| GLB bytes | 106,872 | 17,188 |

The fit consumed 5 of 24 mesh parts, 262,156 of 1,310,720 decoded map bytes and 376,419 of 3,200,000 equivalent packet bytes. All five independent opaque CPU views matched exactly. The decoder checks local transforms and mesh links against the source. Lune uses derived bounding boxes, simulated transforms and simulated history. It checks six replacements, repeated KEEP, an untouched control, gameplay logic, stale selections and rollback. This does not test Studio rendering, native history, import fidelity or device behavior.

### Preview a shadow change

Filter to **Shadows** and click a batch. **Preview shadows** lists up to 20 selected Parts or MeshParts and the proposed `CastShadow` change from true to false. Check all targets in Explorer. Only anchored, unlocked, visible-by-transparency shadow casters with collision, touch and queries disabled are candidates. A linked package blocks preview. Scripts may still depend on shadows. Check the effect in a local copy before saving.

**Apply** rechecks the preview, selection, ancestry and properties and records one Studio Undo operation. It changes only `CastShadow`. A stale target or unavailable recording blocks the batch. On failure the plugin attempts cancellation and restores outstanding writes. If rollback fails, discard the local copy. After success compare lighting and profile the same camera route, then use **Undo** to restore the batch. Rescan after Apply or Undo. No saving or publishing is automatic.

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
3. In a disposable local copy, change only the suspected factor for that group. For example, test opaque surfaces at fixed geometry, or simpler collision with visuals unchanged. The Command Bar inventory makes no edits. Repeat the same captures and restore the baseline for another run.
4. Save both sets of traces, the changed paths and comparable frame times in milliseconds, including slow frames. Check whether the relevant task time changes consistently beyond run-to-run variation and returns on restoration. Verify appearance, contacts, touch and raycast behavior. If evidence disagrees, leave the cause unresolved. Report Studio, emulator and physical client results separately.

## Offline checks in a source checkout

With Lune on PATH, run `lune run tests/test_studio_audit.luau` to print fixture reports. With Python 3.11+ and `jsonschema` 4.x, `python tests/check_studio_audit.py` runs the fixtures and validates both accepted and rejected examples. These tests use synthetic instances and service responses. They provide no live Studio or device measurements.

From the checkout root with Lune 0.10.4 and Rojo 7.6.1, create a fresh `runs/audit-assistant` directory and run

```sh
rojo build studio/Audit -o runs/audit-assistant/BRCAudit.rbxmx
rojo build studio/Audit/tests/acceptance.project.json -o runs/audit-assistant/Benchmark.rbxlx
lune run studio/Audit/tests/core.luau
lune run studio/Audit/tests/sorting.luau runs/audit-assistant/BRCAudit.rbxmx
lune run studio/Audit/tests/plugin.luau runs/audit-assistant/BRCAudit.rbxmx runs/audit-assistant/Benchmark.rbxlx
```

The plugin test checks the packaged entry point, controls, selection, invalidation and fixture with simulated services. To test the CLI round trip, pass a real `project-audit.json` and a fresh output filename as the two arguments to `core.luau`. Use the resulting four synthetic placements with the same `--input` root.

Only the designated [Studio operator](studio-owner.md) runs the Edit fixture. Register the fresh local `Benchmark.rbxlx` by hash with the session harness. Leave the selection empty. No installation, importer, playtest, save or history reset. Run `return require(game.ReplicatedStorage.AuditTest)()` once to schedule the check. Wait and repeat the command to retrieve JSON. Keep the output. Require `ok`, `staleRejected`, `undo`, `redo` and `restored` all true. A scheduling acknowledgement or `running` is incomplete. Stop only that RunId in cleanup. Use a fresh copy for retries. Toolbar layout, actual file picking, clipboard transfer and rendering need separate manual evidence.
