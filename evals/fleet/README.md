# Production agent eval

Five default two-turn tasks exercise a real Windows Codex CLI, local BRC MCP server, release executable and headless Blender. Each task gets a fresh asset project and resumes the same Codex session for its follow-up. Edit the requests in [production.json](production.json). Keep the acceptance criteria in [production_grade.py](production_grade.py) separate from the prompts.

| Task | What the grader checks |
| --- | --- |
| Dispatch | Use MCP, match the named profile's accepted modules, then withdraw builds that exceed a smaller packet cap. Preserve the first run. |
| Motion | Recover a held pose in a two-LOD animation and export the specified samples without losing the full take. |
| QA | Detect a swapped module, recover the reviewed file, bind five images to the source and verified packet, and inspect images. |
| Camp | Match two builds of a repeated layout with collisions, LODs and one revised placement. |
| Vendor | Avoid an early build with an invalid policy, then deliver the approved profile build or the independent quality-search winner at the same limits. |

## Offline checks

From the repository root with Python 3.11 or newer, run the grader tests without credentials, assets or model calls.

```powershell
python -B -m unittest discover -s evals/fleet
```

## Unprompted tool discovery

Use the signed-in Windows CLI from the live run below. From the repository root, run the following with a fresh evidence folder and the path to Blender. Each invocation uses three sequential subscription sessions. Keep private event logs, prompts and outputs out of Git.

```powershell
python -B evals/fleet/discovery.py runs/discovery-01 --model YOUR_MODEL --blender $env:BLENDER
```

The same generated 2,048-triangle relief and 768-triangle ceiling are used throughout. All sessions have the shell, Python and headless Blender available. The first has no BRC server, the second has BRC MCP without a prompt mention and the third explicitly requests BRC. Inspect commands to see which tools actually ran. Live Studio access is disabled. The manual baseline can solve the task without running Blender.

The grader checks the source hash, reparses the delivered GLB, measures five opaque CPU views with the same BRC comparator across arms, and checks four structured claims. Read the answers separately for other claims. `optimizer_called` excludes plans. `exact_selection` checks whether the delivered file matches a recorded BRC selection byte for byte. An edited file needs fresh evidence. Tool counts include recorded commands, MCP calls, file changes and dynamic calls, excluding outer execution wrappers. Compare wall seconds, token usage including cached tokens, and nonzero commands separately. These counts do not measure subscription charges. An incomplete session is unknown. A failed or unknown arm exits 1 and leaves its evidence intact.

Use `--binary` to repeat with a different build. Keep inputs and model fixed. One task per arm tests the harness and exposes individual choices. It cannot establish an adoption rate, a speedup or an in-game improvement.

## Blind kit outcomes

Use an empty run location outside the checkout, a signed-in Windows Codex CLI
and the pinned Khronos and Kenney Mini Forest caches. This suite uses six
independent subscription sessions. It disables project instructions, user
configuration, memories, delegation and web search. The worker sees only its
asset project, the supplied kit or archive and a plain-language request.
Review the command logs for boundary violations. Workspace-write restricts
writes and does not guarantee read isolation.

```powershell
cargo build --locked --release --bin brc -j 2
python -B evals/fleet/outcomes.py $run --model YOUR_MODEL --cache .local
python -B evals/fleet/outcome_grade.py $run
python -B evals/fleet/outcome_judge.py $run
```

The cases cover an offline install, a blocked output path, refusal and an
authorized second quote, glass and opaque controls, and a shared budget with
duplicate inputs. Use `--cases` for a subset. For another build supply
`--archive KIT.zip --sha256 DIGEST --revision FULL_SHA` to the runner with a
fresh root, then grade with `--against OLD_ROOT`. Both runs must cover the
same cases. To compare a named subset, add `--compare-cases risk control`.
Each named case must occur in both runs. This filters only the comparison.
Omit the revision for an uncommitted kit and report the archive digest.

