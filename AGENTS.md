# BRC · Blender to Roblox

BRC turns trusted Blender scenes and GLBs into Roblox modules or static GLBs under explicit resource limits. Protect those limits and preserve evidence when a model fails. Keep this file as the single checkout guide. Put user instructions in the [documentation index](docs/README.md) and contributor setup in [CONTRIBUTING.md](CONTRIBUTING.md).

## Deliver a mobile asset

If BRC MCP is connected, search its tool catalog for the task before opening a shell. Use `brc_handoff` for approved file hashes (`manifest`, optional `verdicts_out` or `search` and `stage`), `brc_pack_diff` for a revision (`input` and `against`) and `brc_timeline` for Blender frame timing (`input`). The CLI equivalents below also work offline.

Run BRC from the asset project with trusted inputs. Honor the user's caps and local `brc.json`. List available budgets with `brc profiles --json` or `brc_profiles`. Use the native operations below before writing verification loops or Blender probes. See the [documentation index](docs/README.md) for installation, budgets and runtime examples.

| Request | Action |
|---|---|
| Fit a static GLB or saved Blender frame | `brc optimize prop.glb --json` prefers a GLB. Report `result.format_reason` when it falls back to a module. |
| Fit under explicit mobile limits | `brc optimize prop.glb --target roblox-mobile --json` prefers GLB. Pin `--format module` for module preview or `--format glb` for a required native import. |
| Select detail when no mobile cap was requested | `brc optimize prop.glb --target roblox-auto --json` checks increasing [triangle ceilings](docs/project.md#choose-detail) up to 16,000, bounded by the project standard |
| Import one opaque prop without a runtime script | Add [`--format glb`](docs/fit-glb.md#export-a-static-glb). Verify `result.selected.glb` using `--sha256` with `selected.glb_sha256`. |
| Preview locally without uploads | Use `--format module` and [`brc preview "PATH" --json`](docs/runtime.md#preview-a-module) on the selected module. Skip Studio’s 3D Importer. It can create cloud assets even with **Upload to Roblox** unchecked. |
| Prepare a [folder of props](docs/project.md#deliver-a-folder-for-studio) | `brc optimize DIR --out Import1 --json` chooses per prop. Check `result.status` and run `brc handoff Import1/handoff.json --json`. |
| Named project budget | Replace the target with `--profile NAME` |
| Explicit limits | Use [fit](docs/fit-glb.md) with the actual triangle, part, decoded texture and packet caps |
| Quick draft | Add `--fast` only when an unchecked draft is wanted. Keep every cap. |
| Check file hashes or save a verdict per SKU | [`brc_handoff`](docs/automation.md#verify-a-manifest) or `brc handoff MANIFEST --verdicts-out REPORT.json --json`. Omit the output for read-only checks. Exit 1 still includes verdicts. |
| Recover GLBs or modules by SHA-256 | `brc handoff MANIFEST --search DIR --stage DEST --json` verifies copies. Repeat `--search` for allowed roots. Use `--exclude SKU` or `--revoke SHA256` for restrictions. |
| Revise placements, LOD or scene limits | Keep both specs. Build with [`brc pack NEW --against OLD --json`](docs/pack.md) to check the diff. For comparison only, add `--plan` or call `brc_pack_diff`. |
| Motion or effects | Read `brc_timeline` or `brc timeline FILE.blend --json`. [Export](docs/scenes.md) with `brc --input FILE.blend --frames START:END:STEP --name RUN --json`. Native FPS is automatic. Use step 1 for every frame or [snapshots](docs/brcmesh.md) to compare frames |

Check `brc --capabilities --json` for supported options. Add `--plan` before building to check the resolved limits without writing files. For repeated requests use [JSON Lines or MCP](docs/agents.md). Use `--brief` in loops.

- **Exit 0** · For a build, verify `result.selected.module` or `result.selected.glb` with `brc verify PATH --json`. Report the file, actual costs against limits, warnings and what was checked. Read `selected.decisions`. A plan has no module and a null score means unmeasured.
- **Exit 1** · Report the failed check and measured cost. Keep the limits and scoring mode. Never deliver a rejected fit.
- **Exit 2** · Preserve the diagnostic and fix the input or invocation. Never infer success from partial files or directory timestamps.

For review builds, stage every selected module that passes the requested gates and verification. Report advisories alongside it so reviewers know what to inspect. Withhold a module if a requested check fails, required evidence is missing, or you observe a defect. Review builds do not establish release approval. Before reporting a handoff, check the destination and name what you copied or withheld. Distinguish delivery folders from Git staging.

## Review quality

The default screen checks one CPU view. Fast drafts skip it. For sign-off use the [independent search](docs/quality-search.md) on static GLBs. Retain all trials and report the failed view if none pass.

Compare source and module at native size with matching cameras, lighting, background and exposure. Check a rear or underside view. Zoom in on labels, wires, holes and seams. Check glass on light and dark backgrounds. Record visible defects even on passing frames, with input hash, command, module and region.

Blender reconstructions show the decoded module. Only Studio captures demonstrate Roblox rendering. Decoded map bytes exclude device overhead. If static mesh allocation fails, test `freezeStatic = true` and report the mode. Distinguish Studio, emulator and physical client results.

## Change the compiler

Stay inside this repository and keep all scratch files in the workspace. Leave adjacent games, templates and live sessions alone. Do not publish Roblox experiences or upload assets.

1. Record the branch, base SHA, working changes, failing frame and hypothesis. Use a release build. Reproduce one failure with the [preview guide](docs/preview-benchmarks.md). For target work follow [Studio capture](docs/studio.md).
2. Inspect the first miss, neighbors and worst metric in `index.html`. Check extraction, camera, edge sampling, capture and scoring before changing a general rule. Bound resource costs. Never choose output from reference pixels, scores, case names or frame IDs.
3. Repeat with `--against runs/<before>/scores.json`, then check the family, smoke and full suite against the pinned baseline. Run [local checks](CONTRIBUTING.md#local-checks), including Rust formatting, release tests and Clippy with warnings denied.
4. Report revisions, commands, backend, timings, misses, worst frame, scores, artifacts, tradeoffs and untested behavior. The coordinator queues Studio validation for changed families, using separate learning and validation cases when available.

### Keep evidence comparable

- Reject regressions even when averages improve. Keep absolute limits. Never hide failures, drop cases or overwrite fixtures. Review metric, camera and reference changes separately. Only the coordinator advances baselines after full tests, per-frame review and Studio evidence.
- Missing packets, failed renders, wrong viewports and blank references invalidate a comparison. Start a fresh run, keep raw captures and never substitute CPU predictions or save a benchmark scene into a game.
- Fix simulation inputs and camera while tuning. Sampled poses cannot establish solver behavior, continuous motion, native effects or runtime performance.
- Record asset provenance, redistribution permission, digest and extraction recipe. Keep downloads out of Git by default. Disable Blender auto-execution. Stage and inspect rebuilt references. For Cycles call `configure(scene)` from `blender/cycles_device.py` after reset or load. Keep HIP enabled on the Radeon RX 6700 XT.

## Workspace hygiene

- Return findings in the conversation. Do not leave scratch Markdown, plans or recovery notes unless requested. Update existing guides for lasting instructions.
- Keep worktrees outside the repository. Never put clones, worktrees or full checkout backups under `runs/` or `.local/`. Use Git for tracked history.
- Use temporary directories for disposable tests and intermediates. Reuse verified asset caches. Keep independent copies when a test requires isolation.
- Clean up your own scratch outputs and retire your finished worktrees after preserving changes and checking for active tasks, untracked files and ignored data. Keep required evidence, failed captures and unique inputs.
- After artifact-heavy work, report retained paths, sizes and purpose. Moving files to another folder on the same drive does not reclaim space.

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

## Parallel work

- Check `git rev-parse --show-toplevel` and `git status -sb`. On local `main`, use `t3_worktree_handoff` to move to an external worktree before editing unless the user directs otherwise. Preserve existing changes. Never reset automatically or nest worktrees.
- Delegate only when authorized. Check capabilities and placement before `delegate_task`. Give each editor a separate T3 worktree from the same local commit (`isolation: "worktree"`). If unavailable, report the blocker. Never create child checkouts manually or delegate recursively.
- Use one owner per file. Keep `target/` and `runs/` per checkout.
- Designate one [Studio operator](docs/studio-owner.md) per batch. Only that thread uses the shared session harness and its existing connector. Everyone else works offline or [queues work](docs/workflow.md), with no Studio tools, even for metadata. Stop only the exact disposable RunId in cleanup. Leave host-managed MCP processes and personal editors alone.

### Pull requests

- When the user requests a fix or implementation, run the relevant checks, stage and commit only the task changes, push the task branch and open a PR without asking again. Update the task's existing open PR instead of creating a duplicate. Return the PR link or, if blocked, the branch, HEAD SHA and reason.
- Honor local-only, no-push and no-PR instructions. Requests for advice or read-only audits do not authorize changes. For delegated work, leave the PR to the parent unless it assigns you that responsibility.
- Authors hand ready PRs to the review workflow automatically after opening or updating them. “Pass it on” requests the same handoff for the current PR. Ask which PR only if ambiguous. Respect drafts and explicit holds. Keep the PR linked and continue other work on a separate branch without waiting for review.
- In T3, if the local BRC helper is installed, run `node "$HOME/.t3/workflows/brc/pass.mjs" PR_NUMBER THREAD_ID "Checks and remaining concerns"` from the clean, pushed branch. Use `currentThreadId` from `t3_thread_list`. Omit secrets. Report submission errors. Never launch a duplicate reviewer or hand off a reviewer's own repair.
- Only the assigned reviewer may merge after verification. Releases and repository visibility changes require separate authorization.

### Communication between agents

- Message, steer or restart a thread only when explicitly requested or necessary for the assignment. Spawning or monitoring permits necessary coordination only.
- Put findings, paths, tests and suggestions in the final result. T3 delivers it automatically. Skip routine updates and duplicate messages.
- For a blocker, check the brief first. Prefer a dedicated parent-question tool if available. A parent can use `t3_pending_request` to list, read or respond to pending child questions. It cannot create questions or approve permissions.
- Otherwise ask the parent one concise question via `t3_thread_send` or native parent messaging. Never prompt the user just to reach the parent. Continue independent work. Interrupt only to prevent a real problem such as conflicting edits or data loss.
