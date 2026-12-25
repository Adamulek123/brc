# Build and install BRC on Windows and Linux

The Windows alpha build and CI use Rust 1.97.1. To reproduce the toolchain, run `rustup toolchain install 1.97.1 --profile minimal --component rustfmt,clippy` and set `$env:RUSTUP_TOOLCHAIN = "1.97.1"` in PowerShell. Newer Clippy versions can introduce additional warnings.

**This alpha targets Windows x64 only and is unsigned.** It runs the CLI, JSON Lines worker and MCP server from one kit. Linux users can [test a local build](#test-a-local-linux-build) from source. Review the [known limitations](release-readiness.md) before approving models.

## Install from source

From a trusted checkout on Windows or Linux x64, run `python scripts/kit.py --build` with Python 3.11+, Cargo and a C++ toolchain. Use `python3` on Linux if needed. The first build downloads locked dependencies. Windows also needs PowerShell 7. Linux needs `sh`, `tar` and `sha256sum`.

The command builds, packages and installs a versioned kit. Run the returned launcher directly or add its parent directory (`~/.brc/bin` by default) to PATH once. Run `brc doctor --json` from the asset project. To update, check out a reviewed revision and repeat the command. Use `--home PATH` for an isolated install. The locally computed digest checks the archive during installation and identifies the rollback version. It cannot authenticate the checkout.

## Install, upgrade or roll back

Use Python 3.11+ with PowerShell 7 on Windows or `sh`, `tar` and `sha256sum` on Linux. Get a trusted archive digest from the maintainer. On a private repo, sign into GitHub CLI and choose a completed full kit run. Run **one** install command from the checkout. The equivalent helper inside an extracted kit is `update/kit.py`.

```sh
python scripts/kit.py --run RUN_ID --sha256 TRUSTED_SHA256
python scripts/kit.py --archive PATH_TO_ARCHIVE --sha256 TRUSTED_SHA256
```

Add the reported launcher directory (`~/.brc/bin`) to PATH once. For an MCP host use the absolute native executable path from the JSON response. A host pinned to that path will stay on that version until explicitly reconfigured. An update installs beside existing kits and replaces only the managed launcher after validation. Run `python scripts/kit.py --list` and `python scripts/kit.py --use PREVIOUS_SHA256` for offline rollback. Use `--home PATH` consistently for an alternate location. Keep this directory private. Checksums do not authenticate a publisher. BRC never checks for updates during conversion, modifies PATH or deletes older kits.

## Install from a release

Once a maintainer shares a release, download the ZIP and review `install.ps1`. For private releases, download both manually while signed in. Verify the SHA-256 against a digest you trust. A checksum distributed with the ZIP detects accidental corruption but does not authenticate the publisher.

From PowerShell in a writable folder with the downloaded files, replace the placeholder with the expected digest. The destination must be new.

```powershell
./install.ps1 ./brc-0.1.0-windows-x86_64.zip '<64-digit SHA-256>'
./brc-kit/brc.exe doctor --json
```

The installer accepts a local file or public HTTPS URL, checks its digest, extracts it into `brc-kit` and runs `brc --version`. Supply a third argument to choose a different directory. Follow local script execution policy. If scripts are restricted, use `Get-FileHash -Algorithm SHA256`, compare with the trusted digest and extract manually.

Open `brc-kit/START.md`. Keep the executable, `blender/` bridge and offline guides together. Use the absolute executable path from your asset workspace or add the kit to PATH yourself. The [documentation index](README.md) includes an [agent guide](agents.md).

Supported static GLBs need no other software. For trusted Blender scenes, install Blender 4.5 and set `BLENDER` to its executable if discovery fails. A custom build or DLL host can set `BRC_ROOT` to a trusted kit or checkout containing `blender/scene_export.py`. Avoid pointing it to an input folder. Studio validation is separate.

## Test a local Linux build

Tested on Ubuntu 24.04 x86-64 under WSL2. Use a Linux checkout with LF line endings, Rust 1.97.1, a C++ toolchain (`build-essential` on Ubuntu), Python 3.11+, `tar` and `sha256sum`. Run as a regular user in a writable checkout. The separate target folder keeps Linux archives out of the Windows release directory. Choose a new install directory and run name for each check.

```sh
set -eu
export CARGO_TARGET_DIR="$PWD/target/linux-check"
cargo build --locked --release --bin brc
python3 scripts/package.py
kit="$CARGO_TARGET_DIR/dist/brc-0.1.0-linux-x86_64.tar.gz"
sh scripts/install.sh "$kit" "$(cut -d' ' -f1 "$kit.sha256")" brc-kit
python3 scripts/test_distribution.py brc-kit
python3 scripts/test_kit.py brc-kit/brc
./brc-kit/brc --json --all --brief --scores-only --against baselines/preview.json --name linux-check
```

For Blender import tests, set `BLENDER` to an absolute path to the Linux Blender 4.5 executable and install NumPy and Pillow for Python. Run `python3 scripts/test_blend.py brc-kit/brc --stress`. This compares native import with headless Blender. Roblox Studio and physical device checks are separate.

## Verify a local candidate

Use a Windows x64 machine with stable Rust, Cargo, MSVC C++ build tools, Python 3.11+ and PowerShell 7. Start in the repository root with a fresh `target/dist` directory. The commands below assume the default Cargo target directory. If you set `CARGO_TARGET_DIR`, substitute that directory for `target`.

```powershell
cargo build --release --locked --bin brc
python scripts/package.py
$kit = 'target/dist/brc-0.1.0-windows-x86_64.zip'
$hash = (Get-Content "$kit.sha256").Split(' ')[0]
./scripts/install.ps1 $kit $hash
python scripts/test_kit.py brc-kit/brc.exe
python scripts/test_distribution.py brc-kit
python scripts/release.py target/dist --repo Adamulek123/brc
```

Rebuild after source changes. The packager checks the executable version against Cargo and derives the CPU label from the binary. It writes the ZIP and its checksum and prints JSON with the archive path, SHA-256 and size. Fixed metadata and sorted entries avoid changing the ZIP just because source timestamps differ. This does not guarantee bit-identical compiler builds.

Kits include the MIT [license](../LICENSE), [third-party notices](../THIRD_PARTY_NOTICES.md), the complete `notices/` directory and offline documentation. The allowlist excludes fixtures, local assets, caches, captures, benchmark runs, host DLLs and development scripts. Packaged guides label checkout-only references.

## Release process

The [workflow](../.github/workflows/ci.yml) runs with read-only repository permissions. Pull requests and pushes to main build, package and install both native kits with faster code generation. They run Rust checks, offline tests, CLI, JSON Lines and MCP examples, then score the smoke fixtures. No Blender download, remote corpus or redistributable build is needed for this path.

1. For a candidate, update Cargo.toml and Cargo.lock together. Review the changelog and outstanding visual failures. Use **Run workflow** with **benchmark** to rehearse, or **upload_kit** on main to also retain installation artifacts. Both request full release settings.
2. With owner approval, tag the exact commit `v<Cargo version>-alpha` (for example `v0.1.0-alpha`). A version tag runs the full suite and saves unsigned kits. No workflow creates tags or publishes releases.
3. Check both jobs. Full runs add all preview fixtures, worker and pack tests, pinned Blender 4.5.17, native import and retention checks, library inputs and both manual and automatic 600-build mobile matrices. Linux runs the more expensive [30-prop visual checks](showcase/mobile.md#visual-checks) once. A missing input, changed selection or new unsupported prop blocks approval. Six known failures remain visible. Inspect their metrics before approval. Run the independent suite locally with `--require-all` to reject any missed selection.
4. Save the reports, archive digests and installer files before artifacts expire in seven days. Only promote a fully successful workflow. A single platform can finish while the other is still running. Treat Linux as a test kit during the Windows alpha. Studio and phone validation remain separate.

`scripts/release.py` checks the exact Windows x64 ZIP and checksum pair, PE architecture, ZIP integrity and the bundled files against the checkout. It checks the archived executable against `target/release/brc.exe` or the file supplied via `--exe`. It writes proposed notes to stdout. The proposed tag is `v0.1.0-alpha` for Cargo version `0.1.0`. The URLs are placeholders until an owner creates that release. The workflow never creates tags, drafts or releases.

Before publishing, get owner approval for the exact commit and visibility. Review the unsigned warning, notices and test results. Confirm a clean install from the Windows ZIP. Attach that ZIP, its checksum and `scripts/install.ps1` from the tested commit, then review the generated notes and download access. Keep the release marked as a prerelease.
