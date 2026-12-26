# Experiment queue and ownership

Start with the same local main commit for each worker. The coordinator records the commit, clean status, assigned files, case and baseline. Keep runs local to each checkout. Store a durable comparison before deleting a worktree. No external coordination service is required.

## Search a source tree in a persistent Node session

For repeated regex searches from the checkout root, load this helper once in a Node 20+ REPL. Each query lists and reads the current files, so it sees edits without reindexing.

```js
const { pathToFileURL } = await import("node:url")
const { searchSource } = await import(pathToFileURL("scripts/search-source.mjs").href)
console.log(await searchSource("src", /fn (verify|validate)_/))
console.log(await searchSource("scripts", /^def (verify_fit|compile_fit|verify_geometry|packet_cost)\(/))
```

Results include the path, one-based line number and matching text. Paths sort as JavaScript strings using the platform's path separator. Search `src` for Rust, `scripts` or `blender` for Python and `docs` for Markdown. Use a JavaScript regex without `g` or `y`. The search skips dot entries and symlinks, including a linked source folder, but does not apply Git ignore rules. An empty string means no matches.

Use this only for the small trusted source trees. It reads matching file types in parallel, up to 256 files, and rejects results whose JavaScript string length exceeds 32,768. Use `rg` for large files, other extensions or ignore rules.

## Work in increasing cost order

1. Reproduce the first miss with `target/release/brc --only burst --fail-fast --name before`. Inspect the JSON score and comparison strip. The raw quality command returns 1 for a measured miss. Finish the sequence to distinguish a position error from drift.
2. Test one change with `target/release/brc --only burst --against runs/before/scores.json --name after` after rebuilding with `cargo build --release --locked`. Compare the target metric, resource cost and visible result. An unchanged score is not progress.
3. Run the family, then smoke, then the full pinned regression check. The default tests are intentionally small. Assign `--all --shard 1/3`, `2/3` and `3/3` for larger corpora. Selection partitions whole cases by manifest index, never individual frames. Keep the same manifest revision and filters for all shards. The coordinator reruns the complete combined branch.
4. Only promising changes enter the Studio queue. Test changed cases first. Validate on a second distinct case and all cases before advancing the shared baseline. Use the same backend for both sides. Retain the previous baseline in Git history. Promote scores separately from compiler changes, with a reason and before/after evidence.

## Run checks while reviewing the diff

