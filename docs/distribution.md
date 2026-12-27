# Install BRC

**Windows x64 · unsigned alpha**. Linux x64 test kits are also available to testers. Review the [known limitations](release-readiness.md). Static GLBs only need the prebuilt kit. To import a trusted Blender scene, install Blender 4.5 too.

## Private and offline installs

On Windows, get **brc-setup.ps1** from the maintainer or the Windows artifact of a successful full [CI run](../.github/workflows/ci.yml). Keep just this file. It includes the kit. Use a trusted copy and run it from its folder in Windows PowerShell 5.1 or PowerShell 7.

```powershell
.\brc-setup.ps1
brc doctor --json
```

If your policy blocks scripts, use the manual install below. The smaller installers also work offline if you keep the matching archive beside them.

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

**Updates and rollback.** Run the new release's installer to update. On Windows, run `brc-rollback.ps1` to switch back offline. Run it again to return to the newer build. The launcher tracks the last two managed kits. Each distinct kit and its ZIP stay under `~/.brc/kits` and `~/.brc/archives` for integrity checks. If an older install has no saved ZIP, or on Linux, rerun the installer for the desired version. Conversion never checks for updates. Set `BRC_HOME` to an absolute, private folder for a separate installation. With a custom folder Windows leaves the persistent PATH alone.

## Portable install on restricted Windows machines

If PowerShell blocks scripts, ask for the **separate Windows ZIP** and confirm its SHA-256 with the maintainer through a trusted channel. The single-file installer alone needs permission to run scripts. Leave the execution policy unchanged.

Open PowerShell in the download folder. Replace the placeholder with the 64-digit hash and paste the entire block. It uses Windows `tar.exe` and creates a fresh folder only after the checksum matches.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $zip = 'brc-0.1.0-windows-x86_64.zip'
    $expected = 'PASTE_TRUSTED_SHA256_HERE'
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $expected) {
        throw 'Unexpected BRC archive'
    }
    New-Item -ItemType Directory -Path .\brc-portable | Out-Null
    & "$env:SystemRoot\System32\tar.exe" -xf $zip -C .\brc-portable
    if ($LASTEXITCODE) { throw 'BRC extraction failed' }
    .\brc-portable\brc.exe --version
}
```

Keep the extracted folder together. After the version prints, save the full executable path while still in the download folder.

```powershell
$brc = (Get-Item -LiteralPath .\brc-portable\brc.exe).FullName
```

In the same PowerShell window, use `Set-Location` to switch to your **asset project** so BRC reads its `brc.json`. Replace `prop.glb` with your model. Quote the model path if it contains spaces.

```powershell
& $brc optimize prop.glb --target roblox-mobile --json
```

Use the same executable for [verification and preview](quickstart.md). Neither needs a PowerShell script or a PATH change.

For portable Linux use, verify the archive with `sha256sum`, extract it into a new folder and run `./brc` there. Both kits include `START.md`.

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

The `--run ID --sha256 HASH` option uses GitHub CLI to download a kit from `Adamulek123/brc`. It accepts successful CI runs triggered manually on `main` or by pushing an alpha tag. For a fork, use `--build` above or install a trusted archive with `python scripts/kit.py --archive PATH --sha256 HASH`. Verify the archive digest independently.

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
python scripts/release.py target/dist --repo Adamulek123/brc --setup target/brc-setup.ps1
```

Rebuild after source changes. The packager checks the executable version against Cargo and derives the CPU label from the binary. It writes the ZIP, checksum and digest-pinned installer and prints JSON with the archive path, SHA-256 and size. Fixed metadata and sorted entries avoid changing the ZIP just because source timestamps differ. This does not guarantee bit-identical compiler builds.

Kits include the MIT [license](../LICENSE), [third-party notices](../THIRD_PARTY_NOTICES.md), the complete `notices/` directory, the [agent skill](agents.md#install-the-brc-skill) and [offline documentation](README.md). The allowlist excludes fixtures, local assets, caches, captures, benchmark runs, host DLLs and development scripts. Packaged guides label checkout-only references.

## Release process

During alpha, aim for a release every two weeks if there are useful changes. Ship urgent data-loss or installer fixes sooner. Skip a release when verification is incomplete. Publication stays manual.

| Event | [Workflow](../.github/workflows/ci.yml) |
| --- | --- |
| PR into main or manual run with no options | One Linux job checks formatting, offline reports, a debug build, project policies and the pinned preview smoke set. |
| Merge into main | No second run. Keep [local checks](../CONTRIBUTING.md#local-checks) with the PR. |
| Manual `benchmark` or `upload_kit` | Full Windows and Linux integration, including prebuilt installation and independent asset checks. Only `upload_kit` on main retains kits. |
| Version tag | Full matrix and unsigned candidate kits. The owner reviews both jobs before publishing. |

1. Update Cargo.toml and Cargo.lock together. Review the changelog and outstanding visual failures. For a rehearsal use **Run workflow** with **benchmark** or **upload_kit**. Record the exact SHA. A skipped job or an exhausted Actions allowance leaves that platform unverified.
2. With owner approval, tag the exact commit `v<Cargo version>-alpha` (for example `v0.1.0-alpha`). A version tag runs the full suite and saves unsigned kits. No workflow creates tags or publishes releases.
3. Check both jobs. Full runs add all preview fixtures, worker and pack tests, pinned Blender 4.5.17, native import and retention checks, library inputs and both manual and automatic 600-build mobile matrices. Linux runs the more expensive [30-prop visual checks](showcase/mobile.md#visual-checks) once. A missing input, changed selection or new unsupported prop blocks approval. Six known failures remain visible. Inspect their metrics before approval. Run the independent suite locally with `--require-all` to reject any missed selection.
4. Save the reports, archive digests and installer files before artifacts expire in seven days. Only promote a fully successful workflow. A single platform can finish while the other is still running. Treat Linux as a test kit during the Windows alpha. Studio and phone validation remain separate.

`scripts/release.py` checks the exact Windows x64 ZIP, checksum and generated installer, PE architecture, ZIP integrity and the bundled files against the checkout. It checks the archived executable against `target/release/brc.exe` or the file supplied via `--exe`. It writes proposed notes to stdout. The proposed tag is `v0.1.0-alpha` for Cargo version `0.1.0`. The URLs are placeholders until an owner creates that release. The workflow never creates tags, drafts or releases.

Before publishing, get owner approval for the exact commit and visibility. Review the unsigned warning, notices and test results. Confirm a clean install from the Windows ZIP. Attach the tested single-file `target/brc-setup.ps1`, that ZIP, its checksum, the matching generated `target/dist/get.ps1` and `scripts/install.ps1` from the tested commit, then review the generated notes and download access. Keep the release marked as a prerelease.
