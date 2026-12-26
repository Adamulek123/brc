# BRC · Blender to Roblox

Start with the user's deliverable. A model that fits a byte budget can still lose the lettering on a plate, the teeth on a gear or the color of a glass shade.

## Choose a path

| Task | Start here | Check before handing off |
|---|---|---|
| Fit a static GLB or trusted Blender prop for mobile | [Quick start](docs/quickstart.md) · [Agent skill](skills/brc/SKILL.md) | Selected module, measured costs, warnings and visual review |
| Hit specific triangle, part or memory caps | [Fit](docs/fit-glb.md) · [Project policy](docs/project.md) | Actual counts at the requested limits, including package bytes |
| Automate repeated jobs | [JSON Lines and MCP](docs/agents.md) | Exit code, nullable gates and per-job failures |
| Keep animation, cloth or effects | [Scene export](docs/scenes.md) · [Snapshots](docs/brcmesh.md) | Inspect motion between samples and identify baked fallbacks |
| Investigate visual defects | [Edge cases](docs/edge-sources.md) · [Independent verification](docs/verify-asset.md) | Same view at full resolution, then a second angle and independent lighting |
| Decide whether a detailed GLB can ship | [Independent quality search](docs/quality-search.md) | Keep all trials. If none pass, report the failed view and do not recommend a module. |
| Change the compiler | [Benchmark](docs/mobile-benchmark.md) · [Studio](docs/studio.md) | Reproduce one failure before running the family and suite |

## First mobile fit

Run from a writable project directory. Check for an existing `brc.json` before choosing budgets. For a standard mobile request without explicit limits, the target uses that policy or the built-in profile. Use `fit` for caller-specified limits.

```sh
brc --capabilities --json
brc optimize prop.glb --target roblox-mobile --plan --json
brc optimize prop.glb --target roblox-mobile --json
```

- **Exit 0** · Inspect `result.selected.module`, actual costs and warnings. Verify the selected module with `brc verify PATH --json`. A successful plan has no module.
- **Exit 1** · Report the missed gate and measured cost. Keep the requested limits. Never pass off a rejected candidate as the deliverable.
- **Exit 2** · Fix the invocation, input or dependency. Preserve the error. A missing measurement is unknown.

Use `--brief` in loops. Report the selected module, budget versus actual, checks performed and remaining risks. Never pick an output by directory timestamp.

Read `selected.decisions` for review warnings. For standard GLB budgets use `optimize` or MCP `brc_optimize`. The compiler handles coverage, adaptive detail allocation and eligible normal transfer. With explicit caps on `fit`, add `--adaptive --coverage-control` when needed. For a release decision from the checkout, run `python scripts/quality_fit.py target/release/brc prop.glb .local/quality/new-run`. Set `BLENDER` to Blender 4.5 or pass `--blender PATH`. The search independently scores standard, adaptive and normal-transfer candidates. The fast fit alone is insufficient to claim visual parity.

## Inspect before claiming fidelity

Inspect [local detail](docs/detail-scoring.md) for labels, cutouts and engraving even when the global score passes.

For static scenery, test `freezeStatic = true` in the [runtime](docs/runtime.md) if editable mesh allocations fail. Report which mode ran. Use the [phone probe](docs/phone-probe.md) to distinguish Studio, emulator and operator-reported physical client measurements. Never publish a probe or upload assets without explicit authorization.

1. Read the source and module images side by side at native size. Use the same camera, lights, exposure and background. Include a second view showing the rear or underside.
2. Zoom into the smallest meaningful detail. Look at plate edges, screws, seam streaks, labels, holes, wires, reflections and glass. Check a transparent asset against light and dark backgrounds. Record a precise region and describe any defect even on a passing frame.
3. Identify the evidence. The internal fit compares one CPU view against a compiler control. A Cycles reconstruction tests a decoded module. Only Studio captures demonstrate Roblox rendering. Decoded map bytes exclude device overhead.
4. For a visible failure, retain the input digest, exact command, module, view and a short reproduction. Separate representation loss, simplification, texture filtering and renderer errors. Keep the original result visible when correcting the evaluator.

## Develop the compiler

This is a standalone Rust tool and benchmark. Work in this Git repository. The adjacent games, assets, running game sessions and template are unrelated. Keep checkouts, evidence and temporary files within the workspace. No publishing or asset uploads.

## Agent tools

In a trusted checkout with a persistent Node 20+ REPL, initialize once at the repository root on the first inspection. Use the resulting tools by default for repeated calls. Skip this setup when the REPL is unavailable.

```js
var brc = (await import((await import("node:url")).pathToFileURL("scripts/agent.mjs").href)).default
console.log(Object.keys(brc))
```