In a persistent Node REPL (Node 20+), start the [contributor checks](../CONTRIBUTING.md#local-checks) from the checkout root. Use a trusted checkout, keep it unchanged during validation and coordinate with anyone sharing the build directory.

```js
const { pathToFileURL } = await import("node:url")
const { startChecks } = await import(pathToFileURL("scripts/local-checks.mjs").href)
const checks = startChecks()
console.log(checks.directory)
```

Cargo and Python must be on the REPL's PATH, or pass their absolute executable paths as `startChecks({ cargo, python })`. Each check runs in sequence. Review the diff or do other independent work in the meantime. To see the current step and its log without waiting for more output, evaluate `checks.status()`. When ready, use `await checks.done` in the same session and inspect the returned status.

Only `status: "passed"` means all checks passed. The first failure stops the sequence and reports its step, log and exit code, signal or startup error. Each run keeps its logs and final `result.json` in a fresh directory under `runs/`. If saving the result fails, `checks.done` reports failure even when the last command exited with code 0. Ignore any leftover `result.json.tmp`.

Keep the REPL alive and save `checks.directory`. After a reset, import `readRun` from the same module and call `readRun(directory)`. It reads the final result or uses `pending.json` to identify the last step and log. A missing owner process means `interrupted`. If ownership or the result cannot be verified, it returns `incomplete`. A child may still be running in either case. Confirm it has exited before starting a fresh run.

## Read source ranges during an investigation

On Windows, starting PowerShell for each small read can take longer than reading the file. If your agent provides a persistent Node REPL, run this once from the checkout root. The line numbers are one-based and inclusive.

If your REPL doesn't provide `nodeRepl.write`, replace it with `console.log` in both examples.

```js
const brcFS = await import("node:fs")
function lines(file, first, last) {
  const text = brcFS.readFileSync(file, "utf8")
  return text.split(/\r?\n/).slice(first - 1, last).join("\n")
}
nodeRepl.write(lines("src/scene/direct.rs", 423, 482))
```

Reuse the helper for subsequent reads. Each call opens the current file so edits are visible immediately. For example, compare two locations in one tool call.

```js
nodeRepl.write(lines("src/scene/direct.rs", 423, 482))
nodeRepl.write(lines("src/scene/mod.rs", 1708, 1763))
```

Use this for small UTF-8 source files. It reads the whole file into memory. For large logs, generated modules or binaries, use a streaming reader or a targeted search. The REPL is optional. In a shell, group independent reads into one invocation to share startup time.

## Search specific files and read live logs

For repeated literal searches or quick progress checks, load the optional helpers once in a persistent Node REPL from the checkout root.

```js
const inspect = await import((await import("node:url")).pathToFileURL("scripts/inspect.mjs").href)
console.log(inspect.findText("pub(super) fn", "src/focus.rs", "src/preview.rs"))
console.log(inspect.tail("runs/example/clippy.log", 10)) // substitute your log path
```

Both helpers reopen the UTF-8 files on every call. `findText` searches explicit paths in argument order, matches case exactly and prints one-based line numbers. It rejects files over 2 MiB and marks results clipped at 100 matches or 32,768 UTF-16 code units. Use `rg` for recursive searches, regular expressions and larger files.

`tail` reads at most the last 64 KiB and defaults to ten lines. It marks a clipped first line and includes any unfinished last line. Check the actual command exit status before reporting success.

## Suggested parallel branches

| Branch | Owns | First task |
|---|---|---|
| feature/texture | A new texture module and benchmarks | Deduplicate shared RGBA data between snapshots. Coordinate changes to the packet first. |
| fixtures/cloth | blender/fabrics.py and new cloth fixture inputs | Add self-collision controls and held-out views. Stage outputs for review. |
| experiments/particles | A separate experiment module and its tests | Measure edge errors by projected radius, then compare mesh snapshots with a native effect candidate. |
| integration/studio | Shared packet contract, manifest, Luau adapter, baselines and Studio | Integrate in sequence and verify real captures. |

Launch agents only when authorized. Keep changes to the shared entry point in `src/lib.rs`, CLI in `src/bin/brc.rs`, packet format and shared fixture registry under a single integration owner. Split lighting from compiler.rs before assigning a separate lighting worker. Use local feature branches and orchestrator-managed Git worktrees when placement is guaranteed. Shared mode is suitable only for disjoint files, and the coordinator serializes builds when the same checkout changes. A shared checkout cannot establish isolated attribution.

## Evidence per proposal

Record base SHA, candidate SHA, family, exact commands, backend, first failing frame, worst score before and after, triangles or packet bytes, elapsed time and comparison path. Report adjacent regressions. Use separate held-out assets for major milestones. New model packs should include source URL, license, author, digest, semantic tags, camera, sample times and known unsupported features. Keep the most informative small examples in smoke and large assets in optional local caches. Do not let the optimizer train on the review set.

The next major benchmark is a constrained motion representation. Keep dense evaluated Blender meshes as the oracle. Give the candidate a fixed bone, keyframe or byte budget, capture intermediate times outside training samples and score screen-space error and temporal changes. Track deformation in object space as a separate metric. This prevents a per-frame mesh dump from passing as compressed cloth animation.

## Read committed files during review

For repeated `git show COMMIT:path` lookups in a persistent Node REPL (Node 20+), open one reader from the checkout root. It keeps a local `git cat-file --batch` process alive. Copy the full 40-character commit SHA from the revision under review. The reader rejects abbreviations because they can match branch or tag names, and ignores local Git replacement objects. The example uses a published BRC commit.

```js
const { pathToFileURL } = await import("node:url")
const { revisionReader } = await import(pathToFileURL("scripts/revision-reader.mjs").href)
const reader = revisionReader()
const revision = "6d4654da1e37fccb7295dd3b6d458cf631ea00ab"
console.log(await reader.lines(revision, "scripts/mobile_suite.py", 120, 143))
```

Reuse the reader for later calls, then close it at the end of the review.

```js
console.log(await reader.lines(revision, "scripts/production_suite.py", 80, 103))
await reader.close()
```

Use one request at a time, repository-relative paths with forward slashes and one-based inclusive ranges. The reader joins the selected lines with LF and stops at the last available line. Each lookup reads the committed UTF-8 blob, including any lines outside the requested range, up to 2 MiB. A failed Git lookup or decoding error ends the session. Start a new reader to continue. Use a normal file read to inspect working changes.

## Optional development tools

### Tool and runtime tests

From the repository root, run `node --test "tests/test-*.mjs" tests/test-managed.js` for the Node helpers and capture adapters. On Windows, `pwsh -File tests/test-session.ps1` checks session ownership with simulated processes.

Run individual Luau tests with Lune 0.10.4, for example `lune run tests/test_pack_lod.luau`. The [contact](contacts.md), [advanced](advanced.md) and [runtime](runtime.md) probes require Studio. Python checks stay alongside the drivers they import in `scripts/`.

### Run a long command without polling

From a persistent Node 20+ REPL at the checkout root, use `brc.run` if the agent tools are loaded, or import the runner directly. Use a trusted executable and a separate argument list. Close any running compiler worker before rebuilding it.

```js
const { run } = await import((await import("node:url")).pathToFileURL("scripts/agent-jobs.mjs").href)
const tests = run("cargo", ["test", "--release", "--locked"])
console.log(tests.log)
```

Review the diff or do independent work while the command runs. Keep its inputs stable. Read `tests.status()` for current progress and `await tests.done` when you need the outcome. Only `status: "passed"` indicates a successful command. The rest of the local checks still apply.

Each job writes combined output to its own `runs/job-*/output.log` and publishes `result.json` on completion. Keep the session open and save `tests.directory`. After a reset, call `brc.readRun(directory)` or import `readRun` from the same module. It reports `interrupted` if the original process is gone and `incomplete` if it cannot verify the result or process. Check for a surviving child before retrying in a fresh directory. Recovery never restarts the command. This runner has no interactive stdin or shell expansion.

### Inspect recent diagnostics

To check a saved UTF-8 log repeatedly in a persistent Node 20+ REPL, load the helper once from the checkout root. Substitute your actual log path.

```js
const { pathToFileURL } = await import("node:url")
const { logMatches } = await import(pathToFileURL("scripts/log-matches.mjs").href)
console.log(await logMatches("runs/check.log", /^error|^test result:/i, { last: 3, context: 1 }))
```

Each query counts matching lines in the current file and returns the last matches in order with one-based line numbers and neighboring lines. With a live writer the final line may be incomplete. Confirm the command's exit and review the complete log before sign-off. Use a JavaScript regex without `g` or `y`. The helper accepts files up to 8 MiB and returns at most 32,768 characters of line text. Use a streaming search for larger logs.

### Reuse dependency builds in linked worktrees

An operator can enable [sccache](https://github.com/mozilla/sccache) once per trusted local repository. Each checkout keeps its own `target/` and `runs/`. The cache handles eligible Rust compiler calls. Linking still happens locally and simultaneous first builds can both miss. Never reuse another checkout's test verdict.

1. Prepare a private, ignored directory under the main checkout, such as `.local/brc-agent-cache`. Put a trusted sccache binary there as `sccache` or `sccache.exe` (tested with 0.23.0). Use an empty `config.toml` and a text file named `port` containing a dedicated unused loopback port, for example `48567`.
2. Run `git config --local brc.sccache "/absolute/path/to/that/directory"` once. Linked worktrees share this setting. Only do this if Cargo has no existing wrapper configured in its TOML files.
3. With Node 20+ available, `scripts/check.ps1` picks up the setting automatically. For individual release commands run `node scripts/agent-cargo.mjs build --release --locked --bin brc`. The launcher also supports release `test` and `run`. It preserves arguments and exit codes. Plain Cargo commands are unchanged.

Before starting Cargo, the launcher checks that the server uses the configured local directory. It can start a cold server and checks again if another worktree starts it first. The server probes and startup have a combined three-second timeout budget. If settings are unreadable, the binary is broken or the server cannot be verified, the launcher runs plain Cargo. It never retries a Cargo command after launch. A later cache failure can still fail the build, so check the log before rerunning a test or program.

The launcher sets a 2 GB local cache under `objects/` and a three-minute server idle timeout. It skips caching for an absent installation, caller-supplied wrapper or sccache environment variables, explicit Cargo configuration arguments and forced incremental builds. Use `git config --local --unset brc.sccache` to disable it. The launcher never installs tools or changes global settings.
