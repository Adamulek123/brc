# Experiment queue and ownership

Follow the [checkout rules](../AGENTS.md#parallel-work) for authorization and worktree placement. Start workers from the same local commit. The coordinator records the commit, clean status, file owners, case and baseline. Assign one owner to shared contracts such as the CLI, packet format and fixture registry. Keep builds and runs separate. Preserve comparisons before retiring a checkout.

## Work in increasing cost order

1. Reproduce the first miss with `target/release/brc --only burst --fail-fast --name before`. Inspect the JSON score and comparison strip. The raw quality command returns 1 for a measured miss. Finish the sequence to distinguish a position error from drift.
2. Test one change with `target/release/brc --only burst --against runs/before/scores.json --name after` after rebuilding with `cargo build --release --locked`. Compare the target metric, resource cost and visible result. An unchanged score is not progress.
3. Run the family, then smoke, then the full pinned regression check. The default tests are intentionally small. Assign `--all --shard 1/3`, `2/3` and `3/3` for larger corpora. Selection partitions whole cases by manifest index, never individual frames. Keep the same manifest revision and filters for all shards. The coordinator reruns the complete combined branch.
4. Only promising changes enter the Studio queue. Test changed cases first. Validate on a second distinct case and all cases before advancing the shared baseline. Use the same backend for both sides. Retain the previous baseline in Git history. Promote scores separately from compiler changes, with a reason and before/after evidence.

## Evidence per proposal

Record base SHA, candidate SHA, family, exact commands, backend, first failing frame, worst score before and after, triangles or packet bytes, elapsed time and comparison path. Report adjacent regressions. Use separate held-out assets for major milestones. New model packs should include source URL, license, author, digest, semantic tags, camera, sample times and known unsupported features. Keep the most informative small examples in smoke and large assets in optional local caches. Do not let the optimizer train on the review set.

For motion compression, compare against dense evaluated meshes with a fixed bone, keyframe or byte budget. Capture intermediate times outside training samples. Measure screen-space error and temporal changes separately from object-space deformation.

## Checkout tools

Start a persistent Node 20+ REPL at the root of a trusted checkout. Load the [agent tools](../scripts/agent.mjs) once. Start a fresh REPL when switching checkouts.

```js
var brc = (await import((await import("node:url")).pathToFileURL("scripts/agent.mjs").href)).default
console.log(Object.keys(brc))
console.log(await brc.searchSource("src", /fn (verify|validate)_/))
console.log(brc.findText("pub(super) fn", "src/focus.rs", "src/preview.rs"))
console.log(brc.lines("scripts/mobile_suite.py", 120, 143))
```

Reads reflect current files. Line numbers start at one and ranges include both endpoints. Use regexes without `g` or `y`.

| Task | Limits |
| --- | --- |
| Search with `searchSource` | Rust in `src`, Python in `scripts` or `blender`, Markdown in `docs`. Skips dot entries and symlinks. Git ignore patterns do not apply. At most 256 files and 32,768 characters of output. |
| Read UTF-8 with `lines` or search with `findText` | Up to 2 MiB per file. Literal searches are case sensitive, in argument order, clipped at 100 matches or 32,768 UTF-16 code units. Use `rg` for larger searches. |
| Check the end of a log with `brc.tail(path, 10)` | Reads the last 64 KiB, marks a clipped first line and includes any unfinished last line. |
| Find diagnostics with `await brc.logMatches(path, /error/i, { last: 3, context: 1 })` | Counts matches in a UTF-8 log up to 8 MiB and returns recent matches with line numbers and context. Up to 32,768 characters of line text. |

To read a committed file, pass the full 40-character commit SHA and a repository-relative path with forward slashes. The reader ignores Git replacement objects, reads UTF-8 blobs up to 2 MiB and stops at EOF. Use one request at a time. Run `await brc.close()` after a reader or worker failure, before rebuilding and at session end.

```js
const revision = "6d4654da1e37fccb7295dd3b6d458cf631ea00ab"
console.log(await brc.at(revision, "scripts/mobile_suite.py", 120, 143))
await brc.close()
```

See [compare recorded statuses](production.md#compare-recorded-statuses) for report comparisons and [the worker guide](agents.md#reuse-a-release-worker-from-node) for compiler requests.

## Run checks while reviewing the diff

Keep the checkout stable. Start the [contributor checks](../CONTRIBUTING.md#local-checks) with Cargo and Python on PATH or supply absolute paths in `brc.checks({ cargo, python })`. The checks run in sequence and stop at the first failure. Compare the steps in the [runner](../scripts/local-checks.mjs) with the contributor list and run any remaining checks separately.

```js
var checks = await brc.checks()
console.log(checks.directory)
console.log(checks.status())
```

For a single command, use `var job = brc.run("cargo", ["test", "--release", "--locked"])` with a trusted executable and argument list. There is no interactive stdin or shell expansion. Check `job.log` and `job.status()` for progress.

Keep the session open and save the run directory. Inspect `await checks.done` or `await job.done` and the logs. Only `status: "passed"` counts. Each invocation writes logs and a final `result.json` under `runs/`. Failure to save the result counts as failure. Ignore temporary result files.

After a reset, reload the tools and call `brc.readRun(directory)`. It reports `interrupted` if the owner exited without a result and `incomplete` if ownership or the result cannot be verified. Recovery never restarts work. Check for surviving children before retrying in a fresh directory.

## Tool and runtime tests

With a release binary built, run the Node helper and capture adapter tests from the checkout root. On Node versions without quoted glob support, pass the matching filenames explicitly.

```sh
node --test "tests/test-*.mjs" "scripts/test-*.mjs" tests/test-managed.js
```

On Windows, `pwsh -File tests/test-session.ps1` checks session ownership with simulated processes.

Run individual Luau tests with Lune 0.10.4, for example `lune run tests/test_pack_lod.luau`. The [contact](contacts.md), [advanced](advanced.md) and [runtime](runtime.md) probes require Studio. Python checks stay alongside the drivers they import in `scripts/`.

## Reuse dependency builds in linked worktrees

An operator can enable [sccache](https://github.com/mozilla/sccache) once per trusted local repository. Each checkout keeps its own `target/` and `runs/`. The cache handles eligible Rust compiler calls. Linking still happens locally and simultaneous first builds can both miss. Never reuse another checkout's test verdict.

1. Prepare a private, ignored directory under the main checkout, such as `.local/brc-agent-cache`. Put a trusted sccache binary there as `sccache` or `sccache.exe` (tested with 0.23.0). Use an empty `config.toml` and a text file named `port` containing a dedicated unused loopback port, for example `48567`.
2. Run `git config --local brc.sccache "/absolute/path/to/that/directory"` once. Linked worktrees share this setting. Only do this if Cargo has no existing wrapper configured in its TOML files.
3. With Node 20+ available, `scripts/check.ps1` picks up the setting automatically. For individual release commands run `node scripts/agent-cargo.mjs build --release --locked --bin brc`. The launcher also supports release `test` and `run`. It preserves arguments and exit codes. Plain Cargo commands are unchanged.

Before starting Cargo, the launcher checks that the server uses the configured local directory. It can start a cold server and checks again if another worktree starts it first. The server probes and startup have a combined three-second timeout budget. If settings are unreadable, the binary is broken or the server cannot be verified, the launcher runs plain Cargo. It never retries a Cargo command after launch. A later cache failure can still fail the build, so check the log before rerunning a test or program.

The launcher sets a 2 GB local cache under `objects/` and a three-minute server idle timeout. It skips caching for an absent installation, caller-supplied wrapper or sccache environment variables, explicit Cargo configuration arguments and forced incremental builds. Use `git config --local --unset brc.sccache` to disable it. The launcher never installs tools or changes global settings.
