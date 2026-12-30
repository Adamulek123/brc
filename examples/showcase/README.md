# Beacon Reach

Swap the red lighthouse between its full triangle count and a mobile build, then apply a new paint scheme. The same client runs a live pinned pennant, a moving contact sphere and a flock with Blender shape-key animation. Everything comes from [the generator](author.py) and [the local client](Showcase.client.luau). The original designs and generated geometry are redistributable under the [project MIT license](../../LICENSE). No external assets are needed.

## Build locally

Use this source checkout, Python 3.11+, a [release build of BRC](../../CONTRIBUTING.md#local-checks) and Blender 4.5 on PATH or in `BLENDER`. Run from the checkout root. On Windows append `.exe` to the BRC path if needed. You can also pass `--blender PATH`.

```sh
python -B examples/showcase/build.py runs/beacon --brc target/release/brc
python -B examples/showcase/test.py runs/beacon
```

Choose a **new output directory** on every run. The build launches background Blender with factory settings and automatic script execution disabled. It leaves local files only. On any failure keep the JSON and matching logs, inspect the first failed operation and stop. A successful build writes `result.json` last and prints it on stdout.

- Open the HTML file given by `scenes.Mobile.report` relative to the output directory. Compare lit and base-color views. Inspect `original/review/1.png` through `5.png` at native size, then the same strips under `update/review`. Each strip shows source, decoded module and fourfold RGB difference. Look closely at porthole rims, the railing and the rock outline.
- Inspect the cloth rest pose in `runs/Signal/model/1.png` and wing samples in `runs/Flock/model/1.png` through `17.png` inside the output directory. The 24 FPS Blender clip spans two seconds, sampled every third frame. Wingbeats interpolate between poses. The live wind response runs separately in BRC's [cloth solver](../../docs/runtime.md#interactive-cloth).
- For a **Blender still**, run the optional command below with the same Blender installation. It reconstructs the verified mobile tower and pier at rest over a separate water backdrop using the gallery lights. `Postcard.png` excludes the flock, live effects, interface and Studio lighting.

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python examples/showcase/postcard.py -- runs/beacon
```

## Give an agent a real update

> From this checkout run the Beacon Reach build into a fresh directory with `--paint indigo`. Keep both snapshots. Compare the dense and mobile costs, check the handoffs and five views, and identify the changed asset. Show me the local place path, SHA-256, review images and warnings. Leave Studio closed.

The default revision is lagoon blue. Both snapshots keep the same project policy and relative name `Beacon.glb`, so the stable handoff ID survives the color change. To replay the compiler steps manually after the build, put the same `brc` on PATH. Start in the generated `original` folder. Use new delivery names as below so the packaged build stays intact.

```sh
brc optimize Beacon.glb --target roblox-mobile --format module --multi-angle --plan --json
brc optimize Beacon.glb --target roblox-mobile --format module --multi-angle --out Pass1 --json
brc handoff Pass1/handoff.json --json
cd ../update
brc optimize Beacon.glb --target roblox-mobile --format module --multi-angle --out Pass2 --json
brc handoff Pass2/handoff.json --against ../original/Pass1/handoff.json --json
```

Check every exit and each fit's `gate_passed`, `selected.actual`, `selected.issues` and `selected.decisions`. Expect one changed ID with verdict `ok`. Run `brc verify PATH --sha256 HASH --json` in each project using its `delivery.items` entry. The builder also runs [independent Blender comparisons](../../docs/verify-asset.md) on both mobile deliveries. The manual replay creates evidence only. Rebuild the fixture with your chosen paint for a new place. The client switches between already verified local builds. It never writes to a running game.

A Blender 4.5.17 run on the original red GLB (`47c6a95246a6838a78b41304902534ff49b401875b24ae4a4285ae435f8617ee`) gave these costs. Use the actual per-run hashes and measurements in `result.json`. Saved Blender files can vary between runs.

| Tower and island | Triangles / cap | Mesh parts / cap | RGBA bytes / cap | Packet bytes / cap |
| --- | ---: | ---: | ---: | ---: |
| Dense, compiled at source count | 13,298 / 16,000 | 1 / 24 | 16,396 / 16,396 | 749,413 / 6,400,000 |
| Mobile | 5,922 / 6,000 | 1 / 24 | 16,396 / 16,396 | 392,502 / 3,200,000 |

The builder tightens the generated hero and standard texture budgets because these materials use solid swatches. The tower uses a 64×64 color atlas and three constant maps. The pier uses a 32×32 atlas, and the gulls use constant maps. Together the three mounted modules used 20,520 decoded map bytes. Swaps clear the old tower and wait two render steps before allocating its replacement.

The client uses [`freezeStatic`](../../docs/runtime.md#reducing-editable-memory) on Signal. Its four rigid pier pieces release their editable meshes after conversion. The cloth stays writable. Three independent wing keys animate one flock mesh. This leaves two editable meshes before the tower loads, down from eight. The tower keeps an editable mesh so the audit can inspect it. Frozen content can appear as unresolved bindings.

The two motion modules each have separate limits of 1,200 triangles, eight parts, 4,108 decoded map bytes and 200,000 packet bytes. They get structural, timing and content checks only. The tower budgets exclude those effects and the client's scenery. Decoded map and packet bytes do not measure graphics memory.

## Capture a 54-second walkthrough

Only the designated, authorized [Studio operator](../../docs/studio-owner.md) should open `BeaconReach.rbxlx` as an unpublished local place. Verify its SHA-256 against `result.json`. Skip the 3D Importer entirely. Press **F5** and use a landscape viewport, preferably 1920 × 1080. The Play client checks Studio, client context and a zero place ID. The place needs access to editable meshes and images. Leave permissions alone. Studio itself may use the network.

Before recording, check the cold Dense load and run three cycles of **2 → 3 → 1**. Confirm the tower appears each time and wait for `Beacon Reach mounted` with the matching build name and costs in Output before the next switch. Keep Output and a viewport frame on any load error. Stop and investigate before recording.

| Time | Picture and action |
| --- | --- |
| 0–7 s | Wide view, **1 Dense**. Show the frame counter, gulls and tower triangle count. |
| 7–14 s | **A Audit**. Hold on the largest readable mesh and check the full scan in Output. |
| 14–23 s | Cut to the agent running the mobile optimization and the local HTML comparison. Use actual command output. Label any time cut. |
| 23–31 s | **2 Mobile**, then **A** to scan the newly mounted tower. Compare the tower counts at the same camera. Close with **A**. |
| 31–43 s | **C Camera**, **P Press** with Wind lit. Show displacement and increasing contacts. Press **P** again to release. **W** changes the wind. |
| 43–54 s | Cut to the changed handoff ID and verdict. **C** returns wide. **3 Revised** changes the roof and stripes while the pier stays in place. |

The buttons also work by click. FPS and mean frame time come from client render intervals over roughly half a second. Avoid using the audit or mounting windows to infer speedups. The [audit](../../docs/studio-audit.md) scans only the mounted model on demand. Missing face counts remain unknown. Repeated maps can reflect intentional sharing. The contact counter accumulates solver corrections. Preserve the raw takes and Output separately, record the viewport and hardware, then stop Play and close without saving or publishing.

The December 30, 2026 Windows Studio Play check at `58e3382` completed 13 tower mounts at 794 × 461. Audit reported 93 parts and four unresolved mesh bindings, with the largest readable mesh changing from 13,298 to 5,922 faces. Use the wide camera to inspect the lantern. At this viewport the counter panel partly covers it in the flag close-up. This was a functional test on desktop. Check allocation and performance separately on each target device.

## Offline client check

With Lune 0.10.4 available, run `lune run examples/showcase/test.luau runs/beacon/BeaconReach.rbxlx` from the checkout root. This deserializes the place, compiles its scripts and exercises the controls and an intentional allocation failure with stand-in services. It steps the BRC solver on the packed flag vertices and checks contact and pin drift. Only an actual Studio capture can establish rendering, allocation success or client performance.
