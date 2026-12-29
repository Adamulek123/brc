# Build one mobile scene from static props

Use `pack` when an agent needs several trusted, static GLBs to share a single scene budget. Use `fit` for one model and `optimize` for a named project policy. For rigs, cloth, animated lights or authored Blender transforms, see [scene generation](generation.md). Pack uses the mobile fit's normalized coordinates for each prop. Check scale and pivots before arranging a production scene.

## Preview a revision

Keep the original spec and build the revision with `brc pack new.json --against old.json --json`.
Inspect `result.diff` in the reply and verify the selected module. For a read-only preview,
add `--plan` and read `result.plan.diff`, or call MCP `brc_pack_diff` with
`{"input":"new.json","against":"old.json"}` for the diff without a build.
A changed pack name appears in `diff.name.before` and `diff.name.after`.
A null name means the spec left it to the compiler. An unchanged name has no diff entry.
When allocation weights change, `diff.weights` lists each affected input with its
`before` and `after` weights. Repeated paths use the highest weight across their groups.
A null weight means the input was added or removed.
The MCP comparison also returns the candidate name, limits, collision setting, LOD distance
and visual policy, even when unchanged. The earlier specification is optional. Groups and instances are one-based in the diff,
compared in order. Each resolved placement uses studs and yaw in degrees.
An insertion can shift all following instances. Check the collision part lower bound
before fitting. Measured builds include remaining caps after the last assembled attempt.
Negative values are overages. A plan never approves a build.

## Agent workflow

1. Save a spec like this as `forest.json`. Paths resolve from the working directory. To use these exact inputs, run `python scripts/mobile_assets.py --fetch` in the checkout.
2. Run `brc pack forest.json --json` with `"plan": true` to check input paths, placements, weights, limits and name syntax. A plan neither checks nor reserves the run directory. Choose an unused name before building.
3. Remove `plan` and repeat the command. Read `result.selected.module`, `result.selected.actual` and both verdicts. For the example, verify the module with `brc verify runs/forest/Scene.rbxmx --json`.
4. A measured failure exits 1 with diagnostics and no selected module. Check `attempts[].violations` and each failed asset's candidates. Reduce placements, split into independently mounted cells, or explicitly adjust priorities and limits. Use a fresh name on retries. Invalid input or an execution error exits 2 and can leave partial evidence.

```json
{
  "name": "forest",
  "plan": true,
  "assets": [
    {"input": ".local/mobile/assets/mini-forest/tree.glb", "placements": [[-3,0,0],[3,0,0,60]]},
    {"input": ".local/mobile/assets/mini-forest/rocks-high.glb"},
    {"input": ".local/mobile/assets/mini-forest/tent.glb", "placements": [[0,0,-4]]}
  ],
  "triangles": 12000,
  "parts": 64,
  "texture_bytes": 3000000,
  "packet_bytes": 8000000,
  "lod_distance": 30,
  "collision_boxes": true
}
```

The example budgets are caller choices. They give no guarantee of device allocation or frame rate.

- Send `"op": "pack"` with these same fields over the JSON worker or `brc --json -`. For MCP, call `brc_pack` with the fields above and workspace-relative inputs. CLI specs can be up to 64 KiB.
- Supply 1–64 groups and up to 1,024 placements in total. Each placement is `[x,y,z]` in studs with an optional fourth number for yaw in degrees around Y. Each number has magnitude at most 1,000,000. Omitted placements give one copy at the origin.
- Looking down from +Y, positive yaw turns counterclockwise. For a revision, apply the signed change to the original yaw and compare the decoded placements before and after the edit.
- Set `weight` from 1 to 100 per group, default 1. Identical input paths across groups use the highest requested weight and one fit per pass. Keep inputs and external images fixed throughout the request. Distinct filenames resolve dependencies independently.
- `brief: true` trims successful responses. Keep the full manifest under `result.evidence`. Fits can also leave per-candidate manifests and first-lit control PNGs in sibling run directories. The scene receives one XML module.

## How to read the budget

All four limits are inclusive, nonnegative integers. The compiler tries a mobile fit of up to 6,000 triangles and a 256² atlas per distinct path. It packs exact matching maps and meshes once, even across different assets. If an aggregate limit fails, it makes one more pass. Priority weights divide the contested resources and small props return unused shares. The solver counts copies for visible costs and counts each source once for resident allowances. It remeasures the assembled pack before publication. This bounded search can reject a scene even if another allocation would fit.

| Limit in `selected.actual` | Cost charged |
| --- | --- |
| `triangles` | Near geometry across every placement. Each optional far mesh has fewer triangles. |
| `parts` | Visible MeshParts across placements plus one proxy per copy when `collision_boxes` is enabled. |
| `texture_bytes` | Unique decoded RGBA map payloads including four bytes per distinct 1×1 map. |
| `packet_bytes` | Exact JSON bytes including Base64, transforms and far indices. The 120 MiB transport cap leaves space for XML and player code. |

`selected.statistics` includes the triangle counts by detail level, visible mesh counts excluding proxies, unique images and resident mesh templates. `unshared_texture_rgba_bytes` charges all maps separately for **every placement**. Roblox also allocates native geometry, containers, surface appearances and editable objects. Neither packet length nor the RGBA payload is a measurement of client RAM.