- Read UTF-8 source up to 2 MiB with `brc.lines(file, first, last)` (one-based, inclusive). Use `brc.files(folder, suffix)`, `brc.fingerprint(file)` and `brc.statusChanges(before, after)` for repeated evidence checks.
- Use available helpers for the current checkout. Prefer `await brc.searchSource("src", /pattern/)`, `await brc.logMatches(file, /error/i)` and `await brc.at(fullCommit, file, first, last)`. Use the usual commands for missing helpers or unsupported scopes.
- For repeated JSON requests to the default release binary use `await brc.request(job)` when available. Send one at a time and inspect every exit. Keep standalone verification separate.
- Run `await brc.close()` after a worker or Git reader failure and before rebuilding, switching checkouts or ending the session. The next request or revision read starts a fresh process. Use a fresh REPL after switching checkouts.
- For other long commands, prefer `var job = brc.run(file, args)` when available. Do independent work, use `job.status()` for progress, then check `await job.done` and the log. Avoid repeated blocking polls.
- If available, start local validation with `var checks = await brc.checks()`. Review the diff while it runs, keeping inputs stable. Read `checks.status()` as needed and inspect `await checks.done` before sign-off. Only a passed result counts.

## One iteration

1. Read README.md and docs/studio.md for target work. Record the branch, base SHA, git status, case, failing frame and one hypothesis. Use the release binary. Run `pwsh -File scripts/check.ps1 -Only burst -Quality -FailFast` with your own case. Exit 1 means a measured miss. Exit 2 means invalid evidence or invocation.
2. Open the reported index.html. Inspect the first bad frame, adjacent samples and the worst metric. Distinguish extraction, conversion, camera, edge sampling, capture and scoring defects. A preview is a prediction. Only Studio captures count as Roblox evidence.
3. Change one general rule in the assigned module. The compiler gets source geometry, camera, material inputs and lights. Do not read reference pixels, scores, case names or frame IDs to choose output. Keep resource costs bounded. Never save a benchmark scene as part of a game.
4. Repeat the same case. Compare against the unmodified base run with `--against runs/<before>/scores.json`. Then check the family, smoke and all cases against the pinned baseline. Reject regressions even when the average improves. Record any deliberate tradeoff for review. Run cargo fmt --check, cargo test --release --locked and cargo clippy --release --all-targets --locked -- -D warnings.
5. The coordinator queues Studio validation for changed families, both a learning case and a separate validation case when available. Run all cases before advancing baselines. Include base and candidate SHAs, commands, actual backend, timings, failures, worst frame, scores and artifact paths. State what is untested.

## Fair comparisons

- Never loosen limits, mask errors, drop cases or overwrite fixtures to make a conversion change pass. Keep metric, camera and golden-image changes separate for review. Only the coordinator promotes baselines after checking per-frame deltas and actual Studio evidence. Regression checks also require every selected frame to pass the absolute limits.
- A capture missing its matching packet, a failed render, a wrong viewport or a blank reference blocks comparison. Never substitute the CPU result. Use a fresh run and keep the original capture bytes.
- Keep the simulation source and camera fixed while tuning. A sequence of evaluated poses tests sampled playback. It cannot prove a cloth solver, continuous animation, runtime performance or native emitter behavior. Check those separately.
- Add assets only with provenance, permission for redistribution, a pinned digest and a reproducible extraction recipe. Keep external downloads out of Git by default. Disable auto-execution in Blender. Stage rebuilt references and inspect changes before accepting them.

## Parallel work

Use one owner per file and one Studio operator. See docs/workflow.md for the queue. Do not start delegates without authorization. When authorized, use T3 Code delegate_task for durable tasks. Check capabilities and supported worktree placement first. Use a worktree only if the orchestrator guarantees a path inside the workspace. Otherwise use disjoint scoped shared work if safe, or report the limitation. Never create a child's checkout through a shell or its prompt. Use the same committed local base. No nested delegation. Keep target/ and runs/ local to each checkout.

## Communication between agents

- Work quietly by default. Only message, steer or restart another thread when the user explicitly requests that coordination or the assigned work genuinely requires it. Permission to spawn or monitor agents covers the necessary assignment and tracking. It does not invite routine steering.
- A delegated agent should put progress, file locations, findings, test results and optional suggestions in its final result. T3 delivers completion automatically. Do not send duplicate completion messages, status updates or unsolicited instructions to the parent or siblings.
- For a blocking decision, first check the brief and available context. Prefer a dedicated parent-question tool if one is exposed. For a question already pending in a child, the parent can use `t3_pending_request` with `list`, `read` and `respond` on that child thread. This tool cannot create questions or approve permissions. Do not prompt the user just to reach the parent.
- If no parent-question channel is available, send one concise question to the parent via `t3_thread_send` or the native parent messaging tool. Include the blocker and the decision needed. Continue independent work. Reserve interruptions for situations where waiting would cause a real problem, such as conflicting edits or data loss.

## Blender rendering
For Cycles renders, call configure(scene) from blender/cycles_device.py after resetting or loading the scene. Factory startup bypasses saved preferences. Keep HIP enabled on the Radeon RX 6700 XT and avoid forcing CPU in individual scripts.
