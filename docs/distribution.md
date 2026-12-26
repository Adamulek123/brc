# Install BRC

**Windows x64 · unsigned alpha**. Linux x64 test kits are also available to testers. Review the [known limitations](release-readiness.md). Static GLBs only need the prebuilt kit. To import a trusted Blender scene, install Blender 4.5 too.

## Private and offline installs

Obtain the files from the maintainer or download the matching `brc-windows-x86_64` or `brc-linux-x86_64` artifact from a successful full [CI run](../.github/workflows/ci.yml) while signed in. Extract the outer artifact. Keep the two files below together and leave the inner archive packed.

| Platform | Files | Run in that folder |
| --- | --- | --- |
| Windows x64 | `get.ps1` and `brc-0.1.0-windows-x86_64.zip` | `.\get.ps1` in Windows PowerShell 5.1 or PowerShell 7 |
| Linux x64 | `get.sh` and `brc-0.1.0-linux-x86_64.tar.gz` | `sh get.sh` |

Run as a regular user. Review the installer first. It checks the archive against the SHA-256 built into the script, tests the executable and activates it under `~/.brc/bin`. It keeps older versions. The checksum detects a mismatched archive. It cannot authenticate the installer itself.

Windows adds the launcher to your user PATH and the current PowerShell session. For Linux, add this line to your shell profile and run it once in the current terminal.

```sh
export PATH="$HOME/.brc/bin:$PATH"
```

Check the installation with `brc doctor --json`, then [convert your first model](quickstart.md). An MCP host can use the absolute native executable path the installer prints. That path stays on the same version across upgrades.

**Updates and rollback** work the same way. Run the desired release's installer again with its matching archive. No automatic downloads occur during conversion. Set `BRC_HOME` to an absolute, private folder for a separate installation. With a custom folder Windows leaves the persistent PATH alone.

**Manual install** if scripts are restricted or you prefer a portable copy. Verify the archive against an independently trusted SHA-256 with `Get-FileHash` or `sha256sum`, extract it into a new directory and run `.\brc.exe` or `./brc` there. Keep the whole directory together. The offline guide is `START.md`.

## Public release commands

These URLs require a published, public release. Use the private instructions above until then. Run downloaded code only if you trust the release. You can also save and inspect the script before running it.

```powershell
irm https://github.com/Adamulek123/brc/releases/download/v0.1.0-alpha/get.ps1 | iex
```

For a published Linux test kit, use `curl` with the standard Ubuntu shell tools, GNU tar, gzip, diff and sha256sum.

```sh
curl -fsSL https://github.com/Adamulek123/brc/releases/download/v0.1.0-alpha/get.sh | sh
```

## Install from source

From a trusted checkout on Windows or Linux x64, run `python scripts/kit.py --build` with Python 3.11+, Cargo and a C++ toolchain. Use `python3` on Linux if needed. The first build downloads locked dependencies. Windows also needs PowerShell 7. Linux needs `sh`, `tar` and `sha256sum`.

The command builds, packages and installs a versioned kit. Run the returned launcher directly or add its parent directory (`~/.brc/bin` by default) to PATH once. Run `brc doctor --json` from the asset project. To update, check out a reviewed revision and repeat the command. Use `--home PATH` for an isolated install. The locally computed digest checks the archive during installation and identifies the rollback version. It cannot authenticate the checkout.

The optional developer helper also supports `python scripts/kit.py --list` and `python scripts/kit.py --use PREVIOUS_SHA256` for installed versions. A custom build or DLL host can set `BRC_ROOT` to a trusted kit or checkout containing `blender/scene_export.py`. Avoid pointing it to an input folder.

## Test a local Linux build

Tested on Ubuntu 24.04 x86-64 under WSL2. Use a Linux checkout with LF line endings, Rust 1.97.1, a C++ toolchain (`build-essential` on Ubuntu), Python 3.11+, `tar` and `sha256sum`. Run as a regular user in a writable checkout. The separate target folder keeps Linux archives out of the Windows release directory. Choose a new install directory and run name for each check.

```sh
set -eu
export CARGO_TARGET_DIR="$PWD/target/linux-check"
cargo build --locked --release --bin brc
python3 scripts/package.py
python3 scripts/test_bootstrap.py "$CARGO_TARGET_DIR/dist"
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
python scripts/test_bootstrap.py target/dist
$kit = 'target/dist/brc-0.1.0-windows-x86_64.zip'
$hash = (Get-Content "$kit.sha256").Split(' ')[0]
./scripts/install.ps1 $kit $hash
python scripts/test_kit.py brc-kit/brc.exe
python scripts/test_distribution.py brc-kit
python scripts/release.py target/dist --repo Adamulek123/brc
```

Rebuild after source changes. The packager checks the executable version against Cargo and derives the CPU label from the binary. It writes the ZIP, checksum and digest-pinned installer and prints JSON with the archive path, SHA-256 and size. Fixed metadata and sorted entries avoid changing the ZIP just because source timestamps differ. This does not guarantee bit-identical compiler builds.

Kits include the MIT [license](../LICENSE), [third-party notices](../THIRD_PARTY_NOTICES.md), the complete `notices/` directory, the [agent skill](agents.md#install-the-brc-skill) and [offline documentation](README.md). The allowlist excludes fixtures, local assets, caches, captures, benchmark runs, host DLLs and development scripts. Packaged guides label checkout-only references.

## Release process

The [workflow](../.github/workflows/ci.yml) runs with read-only repository permissions. Pull requests and pushes to main build, package and install both native kits with faster code generation. They run Rust checks, offline tests, CLI, JSON Lines and MCP examples, then score the smoke fixtures. No Blender download, remote corpus or redistributable build is needed for this path.

1. For a candidate, update Cargo.toml and Cargo.lock together. Review the changelog and outstanding visual failures. Use **Run workflow** with **benchmark** to rehearse, or **upload_kit** on main to also retain installation artifacts. Both request full release settings.
2. With owner approval, tag the exact commit `v<Cargo version>-alpha` (for example `v0.1.0-alpha`). A version tag runs the full suite and saves unsigned kits. No workflow creates tags or publishes releases.
3. Check both jobs. Full runs add all preview fixtures, worker and pack tests, pinned Blender 4.5.17, native import and retention checks, library inputs and both manual and automatic 600-build mobile matrices. Linux runs the more expensive [30-prop visual checks](showcase/mobile.md#visual-checks) once. A missing input, changed selection or new unsupported prop blocks approval. Six known failures remain visible. Inspect their metrics before approval. Run the independent suite locally with `--require-all` to reject any missed selection.
4. Save the reports, archive digests and installer files before artifacts expire in seven days. Only promote a fully successful workflow. A single platform can finish while the other is still running. Treat Linux as a test kit during the Windows alpha. Studio and phone validation remain separate.

`scripts/release.py` checks the exact Windows x64 ZIP, checksum and generated installer, PE architecture, ZIP integrity and the bundled files against the checkout. It checks the archived executable against `target/release/brc.exe` or the file supplied via `--exe`. It writes proposed notes to stdout. The proposed tag is `v0.1.0-alpha` for Cargo version `0.1.0`. The URLs are placeholders until an owner creates that release. The workflow never creates tags, drafts or releases.

Before publishing, get owner approval for the exact commit and visibility. Review the unsigned warning, notices and test results. Confirm a clean install from the Windows ZIP. Attach that ZIP, its checksum, the matching generated `target/dist/get.ps1` and `scripts/install.ps1` from the tested commit, then review the generated notes and download access. Keep the release marked as a prerelease.
