# Give an agent a project budget

Run BRC in a writable project directory with trusted inputs. Keep the executable in a separate location on PATH. Create the policy once and review it with the game owner before committing it to the asset project.

Save JSON as UTF-8. For the `>` examples use a Linux shell, PowerShell 7.4 or newer, or Command Prompt on Windows. Windows PowerShell 5.1 redirects text as UTF-16, which BRC cannot read as JSON.

```sh
brc doctor --json
brc init --json
brc inspect prop.glb --json
brc estimate prop.glb --profile tight --json
brc optimize prop.glb --profile tight --plan --json
brc optimize prop.glb --profile tight --brief --json > fit.json
brc explain fit.json --json
```

After a successful build, verify the [selected GLB or module](fit-glb.md#export-a-static-glb) with `brc verify PATH --json` and validate it in an isolated client. A plan selects no file. Read the exit code before using redirected output. If a repair is indicated, use [repair on a separate copy](automation.md) and rerun inspection on the new GLB.

## Run a local project

Put trusted static GLBs and their local images under `Props`. From the parent directory, preview the defaults with `brc init --plan --json`. Run `brc init --json` once if you need a policy. Review the limits, then run each command separately and stop on a nonzero exit.

```sh
brc optimize Props --out Import1 --plan --json
brc optimize Props --out Import1 --json
brc audit Props --json > sources.json
brc sync Import1/handoff.json --out Review1 --plan --json
brc sync Import1/handoff.json --out Review1 --json
brc watch Props --out Revisions --plan --json
brc watch Props --out Revisions --once --json
```

Check the folder's `result.status` is `ready` and review each asset's advisories. The audit, Sync preparation and watcher are local CLI commands. They need no Python, Studio, network, uploads or credentials. Keep project files private. Use paths relative to this working directory without parent traversal or links. A plan writes nothing. Watch starts its own history with a scored build. To compare it to the earlier manual delivery, run `brc sync Revisions/r000001/handoff.json --against Import1/handoff.json --plan --json`.

### Map Studio observations to sources

`brc audit Props --json` inventories the folder without building. In `result.schema = "brc.project-audit.v1"`, each `assets` row has the relative `path`, the same stable `id` used for delivery and BRCAsset, the source GLB `sha256` and a `content_sha256` including local image dependencies. Use the latter to spot duplicate inputs. `triangles` counts source scene instances. `texture_bytes` estimates RGBA bytes from all declared image headers, or is null if unreadable. These are source costs. Use the optimized report for delivery costs and measure device overhead separately.

Save a complete [Studio inventory](studio-audit.md) locally as `scan.json`. Run `brc audit scan.json --json` to validate it, or `brc audit scan.json --input Props --json` to join sources. Input is a single `brc.studio-audit.v1` report or a `brc.studio-handoff.v1` object containing `reports` (an array of such reports) and `placements` (an array of `{"id":"Oak_aabbccddeeff","path":"Workspace/Grove/Oak[2]"}` records). The latter matches exact BRCAsset IDs to source paths. Repeated IDs are allowed on distinct hosts. Unmatched placements have null `source`.

The Studio Audit plugin can export up to 2 MiB. For `brc audit`, the complete UTF-8 file must fit within **1 MiB**, including all reports and placements. If the combined chunks exceed that limit, select a smaller area in Studio and export a fresh scan. Keep every chunk in order.

For ordinary numeric asset IDs, add an optional top-level `bindings` object beside `profiles` in version 1 `brc.json`. Use only mappings you have confirmed from project records.

```json
{"mesh":{"9007199254740993":"trees/Oak.glb"},"texture":{"1234":"trees/Oak.glb"}}
```

Keys are decimal strings, scoped by kind. Values are exact slash-separated paths relative to the source root. Scan-local `object:N` groups cannot be bound. Read `result.groups` for the report index, kind, group, declared binding, matched source ID or null, placement count and sample paths. The original reports retain omissions, unresolved references and viewport evidence. Never infer identity from sample paths or assign viewport totals to an individual prop.

### Preview a verified update

`brc sync` checks the manifest, verifies every distinct listed file against its SHA-256 and checks scaled GLB bounds and part counts. Without `--out` or with `--plan` it returns the proposed rows only. Otherwise it creates a fresh directory with one `sync.json` in the existing `brc-sync-1` format. Module rows are verified and listed under `skipped_modules`. A standalone Sync request needs at least one GLB. Use the same `--studs-per-meter` value on every revision (default 1). The manifest limit is 512 IDs and 1 MiB. Keep delivered files beside the manifest.

Follow [BRC Sync placement checks](../studio/Sync/README.md#associate-templates-and-placements) in an authorized local copy. Match each `result.templates` name to a trusted Model already there. A verified file cannot prove the identity of a Studio template. Stop if a template is missing. Open `result.index`, select the intended hosts, preview the changes and **apply only after approval**. No CLI command in this workflow edits the place or removes orphaned placements.

### Watch revisions

Run `brc watch Props --out Revisions --json` to continue until Ctrl+C. Each settled change produces one JSON line with its own `exit` and `result` or `error`. Use `--once` for one check with the usual process exit code. The watcher polls file sizes and modification times and waits for 500 ms of quiet by default (`--debounce-ms 50` to `60000`). It skips `.git` and `runs`. Keep all outputs outside the source tree. Use `--once` after tools that preserve size and timestamps.

The watcher compares source and image hashes, names, compiler, settings and policy. Pass the same `--profile` or `--target`, `--combined`, `--format` and `--multi-angle` choices as the folder build. Each change runs scored folder optimization with all shared limits. An unchanged restart verifies the previous delivery and returns `unchanged`. A blocked build keeps its diagnostics and cannot advance the comparison base.

Use one writer and a dedicated directory. Each completed revision has `complete`, `revision.json`, `report.json`, `handoff.json`, delivered files and, if there are GLBs, `sync.json`. Only use a completed revision after a successful response. `result.changes` compares added, removed, changed and unchanged IDs by output format and digest with the previous complete revision. A null comparison means the first build. Inspect `result.build.assets` and the saved report before opening `result.sync.index` in Sync. Start a new history at 10,000 revisions. Interrupted directories remain available for diagnosis.

## Deliver a folder for Studio

Run these commands from the same project directory. Use a fresh destination each time.

```sh
brc optimize assets --plan --json
brc optimize assets --out Import1 --json
brc handoff Import1/handoff.json --json
```

`--out` works on one file or a directory. It copies and verifies the final selections only after the entire build passes. A plan writes nothing, a rejected build keeps its evidence under `runs`, and fast drafts cannot be delivered. Choose a new relative folder outside the input tree with an existing parent.

`result.delivery.sources` maps each source name to a stable ID derived from its relative path. Look up that ID in `delivery.items` for the file path and SHA-256. Equal verified outputs of the same format share one physical file even when separate fits produced them. Each ID remains in the manifest. Studio import can create cloud assets even with **Upload to Roblox** unchecked. Only import with permission. For [local previews](runtime.md#preview-a-module), build with `--format module`. Follow the [module instructions](runtime.md) for any `.rbxmx` files.

For a shorter agent response add `--compact-reply` to a folder build with `--out`, or send `"compact_reply":true` over JSON Lines or MCP. Each successful row lists the source path, stable ID, delivered file, format, advisories and any visual risk codes. Shared files still count once per source toward the budget. The regular result, including costs by asset and risk evidence, is saved at `delivery.report`. Use `--brief` to shorten that file as well. Keep that file local if it contains project paths. Use `brc explain Import1/report.json --json` for details. Plans and failures keep the usual diagnostics and write no delivery.

On the next build use `--out Import2`. Run `brc handoff Import2/handoff.json --against Import1/handoff.json --json` to [identify changes](automation.md#verify-a-manifest). Moving a source to a new relative path changes its ID.

## Fit a directory

Run from the asset project. Use a directory of trusted static GLBs for independent outputs under a shared budget. For placements, LODs or one packet with shared maps, use [pack](pack.md).

```sh
brc optimize ./assets --target roblox-mobile --plan --json
brc optimize ./assets --target roblox-mobile --json
brc optimize ./assets --target roblox-mobile --format glb --json
brc optimize ./assets --target roblox-mobile --format auto --combined totals.json --json
```

Directories default to `auto`. BRC chooses separately for each model, so an opaque prop can yield a GLB while glass yields a module. Read `result.requested_format`, `assets[].fit.format` and any `fit.format_reason`. Use `--format module` for a module-only pipeline or `--format glb` to require [static GLB export](fit-glb.md#export-a-static-glb) for every model. An incompatible material then blocks the project with exit 2. A missed budget or visual check never triggers a format switch. Without a target or profile, BRC uses the project standard or built-in mobile limits if `brc.json` is absent.

The resolved profile caps **each model and the sum of all paths**. With the built-in mobile target the shared triangle limit is 6,000. To change only the shared limits, pass a JSON file like this. All four totals are required. Optional weights are integers from 1 to 100, default 1, keyed by exact slash-separated paths relative to the input directory.

```json
{"triangles":9000,"parts":36,"texture_bytes":2097152,"packet_bytes":4800000,"weights":{"vehicles/cab.glb":3}}
```

Discovery sorts paths recursively, skips `.git` and `runs` directories and rejects links, special files and parent traversal. Keep files stable. Limits are 10,000 entries and 64 models, 256 MiB per GLB with 8 MiB of JSON, and up to 256 local images totaling 256 MiB per model (64 MiB each). All declared external images must be present. Blender scenes and animated, skinned or morph GLBs require manual review. Supply a reference only for a single file.

Plans check paths and dependencies without writing files or measuring costs. With `--format auto`, output choices remain pending until the build.

Builds run one fit at a time. When the measured sum exceeds a limit, BRC divides the contested resources by weight, returns unused shares to larger models and retries affected fits once. It checks every final sum again. A rejection can mean this bounded search found no fit. Equal GLB and local image hashes at equal limits can reuse a successful output or a completed refusal within one round. Each path still pays its full cost, including decoded maps and equivalent BRC packet bytes. For GLB outputs, `fit.selected.glb_bytes` reports the file size separately.

On reuse, `reused_from` identifies the row that produced the evidence. The copied timings are null. Both `fit.input` and any recovery retry identify the current path. Execution errors and interrupted probes are never reused.

Check the exit and `result.status` before using any output. Only `ready` means the whole directory passed the active resource and visual checks. A `draft` skips visual scoring. A `blocked` project can contain individually passing rows. Exit 1 covers rejection or outstanding manual inputs. Exit 2 covers invalid inputs and execution errors. Read `assets[].status`, `decision.advisories`, `fit.selected` and `rounds`. Earlier selections under `initial` are evidence only.

Verify each final `fit.selected.module` with `brc verify PATH --json`. For `fit.selected.glb`, run `brc verify PATH --sha256 DIGEST --json` with `fit.selected.glb_sha256`.

For JSON requests use the same `optimize` operation with a directory `input`, optional `format` and optional `combined` file path.

## Rebuild changed props

Run scored folder builds from the same trusted project. Keep `runs/` and the cache between builds. Edit a model or its local images, then choose a fresh destination.

```sh
brc optimize assets --cache-dir .brc-cache --out Import1 --compact-reply --json
brc optimize assets --cache-dir .brc-cache --out Import2 --compact-reply --json
brc handoff Import2/handoff.json --against Import1/handoff.json --json
```

In CLI JSON or JSON Lines use `{"op":"optimize","input":"assets","cache_dir":".brc-cache","out":"Import2","compact_reply":true}`. The embedded host rejects `cache_dir` because its executable hash cannot identify the loaded compiler library. The cache also works without `out`. Choose a project-relative cache directory separate from the input, `runs` and delivery. A plan checks the path without creating or consulting entries. Single files and `--fast` cannot use the cache. Omit `--cache-dir` to skip it entirely.

Read `result.cache.hits`, `misses` and `invalid` (a subset of misses), plus `result.fit_calls` for actual searches. Counts cover both allocation rounds. Each final asset reports `cache` as `hit`, `miss` or `reused` for a duplicate in the same round. The detailed report includes `initial_cache` for retried assets. Compact rows map source `path` to `id` and `file` even on hits. Reuse preserves warnings and sets the original fit time to null.

The local index references passing fits in `runs/`. BRC hashes the complete GLB and every declared local image, checks the compiler build, profile, combined limits and weights, effective per-round caps, format, scoring, recovery and brief settings, then verifies evidence and the selected artifact before reuse. Missing or damaged entries rebuild. Invalid inputs and unsafe paths still block delivery. Every build recalculates totals and verifies fresh copies. A passing fit from a blocked folder can be reused individually. The full folder must still pass.

Keep inputs stable during each build. Only share a cache with trusted local processes. Concurrent writers publish complete entries by rename. Remove the index when idle to reclaim its space or force fresh searches. This leaves run evidence and deliveries intact. For a reproducible 500-prop timing test, run `python scripts/bench_folder_cache.py target/release/brc` from the checkout. It uses eight separately budgeted folders to respect the 64-model limit.

## Deliver several budgeted groups together

Use `--groups` when each child directory has its own total budget and all the props belong to one project. For example, put the models in `inputs/Foundry/` and `inputs/Harbor/`. Give each prop a per-model profile and declare the exact child names and their four aggregate limits in `brc.json`.

```json
{
  "version": 1,
  "profiles": {
    "standard": {"triangles": 192, "parts": 2, "texture_bytes": 524288, "packet_bytes": 800000}
  },
  "groups": {
    "Foundry": {"triangles": 7168, "parts": 128, "texture_bytes": 33554432, "packet_bytes": 51200000},
    "Harbor": {"triangles": 5000, "parts": 64, "texture_bytes": 16777216, "packet_bytes": 25600000}
  }
}
```

```sh
brc optimize inputs --groups --profile standard --format glb --plan --json
brc optimize inputs --groups --profile standard --format glb --cache-dir Cache --out Import1 --brief --compact-reply --json
brc explain Import1/report.json --json
brc handoff Import1/handoff.json --json
# Edit the sources, then build to a fresh directory.
brc optimize inputs --groups --profile standard --format glb --cache-dir Cache --out Import2 --against Import1/handoff.json --brief --compact-reply --json
brc handoff Import2/handoff.json --against Import1/handoff.json --json
brc sync Import2/handoff.json --against Import1/handoff.json --out Review2 --json
```

In CLI JSON or JSON Lines use `"groups":true` and optionally `"against":"Import1/handoff.json"` with `out`. Omitting `--groups` keeps ordinary single-folder discovery and budgets. Grouped builds require scored fits and conflict with `--fast` and `--combined`. The chosen profile or target still limits every asset. Each group independently pays for all paths, including duplicates, and can retry affected fits once. Spare capacity stays in that group.

Use project-relative paths and 1–8 direct children, each with 1–64 GLBs including nested folders. The whole tree retains the 10,000-entry limit and runs one fit at a time. Use 1–64 ASCII letters, digits, hyphens or underscores for each group name. Match case exactly, avoid case aliases and keep `runs` reserved. Keep the root free of other entries. Groups accept GLBs and local PNG or JPEG images. Links, nested `runs` or `.git` directories, Blender scenes and unrelated files block the build. Normal GLB size and dependency checks still apply.

Read `result.groups[name]` for totals, limits, rounds and diagnostics. The flat `assets` list uses paths relative to `inputs`. For example, `Foundry/item-001.glb` and `Harbor/item-001.glb` keep different IDs, exactly as in a single build rooted at `inputs`. If any group fails, BRC withholds the entire delivery and keeps fit evidence. On success, the files sit beside one verified `handoff.json`. Use `--brief` with `--compact-reply` for large projects. The saved detailed report is limited to 8 MiB and the manifest to 1 MiB.

Run `brc explain` on the detailed JSON at `result.delivery.report`, never the compact receipt. If a grouped build is blocked, there is no delivery folder. Save its full JSON reply as UTF-8 and run `brc explain blocked.json --json`. Check `reported_status`, `shared_measured` and each `shared_failures` entry for the group, check, measured cost and limit. Earlier overruns in `initial_shared_failures` describe the first round. Exit 0 from `explain` means the report was read successfully. Keep the original build verdict.

Optional audit `bindings` can coexist with `groups`. Use the same common-root paths, including the group name. The ordinary Audit and Watch commands still have a 64-model limit. Sync accepts the whole grouped manifest.

Use `fit_calls` and `cache.hits` to distinguish searches from revalidation. A policy edit can cause new searches even if output bytes stay identical. With `--against`, `manifest_changes` compares the previous manifest's IDs, formats and digests, and `visual_changes` lists the new and changed outputs with their existing fit metrics, advisories and evidence paths. This comparison reads the earlier manifest only. Run `brc handoff` separately to recheck the earlier files.

## Choose detail

Run `brc profiles --json` in the asset directory to see the available targets and their actual limits. The same read-only request works through the worker (`{"op":"profiles"}`) and MCP (`brc_profiles`). Without `brc.json`, you can use the built-in targets immediately. Run `brc init` before choosing a named profile with `--profile NAME`.

`brc doctor --json` reports missing or invalid settings in `result.project_policy`. This is advisory. The doctor gate covers installation checks. A malformed profile or any triangle limit outside 16 to 16,000 blocks use of the project policy. If a target is missing, check its corresponding profile and triangle ceiling before changing any limits.

For a static GLB with no fixed triangle target, try `brc optimize prop.glb --target roblox-auto --json`. This tries increasing triangle ceilings and stops at the first passing candidate. It checks the lit view and five additional opaque views. Inspect the result in Studio for lost lettering, reflections or thin parts. A passing score can miss those details.

| Target | Project profile | Triangle ceiling | Typical use |
| --- | --- | ---: | --- |
| `roblox-compact` | compact | 1,500 | Repeated background props |
| `roblox-mobile` | standard | 6,000 | General props |
| `roblox-detailed` | detailed | 10,000 | Machinery or thin attachments |
| `roblox-hero` | hero | 16,000 | A prop seen up close |
| `roblox-auto` | standard | Up to 16,000 | Find the first passing tier |

With no project file, auto uses the hero resource limits below. In a project it honors `standard`, so a new project stops at 6,000. For example, a standard limit of 8,500 gives steps of 1,500, 6,000 and 8,500. Only the triangle ceiling changes between steps. Auto keeps the same texture, part and packet limits and tries atlases from 256 down to 32 pixels at each step. An explicit reference or a Blender scene uses one view. Auto requires visual scoring and excludes `--fast`.

Read `optimization.triangle_steps` for the auto search order, `selected.budget` for the winning ceiling and `selected.actual.triangles` for measured geometry. Use `--plan` to see the per-candidate limits without building. Fixed targets start at the requested cap and can retry smaller sizes. An existing project must define the corresponding profile within the target ceiling. Use `--profile NAME` for a custom limit up to 16,000. Existing files are never migrated automatically. Manual `fit`, scene packs and raw mobile exports retain their 6,000 limit.

## Fast drafts

Use `brc optimize prop.glb --target roblox-mobile --fast --json` or send `{"op":"optimize","input":"prop.glb","target":"roblox-mobile","fast":true}`. A named profile works too. Add `--plan` to inspect the search without building.

The draft skips the control render, comparison, adaptive GLB layout and normal transfer. It stops at the first standard candidate that fits every resource limit. It can still try smaller atlases or lower triangle targets. A saved Blender frame still needs extraction. Supplying a reference conflicts with fast mode.

Check `resource_passed` for budget compliance. A draft reports `visual: "disabled"`, `optimization.fast: true`, null `gate_passed` and null `selected.visual_passed` on success. A rejected draft exits 1 with no selection. Use the default mode to evaluate appearance.

## Limits

The 6,000-triangle cap applies to a whole BRC mobile fit. A simple prop can use far fewer triangles. A complex prop that misses its visual check needs review. BRC never raises a project cap to rescue a failed fit. For a separate higher-detail build use [scene export](scenes.md) with an explicit budget and check its actual costs. [Roblox geometry specifications](https://create.roblox.com/docs/art/modeling/specifications) describe individual meshes separately.

For a one-off GLB or Blender scene, use `brc optimize prop.glb --target roblox-mobile --plan --json`. Remove `--plan` to build. This target reads the local `standard` profile when a project file exists. With no file it uses the standard limits shown below. An invalid policy or a missing standard profile in an existing file stops the build. Do not mix `--profile` with `--target`.

`brc init` creates `brc.json` in the current directory and refuses to replace it. The version 1 defaults are examples. The compact, tight and standard profiles match the three mobile benchmark budgets. Set project-specific limits by replacing numbers or adding a named object to `profiles`. All four fields are required for each profile. The default name is `standard`. There is no parent-directory lookup. `estimate`, `optimize` and `watch` use these limits. Optional audit bindings leave the limits unchanged.

```json
{
  "version": 1,
  "profiles": {
    "compact": {"triangles":1500, "texture_bytes":98304, "packet_bytes":800000, "parts":12},
    "tight": {"triangles":3000, "texture_bytes":524288, "packet_bytes":1600000, "parts":12},
    "standard": {"triangles":6000, "texture_bytes":1310720, "packet_bytes":3200000, "parts":24},
    "detailed": {"triangles":10000, "texture_bytes":1310720, "packet_bytes":4800000, "parts":24},
    "hero": {"triangles":16000, "texture_bytes":1310720, "packet_bytes":6400000, "parts":24}
  }
}
```

The first limit is the total near triangles, from 16 to 16,000 for a named profile. Texture bytes count decoded RGBA maps. Packet bytes count the serialized payload inside the Roblox module. Parts count runtime mesh chunks. The estimate shows how many full maps would fit by themselves at each atlas size. Uniform channels can use one texel. The actual build measures every limit and reports the SHA-256 of the policy file. Device memory, frame time, peak build memory and the enclosing XML file have separate costs.

`optimize` delegates to [fit](fit-glb.md). Use a static GLB or the saved frame of a trusted Blender scene. Pass `--reference ref.png` for an independent first lit comparison. Without a reference, `optimize` compares covered samples and lit color against a 512px compiler control. This keeps dark objects measurable. Brightness is an additional diagnostic that can be unavailable for an entirely dark control. Supplied references retain their own brightness and validity checks.

For GLBs, BRC tries adaptive texture allocation, attachment protection and normal transfer where eligible. If a candidate with baked normal maps fails, the search retries once without baking at the same size and triangle limit. The `normal_transfer` and `retried_without_transfer` fields refer to this texture step. The separate `glossy_normal_transfer` field reports a vertex normal correction that can also run on the retry. Plans label these conditional jobs. The `optimization` object records the strategy. Read `selected.decisions` for operations actually used and review flags for fine detail, transparency or borderline first views. These flags are prompts for inspection. A clear flag cannot guarantee fidelity. Run the [independent search](quality-search.md) before approving a prop. The manual `fit` defaults are unchanged.

### Packet limits

For fixed targets and named profiles, when only the packet is too large, GLB optimization can make one retry at the same atlas size. This can preserve lettering that would blur when the atlas width halves. The retry needs a 128 or 256 pixel atlas, room for the materials at half that width, at least 64 triangles and 65,536 decoded texture bytes, and a packet cap of at most 3,200,000 bytes. It runs after any retry without normal transfer. Manual fits, supplied references, fast drafts, packs and Blender inputs keep their existing search.

`plan.packet_refit` describes this conditional trial. The optimizer estimates the fixed texture payload, reserves 3% of the remaining packet space and skips a target below 75% of the measured triangles. Usually the retry lowers the triangle target. For directional texture strips, it keeps the original mesh and rounds UVs to five decimal places before measuring and scoring the packet. This moves each coordinate by at most 0.0013 texels at 256 pixels. The trial reports `decisions.compact_uv`. The estimate changes no limits. Every candidate must pass the original resource and visual checks.

A passing retry competes with the first passing ordinary candidate. To keep the larger atlas it must reduce lit color error by at least 0.003 and 12%, with at most 0.003 loss in silhouette IoU. If only the retry passes, it wins. Look for `decisions.packet_refit` on the extra trial and `selected.decisions.packet_choice` for `texture` (retry) or `geometry` (ordinary winner) when a retry qualified. BRC writes only the winning asset. Check other angles and small features before delivery.

Exit 1 means measured rejection. Exit 2 means invalid input or an execution error. An absent score or null gate is unmeasured.

## Wire requests

Use `brc --json -` with one object on stdin or `brc --worker` with one object per line. Use the same working directory across calls. Keep the files stable until the answer arrives.

```jsonl
{"op":"init"}
{"op":"estimate","input":"prop.glb","profile":"tight"}
{"op":"optimize","input":"prop.glb","profile":"tight","plan":true}
{"op":"optimize","input":"prop.glb","profile":"tight","brief":true}
```

For one packet with placements, pass an explicit [scene pack](pack.md). For individual limits across a batch, see [agent requests](agents.md).

## Clean old rejections

`brc clean --days 7 --json` lists old rejected mobile fits in the local `runs` directory. Only a numbered fit directory containing a single rejected mobile module manifest with a matching evidence path qualifies. Directories ending in `-original`, `-refit` or `-original-refit` are outside this cleanup scope. Successful modules, controls, captures, benchmark runs, mixed directories and unrelated files stay in place. Review `result.directories` first. Supply the returned digest with `brc clean --days 7 --apply DIGEST --json` to remove that exact set. Any changed candidate list or content requires another dry run. Run cleanup with exclusive access to a trusted local directory. It deletes files individually and can partially complete if an I/O error occurs. This command is CLI only.
