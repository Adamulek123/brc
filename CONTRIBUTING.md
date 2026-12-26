# Contributing to BRC

New contributors are welcome. You can open a pull request directly for a bug fix, a clearer example, a small feature or a regression test. For a large change, open an issue first so we can agree on the problem and avoid duplicate work.

## Where to start

- **Found a model that breaks?** Open a conversion issue with the command, version, OS, budget, exit code and what you expected to see. A tiny example or a crop of the missing detail helps. Remove private paths and assets. Report sensitive issues [privately](SECURITY.md).
- **Trying BRC for the first time?** Follow the [quick start](docs/quickstart.md) in a new folder. Tell us where you got stuck, or propose a clearer step.
- **Changing the compiler?** Start with one reproducible case. Compare the same input, budget and camera before and after. Keep threshold and baseline changes separate. Never pick an output using reference pixels or fixture names.

## Local checks

For documentation, check links and run any commands you changed. For code, use stable Rust, a C++ toolchain and Python 3.11+ from the repository root. Start small.

```sh
cargo build --locked --bin brc
./target/debug/brc --focus burst/6 --scores-only --against baselines/preview.json --json
```

Before submitting compiler changes, use the release build and run the relevant integration tests. On Windows the binary ends in `.exe`.

```sh
cargo fmt --check
cargo clippy --release --all-targets --locked -- -D warnings
cargo test --release --locked
cargo build --release --locked --bin brc
python scripts/test_mobile_suite.py
python scripts/test_production.py
python scripts/test_project.py target/release/brc
./target/release/brc --all --brief --scores-only --against baselines/preview.json --json
```

PRs run a small Linux smoke check. We run full Windows and Linux integration for release candidates. If a check needs hardware or tools you lack, say so in the PR. We can help reproduce it.

For agent changes, run the [offline evaluation tests](evals/fleet/README.md). Live sessions are optional.

## Send a pull request

Use a branch and keep each change focused. Explain the problem, your fix and how you tested it. Include a before and after for visual changes. Label Blender, Studio and device results separately. Include failures, even if the average improved.

Keep generated runs and downloaded models out of Git. For new fixtures, include provenance, redistribution permission, a digest and the generation recipe. Update the dependency inventory and notices for lockfile changes. Original contributions use the [MIT license](LICENSE).

[Benchmark guide](docs/preview-benchmarks.md) · [Contributor tools and parallel work](docs/workflow.md) · [Agent instructions](AGENTS.md)
