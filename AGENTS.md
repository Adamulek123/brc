# Blender to Roblox compiler

## Convert an asset

For a user asset, start with [the short agent guide](docs/quickstart.md). Ask for missing game budgets only if the project does not define them. Use `brc --capabilities --json`, then `brc fit INPUT --triangles T --texture-bytes B --packet-bytes P --plan --json`. Remove `--plan` to build. Use `--brief` in loops. Report actual costs, visual status, material warnings and only the selected module. An empty selection calls for [diagnosis](docs/fit-glb.md), never silent relaxation. The default comparison checks one CPU view against the compiler's own higher-detail output.

Use [the request and effect guide](docs/agents.md) for JSON, MCP, animated inputs and evidence limits. Use the [mobile benchmark](docs/mobile-benchmark.md) for budget work and the pinned fixture suite below for visual regressions. Run one of these before a large benchmark. Keep output under a fresh writable work directory and prefer `--scores-only` for repeated checks.

## Develop the compiler

This is a standalone Rust tool and benchmark. Work in this Git repository. The adjacent games, assets, running game sessions and template are unrelated. Keep checkouts, evidence and temporary files under C:/rouglike. No publishing or asset uploads.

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

Use one owner per file and one Studio operator. See docs/workflow.md for the queue. Do not start delegates without authorization. When authorized, use T3 Code delegate_task for durable tasks. Check capabilities and supported worktree placement first. Use a worktree only if the orchestrator guarantees a path under C:/rouglike, preferably .worktrees/blender-roblox-compiler/<branch>. Otherwise use disjoint scoped shared work if safe, or report the limitation. Never create a child's checkout through a shell or its prompt. Use the same committed local base. No nested delegation. Keep target/ and runs/ local to each checkout.

## Communication between agents

- Work quietly by default. Only message, steer or restart another thread when the user explicitly requests that coordination or the assigned work genuinely requires it. Permission to spawn or monitor agents covers the necessary assignment and tracking. It does not invite routine steering.
- A delegated agent should put progress, file locations, findings, test results and optional suggestions in its final result. T3 delivers completion automatically. Do not send duplicate completion messages, status updates or unsolicited instructions to the parent or siblings.
- For a blocking decision, first check the brief and available context. Prefer a dedicated parent-question tool if one is exposed. For a question already pending in a child, the parent can use `t3_pending_request` with `list`, `read` and `respond` on that child thread. This tool cannot create questions or approve permissions. Do not prompt the user just to reach the parent.
- If no parent-question channel is available, send one concise question to the parent via `t3_thread_send` or the native parent messaging tool. Include the blocker and the decision needed. Continue independent work. Reserve interruptions for situations where waiting would cause a real problem, such as conflicting edits or data loss.

## Blender rendering
For Cycles renders, call configure(scene) from blender/cycles_device.py after resetting or loading the scene. Factory startup bypasses saved preferences. Keep HIP enabled on the Radeon RX 6700 XT and avoid forcing CPU in individual scripts.
