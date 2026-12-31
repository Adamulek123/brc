# BRC Sync for Studio

Refresh repeated static props in a **local place copy** using existing Studio Models and a verified BRC delivery. Preview the selected placements, apply one batch and use Studio Undo to revert it.

**Use only templates already in the place.** Studio's [3D Importer](https://create.roblox.com/docs/studio/importer) may upload underlying meshes or textures even with **Upload to Roblox** unchecked. If a template is missing, stop. Sync has no asset importer, upload or publishing operation. It reads a local JSON file and clones existing Models. No server, HTTP permission, credentials or runtime script is required. Studio itself may access the network. Avoid shared sessions for private previews.

## Install locally

With Studio closed, [install the prebuilt plugin](../../docs/distribution.md#install-a-prebuilt-plugin) from `plugins/BRCSync.rbxmx` in either v0.3.0-alpha kit. From a checkout, you can also run `rojo build studio/Sync -o BRCSync.rbxmx` at the repository root. Use **BRC Sync → Sync** in Edit mode. Removing the plugin leaves existing visuals in the place.

## Prepare a local index

In the asset project, put trusted static GLBs in `Props`. Keep your project limits. Use fresh output names and run one command at a time. Stop on any nonzero exit. Require `result.status` of `ready` from the folder build and review its advisories before continuing.

Use the native command when `brc --capabilities --json` lists `result.project.local_cli.sync`. This workflow needs neither Python nor Rojo.

```sh
brc optimize Props --format auto --out Import1 --json
brc handoff Import1/handoff.json --json
brc sync Import1/handoff.json --out Review1 --json
```

Keep the same working directory throughout. Use project-relative paths and a new output directory outside `runs` and `.git`. Add `--plan` to the Sync command to check without writing. Take `Review1/sync.json` to the Studio machine. Each row after the `brc-sync-1` header starts with the asset ID and the template digest.

### Older kits

For kits without `brc sync`, including v0.2.2-alpha, use Python 3.11+ and the native executable from the same kit.

In PowerShell, set `$kit` to the absolute folder containing `brc.exe` and `studio`.

```powershell
& "$kit/brc.exe" optimize Props --format auto --out Import1 --json
& "$kit/brc.exe" handoff Import1/handoff.json --json
python -B "$kit/studio/Sync/prepare.py" Import1/handoff.json Review1 --brc "$kit/brc.exe"
```

On Linux, set `kit` to the absolute folder containing `brc` and `studio`.

```sh
"$kit/brc" optimize Props --format auto --out Import1 --json
"$kit/brc" handoff Import1/handoff.json --json
python3 -B "$kit/studio/Sync/prepare.py" Import1/handoff.json Review1 --brc "$kit/brc"
```

Keep the same working directory throughout. Use `handoff.json` even with compact replies. The helper requires at least one GLB and a verifier that returns GLB-space bounds. Take the resulting `sync.json` to the Studio machine.

The helper checks the exact ID-to-`{path, sha256}` map, rejects duplicate keys, checks GLB hashes and calls BRC for mesh counts and bounds. It writes only **Review1/sync.json** in a new directory. Paths in the handoff must be project-relative files beside the manifest. Each ID comes from the source path. Keep the same input root across builds. Multiple IDs can reference one GLB. Module rows are reported and skipped. No module is loaded or executed.

### Template units

For both commands, one GLB meter corresponds to one stud by default. If the existing templates use another known conversion, set `--studs-per-meter FACTOR` consistently across revisions. Check the original units before choosing a factor. Never tune it to bypass a rejection.

## Associate templates and placements

1. In **ServerStorage**, create a single Folder named `BRCSyncTemplates`. Use a clean copy of each already present, trusted Model that corresponds to a verified GLB. Name it exactly `BRC_` followed by the full lowercase SHA-256 from the index. Include one Model per unique GLB and nothing else. Preparation verifies disk bytes. You must establish which existing Model came from those bytes. Never rename an old mesh to claim a new revision.
2. Templates must have native Model scale 1, the GLB scene origin as pivot, matching axes, no PrimaryPart and the verified number of MeshParts. Only Models, Folders, MeshParts and SurfaceAppearances under MeshParts are supported. Keep the template tree archivable, free of tags, attributes, joints and executable content. Sync compares each end of the pivot-relative part bounds within 1% of the axis span or 0.02 studs, whichever is larger. Rotated or padded part boxes can fail conservatively. Symmetry and equal bounds can hide orientation or material errors. Inspect the result visually.
3. Select static **Workspace** placements. Use anchored Parts with optional numeric `BRCScale` (default 1), or Models with an anchored gameplay PrimaryPart and native Model scale. Each pivot determines position and rotation. Use scales from 0.01 to 100. Keep collision shapes, tags, gameplay scripts and attributes on the host or its ordinary children. Avoid linked packages and the runtime quality controller's `BRCProp` tag.
4. Open **sync.json** in the panel. For new placements enter one printed asset ID, such as `Oak_aabbccddeeff`, in the binding field. Apply will set the string attribute `BRCAsset` on each unbound host. For mixed selections set each host's `BRCAsset` first and leave the field blank. Repeated IDs on distinct placements are expected. Sync refuses to reassign an existing binding.
5. Choose **Preview selection**. Check ADD, KEEP and REPLACE, paths, positions, scales, hashes, sizes and counts. Use **Next** for additional pages. Preview does not modify the place. **Apply** rechecks the selection and templates, builds detached clones, then records all changes as one [Studio undo operation](https://create.roblox.com/docs/reference/engine/classes/ChangeHistoryService). No change means no recording. On failure check the panel for rollback errors and inspect the local copy before saving.
6. For a revision, prepare a fresh index, supply the matching existing templates, reopen the index, then repeat preview and apply. Missing IDs block the batch. Sync never deletes orphaned placements. Reapplying an unchanged digest keeps the existing visual.

Only the direct child `BRCVisual` carrying Sync's ownership metadata is replaceable. Its descendants are disposable, anchored, noncolliding, nonqueryable and untouchable. An unmanaged namesake, added script, foreign child, tag, unexpected attribute, physical joint or changed collision setting blocks replacement. Keep **all** gameplay dependencies outside this subtree. Sync checks common references in Workspace and ServerStorage, including ObjectValues, PrimaryParts and selected Adornee properties. It cannot discover arbitrary script references or every external dependency. Use a separate host for moving props. Never put gameplay data inside the visual.

Sync calls `GetJoints()` only on existing Workspace visual parts. For stored templates and detached clones that query would return an empty list. Instead, Sync rejects joint children and checks both `Part0` and `Part1` of `JointInstance` subclasses (including Weld and Motor6D), WeldConstraint and NoCollisionConstraint anywhere under **Workspace** or **ServerStorage**. Even a disabled or partially connected joint pointing at a template or selected visual blocks the batch, including ADD and KEEP. Move gameplay connections to host parts. Joints parented elsewhere are outside this scan.

Preview scans each of those two services once per batch. Apply repeats Preview before recording, then checks again before commit, including the new copies and outgoing visuals. A new external joint can therefore block Apply even if the panel still shows a valid preview. Remove the dependency and preview again.

The limits are 512 IDs, 1,000 selected hosts, 512 mesh parts and 1,024 descendants per visual. Template, existing visual and replacement trees are each capped at 20,000 instances per batch. Split large selections or deliveries. Preview and apply are synchronous and can pause the editor.

Local success says nothing about published asset permissions, availability, rendering or performance. Check materials, pivots, collision, undo and redo in a disposable local copy. Publishing and any asset uploads need separate authorization.

## Offline checks in a source checkout

Run from the BRC root with Lune 0.10.4 and Rojo 7.6.1. The native test uses the repository's Python GLB test dependencies and a release verifier with bounds.

```powershell
python -B studio/Sync/tests/test_prepare.py --brc target/release/brc.exe
New-Item -ItemType Directory -Force runs | Out-Null
rojo build studio/Sync -o "runs/BRCSync.rbxmx"
lune run studio/Sync/tests/sync.luau "runs/BRCSync.rbxmx"
```

Without `--brc`, Python skips native verification. Lune exercises the packaged sources with fixture services, Roblox instance data and simulated transforms and history. These checks do not run Studio. For manual acceptance use existing templates only. Try two differently scaled, rotated placements and one untouched control. Review a replacement, undo once, redo once, then confirm a second preview shows KEEP. Verify collider identity, tags, script behavior and materials. Add a foreign child inside a visual and confirm preview refuses it.

For the end-to-end delivery test use two different trusted opaque GLBs with positive extents, each fitting one mesh. Use the #177 compact exporter and a verifier with bounds. Omit `--verifier` when one binary supports both. Keep each output directory new.

```powershell
foreach ($scale in 1,2) {
    python -B tests/delivery_sync.py --brc $exporter --verifier target/release/brc.exe --sync studio/Sync --base $firstGlb --replacement $secondGlb --lune (Get-Command lune).Source --studs-per-meter $scale --out "runs/repeat-$scale"
}
```

The test exercises missing and substituted files, aliases, a mixed revision with four replacements and eight unchanged hosts, unchanged repeats and tampered bounds. New metadata stores nine significant digits per float32 coordinate. Older Vector3 attributes may match the exact 1/65536-stud rounding seen in Lune. Changes within that rounding cell cannot be distinguished on those older visuals. Outgoing visuals absent from the new index use the geometry tolerance above.

## Rehearse a door revision

From the checkout root, use Python 3.11+ with Pillow, Rojo and Lune as above. Use a trusted [kit archive](../../docs/distribution.md) built from this checkout with structured GLB export and automatic format selection across CLI and MCP. For a local source build, run these commands in PowerShell with a fresh run name.

```powershell
cargo build --locked --release --bin brc -j2
$kit = python -B scripts/package.py | ConvertFrom-Json
python -B scripts/test_asset_lifecycle.py --archive $kit.archive --sha256 $kit.sha256 --out runs/door
```

The test installs into the new run directory. It generates two original MIT-licensed [door fixtures](../../scripts/lifecycle_door.py) and delivers the first via CLI and the revision via local BRC MCP. Both use a mobile budget, structured GLB export and five measured views. Inspect each revision's `receipt.json`, `build.json`, `verify.json` and `Ready/sync.json`. The decoder checks triangle corners, atlas colors, hierarchy, links, pivots and bounds against the generated source. A separate check requires identical ordinary GLBs and costs from the CLI and agent defaults. The second revision also has a verified [local preview](../../docs/local-preview.md) in `v2/Preview.rbxlx` from an explicit module build. Creating that file does not run Play.

The offline run checks the Rojo package, embeds its Sync ModuleScript in `Benchmark.rbxlx`, compiles the test and checks both indexes. **Only the designated [Studio operator](../../docs/studio-owner.md)** runs the following acceptance steps. Use a fresh registered local Edit copy matching the place SHA-256 in `packet.json`. Keep the selection empty at startup. Never save, publish, open the importer, install a plugin or change permissions for this test.

1. In Edit mode call `return require(game.ReplicatedStorage.Lifecycle)("before")`. The step runs after the invoking command returns so Sync can begin a recording. In a separate call read `return require(game.ReplicatedStorage.Lifecycle)("result")`. Allow time between calls. A scheduling acknowledgement or `running` is incomplete. Keep the JSON and require the expected step and `ok=true`.
2. Repeat for `after`, `history`, then `swing` without other edits. Require `templateJointRefused` in `before` and both `staleJointRefused` and `visualJointRefused` in `after` to be true. Check Output for any `GetJoints` warning. The history step checks undo and redo in one task so intervening commands cannot clear redo. Save JSON at each step and matching nonblank captures before and after the revision and after the swing. Check teal leaves change to rust, grips grow and only the left leaf and grip of the second door swing. Reject blank or stale views. The test checks 32 selected placements and one untouched control, real selection, gameplay ModuleScript identity and behavior, collision, tags, attributes, transforms, native history, foreign-child refusal and rollback on an injected late failure. An unavailable recording or failed assertion blocks acceptance.
3. Stop at the first failure and retain its output. In cleanup always schedule `cleanup`, read its result, then stop only the registered RunId even if cleanup failed. Never clear global history. Use a fresh place for retries.

The fixture adapter builds session-only EditableMeshes from verified positions and triangles, with flat colors sampled from the atlas. It maps translated nodes to Models and checks the shared mesh objects after cloning. This exercises the shipped controller with local templates. Toolbar interaction, native import behavior, full material fidelity, saved-place persistence and published permissions require separate evidence.