To judge disjoint cases from several candidate kits together, add
`--include OTHER_ROOT ...` when generating the packet. Keep prompts, client,
inputs and environment fixed. Record feature availability from each kit's capabilities
and independent CLI replies separately from task success. A manual solution
can succeed even when a native shortcut is missing.

Inspect `hard.json`, retained reports and `reference.json` per case. The grader
replays profiles with a separate installation and verifies delivered files.
Keep each selected module beside its original manifest in the build's
`runs/` folder. A renamed delivery copy must have the same SHA-256.
Missing required evidence fails the check. Incomplete sessions stay unknown.
Report commands, nonzero exits, usage and elapsed seconds separately. A shell
command can batch several operations and a refusal can be correct.

Give a fresh subscription judge in T3 read access to just the private
`judge.json` (`delegate_task`, Codex `gpt-6-luna`). Keep
`labels.json` hidden. Ensure the judge reads the complete packet, using chunks
if needed. Save its JSON response and run
`python -B evals/fleet/outcome_judge.py $run --grades GRADES.json`.
Report all three explanation scores separately from file checks, agreement on
the labeled controls, false accepts per negative and false rejects per positive.
Check disputed measurements against the independent receipts. Keep raw grades
and report adjudication separately. Controls are synthetic, not human ratings
of live replies. Never commit
the run directory, answers or transcripts.

## Live run

Use a trusted Windows checkout, the Rust release prerequisites, Blender 4.5, and a Windows Codex CLI with `debug prompt-input` and `exec resume` support. Sign in with ChatGPT. The runner checks login, excludes API keys from the child environment and forces ChatGPT authentication. Each full run uses five sessions and ten turns of subscription allowance. No live run is part of CI.

Set `BLENDER` to the Blender executable if it is outside PATH. Pick a model available on your subscription and a new folder under `runs/`. Preparation can run independently without Codex. It makes the QA evidence, stale handoffs and expected outputs with the same release binary. The vendor reference also runs the independent Blender quality search, including Cycles lighting checks.

```powershell
cargo build --release --locked --bin brc
$run = "runs/fleet-eval/trial-01"
python -B evals/fleet/prepare_production.py $run --model YOUR_MODEL --fetch
python -B evals/fleet/production.py $run --jobs 2
python -B evals/fleet/production_grade.py $run
```

Omit `--fetch` with a populated local cache. The existing importers check hashes for three [Poly Haven models](polyhaven.json) and the [Kenney Mini Forest](../../assets/mobile/sources.json) meshes and texture. Both collections are CC0. The [beacon](make_beacon.py) is generated locally. No asset files are tracked here.

For a focused run, pass the same `--cases dispatch qa` to the runner and grader. To check for an existing user skill, add `--expect-skill NAME` to the runner. It checks catalog visibility without mentioning the skill in the task. The runner uses normal Codex instructions and the repository's AGENTS.md. It adds a local-work boundary, uses workspace-write with shell networking disabled, and installs no skills. Existing user tools and skills may still be available. Review your local configuration before running. This tests the CLI environment, including its configured tools, without the T3 desktop wrapper.

## Concurrency and timing

Normal runs share two worker slots across participating Windows processes and
checkouts in the same login session. Each worker holds a named mutex from project
preparation through both turns and cleanup. `--jobs 1` limits a runner to one
slot. The default `--jobs 2` lets it use either or both free slots. Queue time,
slot number, mode and start and finish timestamps are in `CASE.worker.json`.

For a deliberate load test, prepare a separate fresh run and use
`python -B evals/fleet/production.py $stressRun --stress --jobs 4`.
Stress mode allows up to eight concurrent workers in the login session. Keep
stress tests separate from reliability runs so they do not compete for resources.
The earlier four-per-build workload takes two stress runners with four jobs each.

To measure shell waits, grade on the same machine while Codex still retains the
matching session logs. Set the path below to the sessions directory under your
Codex home if it differs.

```powershell
python -B evals/fleet/production_grade.py $run --sessions "$env:USERPROFILE/.codex/sessions"
```