`resource_passed` reports budget acceptance. `gate_passed` covers the individual near fits against the compiler's high-detail first-lit CPU controls (IoU ≥ 0.95 and color error ≤ 0.06). Scene composition, far geometry, independent Blender fidelity and Studio lighting need separate checks. An unmeasured verdict is null. Explicit `budget_only: true` skips the visual gate. A passing build exits 0. Require both verdicts to be true for a scored delivery.

## Mount from a LocalScript

Insert the generated `Scene.rbxmx` under ReplicatedStorage. The module stays inert until mounted. By default each mount creates its own editable images, surface appearances and templates for the unique near and available far geometry. Rendered copies share those resources within that handle.

Both near and far copies carry [uniform fractional opacity](scenes.md#uniform-transparency) on the visible MeshPart. Preserve its initial `Transparency` if you fade a placement.

```luau
local create = require(game.ReplicatedStorage.CompiledScene)
local scene = create("new", {parent = workspace, pivot = CFrame.identity})
print(scene("stats").placements, scene("model").Name)
-- When unloading this cell
scene("clear")
```

For overlapping copies of the same module, pass `shareStatic = true` on each mount to reuse those resources while the packet bytes match. Treat the underlying meshes and images as read-only. Models, visible parts, pivots, proxies and LOD state remain independent. Stats count the resources used by each handle, including shared ones. Sharing retains the packet bytes for comparison until the last participating handle clears. A later mount builds fresh resources.

With a positive `lod_distance` (up to 1,000,000 studs), eligible parts switch at that distance and return to near detail at 90% of it. Parts without a conservative reduction stay at near detail. The initial camera determines detail at mount, then the auto controller checks at about 5 Hz. For manual control pass `autoLOD = false` and call `scene("update", cameraPosition)`. It returns the number of distant parts. A switch replaces the visible MeshPart. Keep gameplay references on stable instances.

Optional boxes are transparent, anchored local proxies using quantized asset bounds with a minimum thickness of 0.05 studs. Use server-owned collisions for authoritative gameplay. Call `clear` when unloading. Cleanup disconnects the controller and releases the handle's resources. A second clear is harmless. The model's Destroying event also triggers cleanup.

## Reproduce the checks

```sh
python -B scripts/test_pack.py target/release/brc
python scripts/mobile_assets.py --fetch
python -B scripts/test_pack_mobile.py target/release/brc
```

Append `.exe` on Windows. The synthetic checks include exact limits and one-unit misses, changing external maps, weighted reallocation, repeated placement, malformed references, XML verification and recovery.

Six independent packs cover all [200 pinned Kenney GLBs](mobile-sources.md) at three placements each. Each pack gets 150,000 triangles, 512 mesh parts, 4 MiB of decoded texture data and a 16 MiB packet. All six passed the budget, per-source visual and verification checks. Across the six modules the [measured totals](measurements/pack-windows.json) were 312,648 near triangles, 266,889 far triangles, 909 mesh parts and 13,415,218 packet bytes.

The selected source maps totaled 55,052,608 RGBA bytes counting each input **once**, before deduplication. The packed maps totaled 3,932,232 bytes, a **14.0× reduction**. Kenney assets reuse palettes extensively. Savings on unique materials can be much smaller.

### Studio Play smoke

From a Windows checkout with the verified assets, choose a fresh run and use the [managed Studio slot](studio.md).

```powershell
python -B scripts/pack_probe.py target/release/brc.exe forestplay
./scripts/client-session.ps1 Start -Run forestplay
```

Use the exact `ClientProbe-<RunId>.rbxlx` returned by Start. In its disposable Play client run this check. Always stop Play and run `./scripts/client-session.ps1 Stop -RunId <RunId>` with your own returned ID, including on failure.

```luau
local create = require(game.ReplicatedStorage.PackSmoke)
local far = Vector3.new(0,0,500)
local p = create("new", {autoLOD = false})
local s = p("stats")
assert(#p("model"):GetChildren() == 9)
assert(s.placements == 4 and s.meshParts == 5 and s.proxies == 4)
assert(s.editableMeshes == 6 and s.editableImages == 4)
assert(p("update", far) == 3 and p("update", Vector3.zero) == 0)
p("clear")
p("clear")

local q = create("new")
local cam = workspace.CurrentCamera
local kind, pose = cam.CameraType, cam.CFrame
cam.CameraType = Enum.CameraType.Scriptable
cam.CFrame = CFrame.new(far)
task.wait(0.55)
local distant = q("stats").farParts
cam.CFrame = CFrame.identity
task.wait(0.55)
local close = q("stats").farParts
cam.CFrame, cam.CameraType = pose, kind
q("clear")
assert(distant == 3 and close == 0)
```

The forest fixture passed manual and camera-driven switching in Studio Play, with four placements, five visible meshes, four proxies, six editable meshes and four editable images. Double clear passed. This was a small local client probe. The six full packs were checked offline.

An extra lifecycle check for external deletion is available independently.

```luau
local make = require(game.ReplicatedStorage.PackSmoke)
local handle = make("new")
handle("model"):Destroy()
task.wait()
assert(not pcall(handle, "stats"))
handle("clear")
```
