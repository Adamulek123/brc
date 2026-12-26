# Contributing to BRC

Use a small, reproducible example. For a fit failure include the exact CLI or JSON request, budget, exit code, version, OS, and the first unexpected measurement. Remove personal paths and private assets. See [security reporting](SECURITY.md) for sensitive reports.

## Local checks

Use stable Rust with Cargo, a C++ compiler and Python 3.11+. Run from the checkout root.

For quick feedback between edits, use the optional incremental profile. After the first build, rerun this command following each change. Cargo keeps the binary and incremental state under `target/iterate`.

```sh
cargo run --locked --profile iterate --bin brc -- --focus burst/6 --scores-only --against baselines/preview.json --json
```

This profile disables link-time optimization and lowers optimization for the local crate. It needs a separate initial build and extra disk space, and the executable can run more slowly. Keep the release profile for comparisons, performance measurements, packaging and final validation. Run all of the following checks before submitting changes.

```sh
cargo fmt --check
cargo clippy --release --all-targets --locked -- -D warnings
cargo test --release --locked
cargo build --release --locked --bin brc
python scripts/test_mobile_suite.py
python scripts/test_production.py
./target/release/brc --focus burst/6 --scores-only --against baselines/preview.json --json
./target/release/brc --all --brief --scores-only --against baselines/preview.json --json
```

Use a new run name for retries. Before changing the compiler, capture a baseline with the same inputs and backend. Keep scoring, camera and baseline changes separate from implementation changes. The compiler must never select an output using fixture names or reference pixels. See [workflow](docs/workflow.md) for the full procedure.

Keep generated runs, downloaded models and local build artifacts out of commits. Include source URL, digest, author, license and changes for any new third-party fixture. Update the dependency inventory and notices when changing Cargo.lock. For interface changes test the installed archive and update the [agent skill](skills/brc/SKILL.md).

Explain the measured improvement and remaining failures in the pull request. Label preview, Blender and Studio results separately. Contributions to the original project code use the [MIT license](LICENSE).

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
