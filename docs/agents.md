# Automate BRC

Give your agent the path to the executable and the asset project. For example, ask it to “Fit `prop.glb` to our mobile budget, verify the module and report the triangle count and decoded texture bytes.” Keep the whole kit together. The same [commands](README.md) work in a terminal.

## Plan and deliver

MCP fit and optimization plans return the route, job count, limits, and outstanding work.
Set `full_plan: true` together with `plan: true` for the individual candidate jobs.
A plan checks paths and options. Import, rendering and verification can still fail.

- For animation, use `brc_timeline` or `brc timeline shot.blend --json` before [scene export](scenes.md).
- Use `brc_pack_diff` to compare layouts or `brc pack next.json --against old.json --json` to build and compare. See [pack](pack.md).
- For approved hashes, use [`brc_handoff`](automation.md#verify-a-manifest) with a manifest. Set `verdicts_out` to save the per-SKU verdicts or `search` and `stage` to recover copies.

## Install the BRC skill

The source checkout and offline kit both include [skills/brc/SKILL.md](../skills/brc/SKILL.md). Copy the entire `skills/brc` folder into your agent's skill directory, then reload skills. For a host that reads `~/.agents/skills`, the installed path is `~/.agents/skills/brc/SKILL.md`. Review any existing copy before replacing it. The skill contains instructions. Keep the executable on PATH and its `blender` folder beside it.

Ask the agent to “Use $brc to plan a Roblox mobile fit for prop.glb and show the limits.” A plan reports the resolved budget without writing a module.

## First conversion

Run from the asset project so BRC reads the right `brc.json`.

```sh
brc optimize prop.glb --target roblox-mobile --plan --json
brc optimize prop.glb --target roblox-mobile --json
```

On exit 0 from the build, run `brc verify PATH --json` with `result.selected.module` as PATH. Return the path, `result.selected.actual`, limits, warnings and which views you checked. Plans never produce modules. For an explicitly requested draft, add `--fast` and report visual quality as unmeasured.

For static GLBs, add `--multi-angle` to both commands to require [five additional source views](fit-glb.md#check-five-source-views). JSON and MCP optimize and fit requests accept `"multi_angle":true`. Inspect `selected.multi_angle.views` on success or the last measured view on each rejected candidate. Keep the option enabled on retries.

For a [packet-limited GLB](project.md#packet-limits), `plan.packet_refit` allows one conditional trial. Check `selected.decisions.packet_choice` and inspect other angles if it is present. A passing alternative in `candidates` has no module.

On exit 1, report the failed checks and keep the requested limits. On exit 2, read the diagnostic and fix the input or command. Never pick up an old module by searching the output directory.

For repeated drafts, keep one `brc --worker` process open in the asset project. Send one JSON object per line and read one reply before sending the next. This avoids launching the compiler for each model.

## Choose the shortest route

Start with `brc doctor --json` and `brc --capabilities --json`. Check `result.optimize.targets["roblox-mobile"]` for the shortcut and its fallback limits. Use [inspect, repair, explain, verify and compare](automation.md) for individual assets. Use [a reviewed project budget](project.md) across builds. Choose [pack](pack.md) for several props sharing one scene budget.

After verification, compare a self-contained static GLB and its module with the [kit image comparison](verify-asset.md). A source checkout also supports `--lit` with the full verifier for six controlled Cycles comparisons. Review the saved images before delivery.

For explicit GLB limits use [fit](fit-glb.md). In PowerShell, save the native exit immediately. Reading a file or printing JSON afterward can hide a rejection from the caller. With the fit arguments in `$fitArgs` including `--json`, a script can preserve the status and summarize a packet refusal this way.

```powershell
$raw = & .\BRC\brc.exe fit @fitArgs
$status = $LASTEXITCODE
$raw | Set-Content -Encoding utf8 fit-result.json
$reply = $raw | ConvertFrom-Json
if ($status -eq 1) {
    $reply.result.candidates | Where-Object { $_.violations -contains 'packet_bytes' } |
        Sort-Object { $_.actual.packet_bytes } | Select-Object -First 1 actual, violations, visual_passed
}
exit $status
```

Report the smallest observed packet, its overrun and any other violations. A null `visual_passed` means unmeasured. An automatic control can exist even if no candidate reached scoring.

| Request | Command or request | What to verify |
|---|---|---|
| Find the first passing detail tier | `brc optimize prop.glb --target roblox-auto --json` | Use MCP `brc_optimize` with `target="roblox-auto"` or the same JSON field. Read [project ceilings](project.md#choose-detail) first. Without a project this can exceed 6,000 triangles. |
| General mobile fit | `brc optimize prop.glb --target roblox-mobile --json` | Read `result.policy.source` and `result.limits`. The current directory's standard profile takes precedence. Only a missing `brc.json` allows the built-in defaults. |
| Static GLB or saved Blender frame under hard limits | `brc fit INPUT --triangles 3000 --texture-bytes 524288 --packet-bytes 1600000 --parts 12 --json` | Substitute project limits. Check `result.selected`, warnings and visual status. |
| Known settings, skip the search | `brc --input prop.glb --direct-glb --mobile --module-only --atlas-size 128 --budget 3000 --json` | A budget alone is a target. Add `resource_limits` for hard caps. |
| Rig or cloth over time | `brc --input cape.blend --frames 1:24:2 --mobile --json` | Inspect skinned and cloth part counts, sampled fallback issues, pins, contacts and time stepping in Studio. |
| Animated feathers and lightning | Evaluate explicit poses, then use [binary snapshots](brcmesh.md) or JSON and compare each frame | Plume and wingbeat are procedural mesh motion. Thunder and chain change arc geometry. Changing topology requires snapshots. No automatic feather system or Beam conversion is implied. |
| Particles | Use the Blender bridge with a frame range for supported particles. Use snapshots for evaluated trails and shards. | Check per-frame counts and playback. The comet fixture includes a Blender emitter. The vortex is procedural. Neither validates a native ParticleEmitter. |
| Relightable materials | `--relightable` or `--mobile` | Review approximations and test other angles. Reserve static baking for a fixed lighting requirement. |
| Fast diagnosis | `--focus burst/6 --scores-only --against baselines/preview.json --json` from the checkout | Inspect first mismatch, motion and predecessor context. Drop scores-only to see images. |

Honor the game's limits over the examples. Choose either `--target` or `--profile` with `optimize`. Use [fit](fit-glb.md) for explicit numbers. A mobile profile on a desktop is a resource policy. Only measurements on the device establish memory headroom or frame time.

## Machine interface

`brc --capabilities --json` exposes the fit input schema, host flags and exit meanings. Add `--json` to a one-shot command to get one stdout line with `exit` and either `result` or `error`. Help and version are human-readable. Use `brc --json -` with a single UTF-8 request on stdin (8 MiB maximum, read to EOF) to avoid shell quoting and option parsing. Send the same JSON as individual lines to `brc --worker` for repeated work. Both JSON input routes bypass benchmark artifact reuse. A worker is local and serial. Do not mix concurrent writes on its stdin.

```jsonl
{"op":"optimize","input":"prop.glb","target":"roblox-mobile","plan":true}
{"op":"optimize","input":"prop.glb","target":"roblox-mobile","brief":true}
{"fit":{"input":"prop.glb","triangles":3000,"texture_bytes":524288,"packet_bytes":1600000,"parts":12,"plan":true}}
{"fit":{"input":"prop.glb","triangles":3000,"texture_bytes":524288,"packet_bytes":1600000,"parts":12},"brief":true}
```

In fit replies, exit 0 covers both plans and successful builds. A plan has no selection. A measured rejection is exit 1. Exit 2 requires correction. Stop on errors and inspect any partial evidence. In other requests use `check:true` for preflight where supported. The CLI exposes `--check` and `--brief`. Worker requests keep these controls on the outer object.

### Reuse a release worker from Node

In a trusted **source checkout** with Node 20+ and a persistent REPL, open one process for repeated JSON requests. Start at the checkout root and use the actual executable path. On Windows include `.exe`.

```js
const { pathToFileURL } = await import("node:url")
const { startWorker } = await import(pathToFileURL("scripts/worker.mjs").href)
const worker = startWorker("./target/release/brc")
console.log(await worker.request({ input: "fixtures/sneaker/1.json",
  albedo: "fixtures/sneaker/albedo.png", check: true }))
```

Send one request at a time. Subsequent calls reuse the worker and read inputs again. This example creates fresh CPU preview scores for one frame.

```js
const reply = await worker.request({ focus: ["burst/6"], scores_only: true,
  brief: true, against: "baselines/preview.json" })
console.log(reply.exit, reply.result ?? reply.error)
```

Inspect every exit code. Measured misses (1) and request errors (2) are normal replies. A fit array can return exit 2 with per-job results in `result.fits`. Use the CLI for separate commands such as `brc verify`.

Run `await worker.close()` at the end of the session and before rebuilding or changing executables. It waits for a pending request to finish. In scripts, close the worker in a `finally` block. A broken pipe or malformed reply ends the session and makes `close()` reject too. Check for partial output before retrying with a new worker.

## Fit an asset pack

Read `fit.array` in capabilities. For up to 64 trusted GLB builds, send a JSON array to `brc --json -` on stdin or as one line to `brc --worker`. The embedded host also accepts the array. Each entry is the inner fit specification. Use individual fit objects for plans and full diagnostics. The MCP equivalent is `brc_fit_batch` with this array under `jobs`.

This example tests two policies on one prop. Add other models to the same array to amortize process startup. In a shell with input redirection, save it as `pack.json` and run `brc --json - < pack.json`. On PowerShell use `Get-Content -Raw pack.json | brc --json -` with UTF-8 output.

```json
[
  {"input":"prop.glb","triangles":1500,"texture_bytes":98304,"packet_bytes":800000,"parts":12},
  {"input":"prop.glb","triangles":3000,"texture_bytes":524288,"packet_bytes":1600000,"parts":12}
]
```

Keep the source and all external images stable until the reply. Consecutive identical path spellings share one source snapshot, the high-detail control when requested, and bounded intermediate data. Sharing stops at a different path, a build error or the end of the request. Each row applies its own limits and writes separate evidence. For an automatic control, an identical packet SHA-256 and atlas size can reuse a successful comparison from the same model group. A supplied reference always gets an independent comparison. No decoded model persists between requests.

Two adjacent groups of small opaque models can run together on the existing worker pool. All replies stay in request order. Read the returned paths after completion because the order in which files appear on disk can differ. Use the outer request time for throughput. Adding up overlapping row times will overstate the wait.

1. Validate policies before submitting. Malformed specifications reject the whole array before any output. Plans and Blender scenes require the individual request form.
2. Read `result.fits` in input order even on nonzero process exit. Each row has its own compact `exit` and `result` or `error`. The outer exit is the largest row exit. Missing files and conversion failures produce a row with exit 2 and later jobs still run.
3. Use only a successful row's `result.selected.module`. Retry only affected rows. Use the outer `result.ms` for the whole pack and include launch and transport time when measuring agent latency.

## Repeat Blender fits

In a short-lived `brc --worker` process, send one line per saved-frame fit. Check `fit.keep_blender_jsonl` in capabilities. The option belongs on the outer object and requires the JSON Lines worker.

```jsonl
{"fit":{"input":"bench.blend","triangles":3000,"texture_bytes":524288,"packet_bytes":1600000},"brief":true,"keep_blender":true}
{"fit":{"input":"lamp.blend","triangles":1500,"texture_bytes":98304,"packet_bytes":800000},"brief":true,"keep_blender":true}
```

The first request launches headless Blender. Each subsequent request reopens its source with scripts disabled and evaluates fresh stages. Failed extraction discards the child. An ordinary Blender export closes the retained process before launching a new one. Close worker stdin and wait for exit when done. The last scene remains resident while idle, so leave reuse off for memory-constrained hosts or unrelated projects.

## MCP and Studio

Register BRC alongside the [Roblox Studio MCP server](https://create.roblox.com/docs/studio/mcp) in a client supporting multiple servers. The client calls each independently. This example uses a common client configuration format. Use absolute paths and replace both placeholders.

```json
{"mcpServers":{"brc":{"command":"/path/to/brc","args":["mcp","--root","/path/to/asset-workspace"]}}}
```

For a static GLB, call `brc_optimize` with `{"input":"props/chair.glb","plan":true}`, then remove `plan` to build. To use the [`tight` profile](project.md) from the server root's `brc.json`, include `"profile":"tight"` in both calls. An explicit profile must exist in that file. Check the resolved limits before building. Omit `profile` to use the standard budget or, if the file is absent, built-in limits.

For an explicit draft, pass `"fast":true` to skip visual checks and keep the caps. An optional `reference` is a relative PNG and conflicts with fast mode. For caller-defined caps, use `brc_fit`.

On servers whose schema lacks `profile`, run `brc optimize props/chair.glb --profile tight --plan --json` in the project directory and remove `--plan` to build. This preserves the [automatic search](project.md).

The local [stdio tool](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) is `brc_fit`. Pass the inner fit object only, with relative GLB and optional PNG paths. Use `plan:true` first. The response includes the compact envelope in `structuredContent` and in text. A nonzero exit sets `isError`. Read the measured rejection before retrying. Each request is limited to 64 KiB. Only use trusted files and a trusted writable root. Paths are checked, but concurrent path replacement and resource exhaustion are outside this trust model.

Discover the exact schemas with `tools/list`. The server also exposes `brc_doctor`, `brc_inspect`, `brc_repair`, `brc_explain`, `brc_verify`, `brc_handoff`, `brc_pack_diff`, `brc_compare`, `brc_pack`, `brc_fit_batch`, `brc_fit_blend` and `brc_timeline`. The last two tools can launch headless Blender. Only allow trusted scenes and dependencies. Linked files may be read outside the root by Blender even with automatic script execution disabled.

BRC writes builds under `runs` and repairs beside the source. It cannot upload, publish or insert a module into Studio. Use the returned path for the [local module handoff](runtime.md). An agent connected to Studio can separately inspect and test the imported module. No Studio connection is needed to compile.

Use one release binary per checkout. A worker runs locally with the caller's filesystem permissions. Only send it trusted local input. Start a new worker after updating the binary.

### Read a build decision

For `brc_optimize`, `brc_fit`, `brc_fit_blend` and `brc_pack`, read `result.decision` in the MCP response. For `brc_fit_batch`, read each job's `result.decision` inside `result.fits`. Invalid requests keep their exit-2 error. Read the error before looking for a result.

| Status | Meaning |
| --- | --- |
| `planned` | Preflight only. Import, resource usage and visual quality remain unmeasured. |
| `unscored` | No measured visual verdict. A budget-only draft still needs its quality checks. |
| `blocked` | The active resource or visual check failed. Read `blockers` and the attempt details. Do not deliver a rejected fit. |
| `passed` | The selected module passed the requested resource and visual checks. Verify the module before handoff. |

For example, a dark asset can pass coverage control while a brightness threshold misses its silhouette.

```json
{"status":"passed","active_visual":"coverage_control","blockers":[],"advisories":["brightness_failed","review_fine_detail"]}
```

For a request to hand off every passing build, include this verified module and disclose both advisories. The brightness diagnostic is secondary only under coverage control. Read `selected.brightness` for its measurement and `selected.decisions` for review flags. A missing brightness measurement is unknown. A fit pass does not establish independent visual review or Studio sign-off. For packs, inspect individual assets for additional review notes.

## Plan a build and limit the reply

For visual iteration on evaluated JSON or BRCMESH, use [preview only](generation.md#preview-evaluated-snapshots) to get the same PNG and a manifest without writing a packet or Studio place. Check for `snapshot_preview_only` and `snapshot_reference` before using this path. Supply a separate reference for each snapshot you want to score.

For automated checks, use [verdict only](generation.md#score-without-saving-files) with a reference per pose. It returns scores and raw RGB digests without writing to `runs`. Use `fail_fast:true` on the batch to stop at the first mismatch. Request a preview for the failed job when you need an image.

Run `python scripts/test_snapshot_profiles.py target/release/brc.exe` to check verdicts against previews and compare every preview's silhouette and color scores against the pinned baseline. It returns JSON with the frame count, output bytes and failed keys, and removes its temporary outputs. This test and the `--verdicts` benchmark use Pillow to check each RGB digest against the decoded PNG.

Run `brc --capabilities` or send the first line below to a worker or embedded host. The reply advertises the JSON protocol version, input types, batch forms, limits and host features. The embedded host omits benchmark execution and persistent Blender support.

The next two lines check and build the same one-job batch. Run from a checkout with the surface fixtures installed. The check leaves the run name available.

```jsonl
{"capabilities":true}
{"check":true,"batch":[{"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"name":"metal-test"}]}
{"brief":true,"batch":[{"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"name":"metal-test"}]}
```

- Use `check` with an input or batch to validate options, source readability, explicit output names, the direct Blender size limit and supplied albedo or reference images. Plans list jobs in execution result order with importer routes and effective budgets. Stage replays inherit their atlas. Checks stop at the first error. They never reserve names, create output, launch Blender or evaluate geometry. Source compatibility, dependencies, quality and changes between check and build remain runtime concerns.
- Use `brief` with a conversion or benchmark to reduce response size. Keep it separate from `check`. Both flags belong on the outer JSON request. Full reports remain the default. Read the manifest or report in `evidence` to investigate. Scene replies summarize issue records by code and report material blocker counts. A null count means the audit was unavailable. Failed comparisons retain their worst region. Benchmark replies retain nonpassing cases.
- Always check `exit` first. A null or absent gate gives no positive quality verdict. Inspect each job's gate in a batch. Errors keep their complete messages in either reply mode.
- For a direct GLB rebuild, [compare source and texture hashes](generation.md#verify-the-inputs-to-a-build) in the two manifests. Read `source_sha256` and `external_images` together. The latter is absent when no external textures were used. Compare `studio_key` to see whether the generated packet changed.

Run `cargo build --release --locked --bin brc --example brc_host` and then `python scripts/test_agent.py target/release/brc.exe target/release/examples/brc_host.dll` on Windows to check both transports.

### Plan GLB exports

When `capabilities.direct_glb_decode_plan` is true, send the [profile batch](generation.md#paired-static-glb-profiles) in a request with `check: true`. For each entry in `batch.direct_glbs`, the returned `jobs[i].decode_job` gives the zero-based index of the job that will decode its source. Indexing includes any Blender profiles at the start of the response. For four variants of one file expect `[0, 0, 0, 0]`, or `[2, 2, 2, 2]` after two Blender profiles. A preflight reads metadata and checks paths without decoding geometry.

Keep variants together in matching pairs and use identical path spelling. A pair with different paths breaks sharing. An unmatched last job can join the preceding matching pair. Plain export arrays and scene verdicts have separate scheduling rules and omit this field. Use fresh output names for each export.

### Score selected scene views in memory

When `capabilities.scene_views.verdict_only` is true, compare native imports or replay stages directly with local PNG references. Send this example after a full `metal-full` export from the [generation guide](generation.md#static-glb). It checks that a rebuild reproduces those previews. To check a new importer or visual change, substitute independently generated references.

```jsonl
{"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"relightable":true,"verdict_only":true,"brief":true,"scene_views":{"unlit":"runs/metal-full/model/unlit.png","1":"runs/metal-full/model/1.png","lod1":"runs/metal-full/model/lod1.png"}}
```

Use the preview filename without `.png` for each key. `unlit` selects base color at the first pose. `1`, `2`, and later numbers select the lit preview by **one-based sample position**. For a sequence sampled at frames 1 and 25, key `2` selects frame 25. `lod1` through `lod4` select successively coarser lit previews of the first pose when those levels exist. The mobile profile only has the finest level.

- Use `direct_glb`, `direct_blend` or an existing `.brcstage`. Map 1–64 distinct keys to opaque 256×256 reference PNGs per job. Omit `reference`, `module_only`, `preview_only` and `snapshot_samples`. A `check` validates selectors, options, paths and images. Pose availability for a stage is checked at execution.
- A plain `batch` array may mix these scene routes. Give each job a unique name and its own `scene_views`. Set `verdict_only` on the outer request. Names can already exist on disk. Keep inputs stable throughout a request. No run directories, intermediate files or packages are written.
- Put desktop and mobile GLB jobs next to each other with exactly the same input path. Each such pair shares one source decode. The compiler builds each atlas separately and drops the source after the pair. Every new request reads the inputs again.
- Read `views[key].metrics`, `passed` and `rgb_sha256` for each selected preview. The digest covers decoded row-major RGB8. Every view must meet IoU ≥ 0.95 and foreground color error ≤ 0.06. A miss returns exit 1. Inspect `regions` on the failed view for the largest errors and available object, material and triangle attribution. A compact reply keeps the worst region. Use the full reply for source hashes, frame numbers, reference paths and complete issues.
- `fail_fast` finishes all selected views of the first failing job and leaves later jobs unread. `first_failure` is a zero-based job index. On exit 2, `recover` includes the completed compact verdicts and failure location in `progress`. Neither option applies during preflight.

These are fixed-camera CPU diagnostics. Lit previews use the compiler's fixed shading model. They cannot certify dynamic lamps, live physics, temporal continuity, package validity or Studio performance.

Run `python scripts/test_scene_views.py target/release/brc.exe target/release/examples/brc_host.dll` with the public surface fixtures. Append a direct-compatible `rig.blend` path to exercise a mixed batch. The test compares CLI, worker and embedded scores to independently decoded full exports, including a changed second pose.

### Block oversized game modules

When capabilities include `resource_limits:true`, put [module limits](generation.md#enforce-module-limits) on each scene job that needs them. Use `module_only:true` on those jobs. A check echoes the policy without measuring or reserving output. Send the second line to build.

```jsonl
{"check":true,"batch":[{"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"mobile":true,"module_only":true,"name":"metal-limit","resource_limits":{"mesh_parts":12,"packet_bytes":2097152}}]}
{"brief":true,"batch":[{"input":".local/surfaces/CompareMetallic.glb","direct_glb":true,"mobile":true,"module_only":true,"name":"metal-limit","resource_limits":{"mesh_parts":12,"packet_bytes":2097152}}]}
```

For exit 1, check `jobs[i].resources.violations` and compare the named fields in `actual` and `limits` before retrying with a fresh name. The batch completes other jobs and includes `resource_passed` when any job has a policy. Single conversions use `resources.passed`. Both full and brief replies preserve these decisions. Keep checking visual `gate_passed` independently. Only use a module when the reply includes its path.

With the public GLBs installed, run `python scripts/test_resources.py target/release/brc.exe target/release/examples/brc_host.dll` to check CLI, worker and embedded parity.

### Reproduce the worker measurements

Run `python scripts/bench_agent.py target/release/brc.exe --scene-views --repeat 6` with Pillow and the three public surface GLBs installed. The harness freezes six unlit references in a temporary directory, then alternates full exports with full and compact verdicts on the same worker. It checks every RGB digest and score and reports elapsed time, response bytes, JSON consumption time and output bytes. The full route also produces packages. These self-comparisons detect drift. For cross-import accuracy use `python scripts/test_glb_materials.py target/release/brc.exe --public` with the library and complex assets installed.

Use `python scripts/bench_agent.py target/release/brc.exe --resources --repeat 9` with the public GLBs to compare six ordinary module builds with six accepted and six deliberately rejected builds. This uses brief replies and the default desktop and mobile atlas sizes. It checks each packet size against the ordinary export, verifies successful module payload hashes and checks that rejected modules were withheld. Compare rejection time separately from successful generation.

Run `python scripts/bench_agent.py target/release/brc.exe --snapshots --repeat 7` with the tracked fixtures to compare 12 individual requests with a single batch sent by file, inline or inline with compact replies. All four modes run the same binary and verify all pose artifacts.

Use `--verdicts` in place of `--snapshots` to compare scored previews, verdicts and compact verdicts across the same 12 JSON poses. This measures a ready worker from request construction through reply parsing. It reports response bytes, created file bytes and a separate Python decode measurement. Verification and temporary output removal happen outside the timer.

With the [public GLBs](generation.md#static-glb) installed, run `python scripts/bench_agent.py target/release/brc.exe --repeat 9` from the checkout. The script runs eight small module builds per request and alternates the order of file, inline and inline brief requests. It compares all artifacts and stable manifest fields, prints raw samples and medians as JSON, and removes its temporary runs. Redirect stdout to save the measurements.

The worker is already running. Wall time includes request encoding, any request file write, compilation and response decoding. Reply bytes exclude the line ending. The separate decode measurement repeats parsing and reading gates and review keys from the captured reply. Only the decode measurement replays data.

## Run a score check with two output files

When iterating on a compiler change, use `scores_only` to skip place and image files. Check `capabilities.scores_only` on the worker first. The embedded host does not run benchmark suites.

```jsonl
{"only":"sneaker","scores_only":true,"brief":true,"against":"baselines/preview.json","name":"shoe-scores"}
{"all":true,"scores_only":true,"against":"baselines/preview.json","name":"all-scores"}
```

The CLI accepts `brc --only sneaker --scores-only --against baselines/preview.json` or `pwsh -File scripts/check.ps1 -Only sneaker -ScoresOnly`. The wrapper uses the pinned preview baseline by default.

Each check compiles fresh packets, hashes the complete serialized bytes and scores every selected frame, including motion. With `captures`, it reads existing Studio screenshots by packet digest and scores those instead. The compiler bypasses the artifact cache. It writes only `scores.json` and `report.json`. These files retain per-frame hashes, scores and pass/fail results. The reply carries `scores_only:true` even with `brief`. Exit 1 still indicates a measured miss or regression. Use `fail_fast` to stop after the first failing case.

Use the failed case ID with a fresh name and omit `scores_only` to generate comparison images, a review page and full evidence. Keep the same backend and baseline. A scores-only run cannot supply a place for capture or replace the screenshots required for Studio validation.

The compiler checks selected case IDs, frame order, sample counts, baseline backend and frame coverage before claiming a run name. An unsharded full run requires exact baseline membership even with fail-fast. Actual fixture hashes and capture validity are checked as each frame loads. An error at this stage can leave a partial run directory.

## Recheck specific frames

Use `focus` for one or more exact case IDs or sampled frames. Check `capabilities.focus` first. The same selection works through a worker, the CLI or the PowerShell wrapper.

```jsonl
{"focus":["burst/18","sneaker/4"],"scores_only":true,"brief":true,"against":"baselines/preview.json","name":"focus-test"}
```

```powershell
brc --focus burst/18 --focus sneaker/4 --scores-only --against baselines/preview.json
./scripts/check.ps1 -Focus burst/18,sneaker/4 -ScoresOnly
```

- A case ID like `drape` selects all its samples. Use the exact frame number in decimal, including `0` for a sampled frame zero. Families, missing samples, duplicates and overlapping selections are rejected. Keep `all` and `only` separate from `focus`.
- The compiler processes cases and frames in catalog order. It applies sharding to the selected cases. Fail-fast stops after the first failing case. Focused runs bypass the cache and default to one case at a time. Use `jobs` to trade memory for concurrency on CPU previews.
- The gate covers the requested frames only. For motion, the compiler also evaluates each missing immediate predecessor in the original sequence. For example, `burst/18` needs frame 12. The report counts those extra samples in `context_frames`. Their fixture and packet hashes appear under `context` in `scores.json`. Only scored frames can serve as regression targets. Baseline comparisons verify the predecessor and its fixture as well.
- If a focused case fails, inspect `first_mismatch` for its target, actual metrics, baseline and limits, including in a brief reply. Rerun with a fresh name and omit `scores_only` to see images. The place and images contain only scored targets. For Studio, capture the whole case or a selection containing every required predecessor first. A missing or blank predecessor blocks scoring.
- Finish with the full suite before accepting a change. A successful focused run makes no claim about skipped frames.

For a long list spread across many cases, use `jobs` if memory allows. For example, `{"focus":["burst/6","rig_run/15","sneaker/4"],"jobs":3,"scores_only":true,"brief":true}` runs up to three cases at once. The default keeps memory low, but a large list processed serially can take longer than a parallel full-suite check. For a release decision use `all` regardless. Studio scoring and fail-fast checks always process one case at a time.

Run `python scripts/test_focus.py target/release/brc.exe` to exercise selection, motion, packaging and recovery.

## Choose a job

For a sequence of evaluated mesh files, use an [evaluated snapshot batch](generation.md#evaluated-mesh-snapshots) to submit multiple poses in one call. Older hosts without `evaluated_json` in `batch_inputs` accept individual requests.

When the host advertises `snapshot_sequence`, [submit numbered poses](generation.md#submit-an-evaluated-sequence) with one directory and frame list. With `snapshot_recovery`, send `recover:true` on a batch build to identify completed outputs and the failed job without scanning the run directories.

- Run `brc --list` to discover case IDs, families, smoke membership and frame numbers. Run from the repository root for benchmark jobs.
- Run `brc --input <scene.json> [--albedo <image.png>] --name <run>` to convert a single evaluated snapshot. Supply the albedo explicitly for UV meshes. Hosts advertising `brcmesh.version == 1` also accept [binary snapshots](brcmesh.md) on the same endpoint. Read `brcmesh.max_bytes` before sending large files.
- For [direct import](scenes.md), send a .blend, .glb or .gltf path from the repo root. Set BLENDER to a Blender 4.5 executable. Inspect `issues` before using the bundle. A null gate means no reference was supplied.
- Read `direct_glb_materials` in the capabilities reply before sending occlusion or emission through `direct_glb`. The [atlas options](generation.md#occlusion-and-emission) describe how the color and mask are combined. Set `blender_atlas` on an individual direct GLB job only when matching the Blender bridge's nearest sampling and omitted occlusion. Inspect the full manifest for channel names and the compact reply for issue counts.
- For [dynamic lighting](relighting.md), add `"relightable":true` or `"mobile":true`. Check `profile`, `lamps`, `texture_rgba_bytes`, `triangles` and `packet_bytes`. Run the paired Studio sweep and client probe as separate gates.
- Use `brc --worker` for repeated conversions and scored checks. Write one JSON object per line to stdin. Each response is one line of JSON on stdout. Close stdin to stop. The worker rereads the manifest, inputs and baseline per job. It never uses the preview artifact cache. It retains its process and lighting thread pool. Use one process per independent workspace.

Example input lines for the worker follow. Each name must be new.

```jsonl
{"list":true}
{"input":"path/to/lantern.glb","direct_glb":true,"relightable":true,"name":"lamp-native"}
{"input":"path/to/lantern.glb","direct_glb":true,"relightable":true,"blender_atlas":true,"conservative_lods":true,"name":"lamp-compare"}
{"input":"path/to/scene.blend","frames":"1:24:2","atlas_size":512,"budget":18000,"lods":3,"name":"scene-import"}
{"input":"path/to/lit.blend","bake_lighting":true,"atlas_size":512,"name":"static-light"}
{"input":"path/to/fabric.blend","native_materials_only":true,"frames":"1:37:3","name":"native-fabric"}
{"input":"fixtures/sneaker/1.json","albedo":"fixtures/sneaker/albedo.png","name":"shoe-export"}
{"only":"leather","against":"baselines/preview.json","name":"sofa-check"}
{"only":"complex","fail_fast":true,"against":"baselines/preview.json","name":"family-check"}
{"all":true,"shard":"2/3","jobs":2,"against":"baselines/preview.json","name":"batch-2"}
{"all":true,"against":"baselines/preview.json","name":"full-check"}
```

A response contains `exit` and either `result` or `error`. Exit 0 means success, 1 means measured quality failure or regression and 2 means invalid input or missing evidence. Read each response before submitting dependent work. Process exit is separate from individual job status. Unknown keys fail. Use `against` for regression checks. Omitting it requests absolute quality only.

By default a standalone snapshot conversion writes `runs/<name>/model/1.json`, `model/1.png`, `Benchmark.rbxlx` and `manifest.json`. The manifest includes the source hash, mesh costs, evidence path and Studio key. Full snapshot exports report `scored=false`. A successful conversion makes no claim about Studio appearance, resource limits or support for the original material graph.

For a scored job inspect `result.backend`, `gate_passed`, `baseline_gate`, `reused`, `completed`, `selected` and each case's `first_failure` and `regressions`. Compare the first failed frame with adjacent frames in the evidence directory. Keep the case, family and full gates separate. An invalid job can leave partial files, so retry under a new name. See [the review workflow](workflow.md) and [Studio validation](studio.md).

## Embed the compiler in a local agent

A long-running Rust tool can depend on the `brc` crate by path and own a `Compiler`. This avoids starting a worker process for the first request. Create one compiler per agent and keep its working directory fixed. Calls are synchronous. Each compiler has its own pool of up to eight threads. Only use trusted inputs because a crash or a blocked call also affects the host.

```rust
let mut compiler = brc::Compiler::new()?;
let reply = compiler.request(r#"{"batch":"jobs.json"}"#);
println!("{reply}");
```

The API accepts the same `input`, `batch` and `list` requests and returns the JSON worker response including `exit`. It reads sources again on every call. Use new output names and check `exit` even if an earlier job succeeded. Use the CLI worker for benchmark suites, persistent Blender sessions, cancellation by process termination or isolation from host failures.

An optional C bridge for trusted desktop agents is in [brc_host.rs](../examples/brc_host.rs). On Windows, build and test it from this checkout with

```powershell
cargo build --locked --release --bin brc --example brc_host
python scripts/test_host.py target/release/brc.exe target/release/examples/brc_host.dll
```

The [Python test](../scripts/test_host.py) shows the ctypes signatures and response ownership. Load the bridge once and keep it loaded until process exit. Never unload it or fork the host after initialization. The bridge serializes calls to one compiler. Pass a NUL-terminated UTF-8 request and free each non-null response exactly once with `brc_free`. A null result indicates a bridge failure. Do not retry a partially written job under the same name.

## Scene development loop

For static opaque turntables, set `"fit_studio_lighting":true` and check for `light_probes: 32` and `studio_light_fit`. The fitted packet requires the [neutral lighting profile](advanced.md#calibrated-studio-fitting). Inspect `angles.json` for actual Studio color. The unlit preview shows only the base layer. A fitted result cannot certify a native material or relighting.

Use `native_materials_only` to reject known shader losses. Report the reason on exit 2. Check `material_blockers` in permissive results. Check `moving_colliders` and `self_collision_parts` before testing playback. See [contact and material probes](contacts.md) for positive and negative controls.

For the [advanced checks](advanced.md), inspect `mesh_colliders` and `simplified_pbr`. Run the paired controls before using solver timings. For a lit mismatch, run `python scripts/angles.py build <fresh-name> <model>`, collect all three angles and run `python scripts/angles.py score <fresh-name> --gate`. Start with the first entry in `angles.json` under `failures`. Keep lighting differences separate from geometry failures.

For direct imports inspect `skinned_parts`, `cloth_parts`, `colliders`, `game_module` and `issues`. A `sampled_rig` issue reports the fallback reason. Treat `approximate_lobe`, `flattened_mix` and `static_combined` as fidelity tradeoffs. See [runtime checks](runtime.md) for native pose and physics tests.

1. Run `python scripts/test_scene.py target/release/brc.exe`. The negative control changes the expected colors and must return exit 1 with the same packet digest.
2. Use the development split in [the scene guide](scenes.md). Re-run just the failing stage for Rust changes. Re-extract from source for importer changes. Review the first mismatch and its highest-error region. Recheck all development cases.
3. Keep private evaluation under coordinator control. Give agents aggregate outcomes and independent reproductions. Preserve previous evidence when changing an oracle. Recheck pinned preview and Studio regression gates separately.
4. Require a fresh managed Studio check for changed player behavior, including a seek between samples. Record unsupported features and the selected level.