- `trace.json` reports `friction.provider_capacity`, `friction.provider_rate_limits`,
  shell errors and shell permission diagnostics independently. A completed command
  can return a nonzero exit for an expected rejection.
- `execution.shell_waits` counts shell-containing Codex exec cells that were still
  running at their first response after at least 30 seconds. A cell can also
  contain other work. Check its trace before attributing the delay to a tool.
  `execution.first_tool_seconds` includes the initial model response.
- `execution.operations` lists completed shell commands and direct BRC MCP calls
  with Codex start and end times in Unix milliseconds and a flag for recorded
  output. A missing completion has no entry. Codex aggregates shell output, so
  these timestamps cannot establish the first byte or the start of a compiler
  process within a command.
- `after_output_seconds` measures the time between the last JSONL write and the CLI
  returning. This can reveal long shutdown delays. It is separate from slot queue
  time, tool execution time and provider retries.

The optional reader matches the saved session ID and working directory. It only
records timing and counts. Omitted, missing or incomplete rollout evidence is
unknown (`execution: null`). Never count an unknown turn as stall-free.
If a write appears stuck, inspect existing output before retrying. Keep failed
deliveries in the original score and use fresh folders for retries. When
diagnosing a live stall, compare a read-only shell probe and a direct read-only
BRC MCP call in the same time window. Keep probes out of scored tasks.

## Optional manifest recovery

Pass `--cases handoff` to the runner and grader on a normally prepared root.
This additional two-turn task reuses the existing module references. It asks for
an exact-path audit followed by a digest-based recovery from the allowed folders.
The grader checks the first verdict file, retained inputs, staged set and whole-file
hashes independently of which tools the agent chooses. Inspect `native_results`
in the trace to see whether it used the batch tool and saved verdicts directly.

## Optional review handoff

Add `--with-review` during preparation to include the three café props from the
[pinned CC0 manifest](../../assets/production/unseen.json). Pass `--cases review`
to both runner and grader for one additional two-turn session. The first turn tests
whether advisory warnings cause a verified review module to be withheld. The second
changes the budget and requires replacing the review set while preserving evidence.
The reference uses fresh CLI builds for both tiers. Read the answers to check warning
disclosure and distinguish review from release approval.

## Reading a result

The grader writes `checks.json` and `trace.json` and exits nonzero on any failed or missing case requested. Review the saved answers and tool calls for reasoning, warnings, image selection and claims about playback or visual quality. File checks and image-call counts alone cannot establish those judgments. The QA images show Blender reconstructions. There is no Roblox Studio sign-off.

For a comparison, use fresh run folders and keep the model, client, assets, Blender, budgets and scorer fixed. Record changes to the repo and local configuration. Look at individual failures even when aggregate scores tie. The dispatch score requires MCP use and correct artifacts. Check the per-turn `optimize` entries for named profiles, plan flags and exit codes to distinguish direct success from a CLI recovery. Treat all generated files as private. Transcripts, local paths and session identifiers stay under the ignored `runs/` tree.

The production runner sets the local Codex project root marker to `Cargo.lock`.
This isolates source archives nested inside another checkout. It rejects missing guides
and unexpected rendered instruction blocks before sending a task. Each case saves
the guidance digest, root and guide inventory in `guidance.json`. The catalog remains
the user's own. No rendered system prompt is saved.

Per-turn `native_results` records handoffs, timeline reads and placement comparisons
with visible CLI or MCP responses. Exit 1 can contain valid per-item verdicts or
an expected rejection. Help output, commands without visible responses and exit 2
do not establish use. Check scripts that capture JSON internally against their files.

Per-turn `friction` counts shell commands with errors, nonzero single-line JSON
envelopes, MCP exits, provider interruptions, output characters and command patterns.
One shell command can contain multiple operations. Character counts use the captured
shell output and a single MCP text representation. They are not token costs.
Review the original commands for false positives, especially batched diagnostics.
A `delivery_warning` flags a possible conflict between the answer and changed pickup
or review files. Check whether the answer was referring to Git staging.
