# First-use asset evaluation

Does a fresh agent deliver a usable module within the requested budget? Does it generate an inspection of the compiled result that a second verifier can reproduce? Measure these separately. A verified packet may lose fine details. A good refusal can still be a failed delivery.

## What goes into a run

* The [editable brief and limits](holdout.json) apply to **every** model in the [30-prop Poly Haven catalog](../../assets/production/unseen.json). The catalog records authors, source URLs, licenses, source hashes and packaged GLB hashes. The preparation step embeds the pinned geometry and JPEG data in a GLB. Keep downloaded assets and generated evidence local.
* Use Windows, Python 3.11+, PowerShell, Blender 4.5, a release build of BRC and the Codex CLI signed in with ChatGPT. Use trusted local kits and assets. The launcher checks the login and removes API key variables. It sends prompts and tool output to the model service and consumes subscription usage. It never runs in ordinary CI.
* Each arm gets a fresh installation. Each case gets a separate project with the same trusted input, installation and task boundary. The CLI ignores user config, disables project instructions, delegation and shell network access, and uses workspace-write. The folder boundary is a task restriction. It does not isolate all reads on the host. A kit can include discoverable skills and guides. The launcher supplies no specialist instructions or command sequence.
* The default experiment takes 60 real sessions. A fixed shuffle alternates which arm starts first. Pass `--jobs 1` for serialized timings, or specify a small number of concurrent workers. Use a smaller manifest for a pilot and keep it separate from a complete run. The two archives must contain the same executable. Inspect the generated `kit-diff.json` before attributing results to any particular change.

## Run from the repository root

Verify the cache with `python -B evals/fleet/holdout.py --check`. The optional `--fetch` mode retrieves missing or modified public assets, verifies them and exits without launching an agent. The normal evaluation never downloads fixtures.

Prepare a baseline archive with `python scripts/package.py` and preserve both the ZIP and its digest outside the distribution folder. Repackage with the same release binary after the proposed kit changes. Supply the trusted digests printed at packaging time. Set `BLENDER` to an absolute path to the executable.

```powershell
python -B evals/fleet/holdout.py --before $oldZip $oldSha --after $newZip $newSha --blender $env:BLENDER --jobs 2
```

The run prints its directory under `runs/fleet-eval`. Read `comparison.json` for paired gains and losses. Inspect both answers, command traces and manifests for any changed verdict. A missing session or invalid verifier run is an incomplete evaluation. Keep it separate from measured misses. Avoid committing raw traces, personal paths or local kit archives.

To regrade a complete batch offline, set `$run` to the printed directory. The grader reuses existing independent evidence and generates missing views if a selected module is available. Exit 1 from an arm means one or more task misses. The comparison rejects missing tasks, duplicate cases, changed prompts, changed inputs or different environments.

```powershell
python -B evals/fleet/first_grade.py "$run/before" --blender $env:BLENDER
python -B evals/fleet/first_grade.py "$run/after" --blender $env:BLENDER
python -B evals/fleet/compare_first.py --before "$run/before" --after "$run/after"
python -B -m unittest discover -s evals/fleet -p test_first_use.py
```

## Read the measurements

* **Delivery** requires unchanged inputs, the original caps, an identified output, evidence of agent verification, an independently verified module and a matching passing fit. The holdout also applies the checkout verifier's five-view geometry and opaque base-color gates to each delivered fit. A task miss counts even when the agent correctly refuses an impossible request. The worker's final answer and tool logs are retained for manual review.
* **Reproducible review** requires the worker's saved report and five PNGs, bound to the same source, module and packet. The grader checks all image hashes, verdicts and per-view scores against a separate run. A correctly reported visual failure can count as a review. The lab and kit share rendering code, so agreement establishes reproducibility. It cannot rule out a shared renderer error, prove the worker opened a particular image or establish Studio or device behavior.
* **Friction** includes shell calls, nonzero exits, elapsed session seconds and measured fit candidates. Nonzero shell exits can be intentional and PowerShell can hide native failures. Time excludes setup and independent grading. Review the traces before attributing delays.
* **Uncertainty** is summarized by a two-sided exact McNemar test of discordant pairs per metric. It is descriptive for this fixed set. A single stochastic session per arm and asset cannot establish that an improvement generalizes to other models, art styles or budgets.

For a separate five-task smoke run, see [the smaller briefs](first_use.json) and `python -B evals/fleet/first_use.py --help`. They also cover a deliberate packet refusal, a damaged handoff and scene placements. Their pass rules differ from the uniform delivery task above.

The grader credits a direct successful `brc verify` command for the delivered path with a matching module digest and valid packet in the JSON reply. It cannot attribute output from pipelines or compound commands, even when they appear to save valid evidence. Run verification separately.

## Measured Windows run

Thirty distinct props, one fresh session per arm per prop, with the same executable, model, input digests, limits and prompts. Five sessions could run concurrently. Codex CLI 0.179.0 used gpt-6.1-terra at low effort and Blender 4.5.17 LTS. The common release executable SHA-256 was `12a70e64bf28a0ef2339a46730179f85f42764d829e2924d536a517167d9b6e8`. The two frozen local archives differed in four review scripts, four guides and the quick-start copy. The benchmark did not activate a specialist skill. The packaging changes were separately tested against the upstream source tree.

| Metric | Original kit | Revised kit |
|---|---:|---:|
| Deliveries under the original grading rule | 26/30 | 27/30 |
| Deliveries with direct verification evidence | 22/30 | 16/30 |
| Reproduced five-view reports | 0/30 | 28/30 |
| Sessions with at least five image tool calls | 0/30 | 27/30 |
| Measured fit candidates | 136 | 53 |
| Shell commands | 298 | 228 |
| Total session seconds | 2,523.83 | 2,521.28 |

Rechecking the 60 saved transcripts with the stricter rule removed verification credit for four original and thirteen revised sessions. The revised sessions often piped verification through PowerShell. A missing direct command means the grader could not attribute the result. It does not establish that the module was broken. All 28 reproduced reports still matched. The stricter counts use the archived results for the other checks.

Under the original rule the hand plane was the only delivery gain. Its brightness score reached 0.9461 against a 0.95 threshold. The revised agent selected coverage before building and the delivered module reached a minimum independent silhouette IoU of 0.9994. No delivery was lost. This one discordant pair gives an exact two-sided p-value of 1.0, so a general delivery-rate improvement remains uncertain. The review comparison had 28 gains and zero losses (p ≈ 7.45 × 10⁻⁹). This measures the ability to produce reproducible evidence with the installed kit.

Both arms missed the same three other assets. The gothic statue failed the compiler gate. The outdoor air conditioner failed independent color scoring (0.1291 against 0.06). The revised agent skipped the five-view review on that prop. Both arms built the same hand truck module. The revised agent caught its second-view silhouette miss (0.9367 against 0.95) and withheld a shipping recommendation. A reproduced rejection counts as a review and a delivery miss.

The revised sessions chose different fit settings in some cases. For the round bar chair, minimum silhouette IoU fell from 0.98563 to 0.98542 and maximum color error rose from 0.01671 to 0.01674. For the ceiling fan, maximum color error rose from 0.00719 to 0.00721. Both stayed within the gates. The clock, laptop and covered car had lower maximum color errors. These measurements do not establish a general visual improvement. No Studio or physical device checks were made.
