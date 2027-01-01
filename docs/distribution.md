# Install BRC

Download [BRC v0.3.0-alpha](https://github.com/Adamulek123/brc/releases/tag/v0.3.0-alpha). If a download is unavailable, [build from source](#install-from-source).

Choose Windows x64 for a local Studio workflow. The Linux x64 test kit can prepare and verify files offline for transfer to a Studio machine.

The kits are unsigned. Run only installers you trust, as a regular user. Static GLBs need only the kit. For trusted `.blend` files, install Blender 4.5 too. Review the [known limitations](release-readiness.md).

## Windows x64

Download [brc-setup.ps1](https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/brc-setup.ps1). It includes the entire kit and works offline. Run it from its folder in Windows PowerShell 5.1 or PowerShell 7. If scripts are blocked, use the [portable ZIP](#portable-install-on-restricted-windows-machines).

```powershell
.\brc-setup.ps1
```

Alternatively, this command downloads and runs the installer immediately.

```powershell
irm https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/get.ps1 | iex
```

Both installers add `brc` to your user PATH and the current PowerShell session.

## Linux x64 test kit

Use `curl` and standard Ubuntu tools including GNU tar, gzip, diff and sha256sum. The first line downloads and runs the installer. Add the second line to your shell profile for future sessions.

```sh
curl -fsSL https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/get.sh | sh
export PATH="$HOME/.brc/bin:$PATH"
```

For portable use, download [`brc-0.3.0-linux-x86_64.tar.gz`](https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/brc-0.3.0-linux-x86_64.tar.gz), check its [SHA-256](#offline-installs-and-updates) with `sha256sum` and extract it into a new folder. Use the absolute path to `brc` from your asset project.

## Check the installation

Run `brc doctor --json` from your asset project. For v0.3.0-alpha, expect `result.version` to be `0.3.0` and `result.native_glb` to be `true`. A missing Blender executable is fine for static GLBs. To test a build, [convert and verify a model](quickstart.md).

The bundled guides still describe 0.3.0 as a preview. For a fresh install, use the [v0.3.0-alpha release page](https://github.com/Adamulek123/brc/releases/tag/v0.3.0-alpha) instead of the older 0.2.2 links in those guides.

For an [MCP host](agents.md), use the absolute native executable path the installer prints. That path stays on the same version across upgrades.

## Offline installs and updates

Before updating a script, check the [changelog](../CHANGELOG.md). After installation, update any [MCP host](agents.md) that should use the new native executable and restart its BRC process.

For an offline install with the smaller scripts, keep both files from the same kit together. Compare their SHA-256 hashes with a trusted copy of [SHA256SUMS](https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/SHA256SUMS).

| Platform | Files | Run in that folder |
| --- | --- | --- |
| Windows x64 | [`get.ps1`](https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/get.ps1) and [`brc-0.3.0-windows-x86_64.zip`](https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/brc-0.3.0-windows-x86_64.zip) | `.\get.ps1` in Windows PowerShell 5.1 or PowerShell 7 |
| Linux x64 | [`get.sh`](https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/get.sh) and [`brc-0.3.0-linux-x86_64.tar.gz`](https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/brc-0.3.0-linux-x86_64.tar.gz) | `sh get.sh` |

Each installer checks the archive against its built-in SHA-256, tests the executable and activates it under `~/.brc/bin`. The checksum detects a mismatched archive. It cannot authenticate the installer itself.

Run the desired version's installer to update or switch back. Conversion never checks for updates. On Windows, `brc-rollback.ps1` switches between the last two managed kits offline if both ZIPs are cached. Windows keeps kits in `~/.brc/kits` and ZIPs in `~/.brc/archives`.

For a separate installation, set `BRC_HOME` to an absolute, private folder. With a custom folder Windows leaves the persistent PATH alone.

## Portable install on restricted Windows machines

Download the separate Windows ZIP, [`brc-0.3.0-windows-x86_64.zip`](https://github.com/Adamulek123/brc/releases/download/v0.3.0-alpha/brc-0.3.0-windows-x86_64.zip), and confirm its SHA-256 with the maintainer through a trusted channel. You can also use a trusted offline copy. Leave the execution policy unchanged.

Put just one BRC Windows x64 ZIP in the download folder and open PowerShell there. Replace the placeholder with the 64-digit hash and paste the entire block. It uses Windows `tar.exe` and creates a fresh folder only after the checksum matches.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $kits = @(Get-ChildItem -File -Filter 'brc-*-windows-x86_64.zip')
    if ($kits.Count -ne 1) { throw 'Expected one BRC Windows x64 ZIP' }
    $zip = $kits[0].FullName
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
& $brc optimize prop.glb --target roblox-mobile --format auto --json
```

Use the same executable for [verification and preview](quickstart.md). Neither needs a PowerShell script or a PATH change.

## Build local Studio plugins

### Install a prebuilt plugin

Both 0.3.0 kits carry local Studio plugins in `plugins/` beside the native executable. For a managed install, open the executable's folder printed by setup. The launcher lives separately in `bin/`. If you still use 0.2.2, [build Pivots and Sync from their source projects](#build-from-a-source-project).

1. Check the [archive digest](#offline-installs-and-updates) and use a fresh extraction. Plugins run code in the editor. Only use files from a trusted kit.
2. Pick the `.rbxmx` files you need below. From Linux, transfer those files to the Studio machine. You can compare SHA-256 before and after transfer with `sha256sum` and PowerShell's `Get-FileHash`.
3. Open Studio's **Plugins Folder**, close Studio, copy the files there and restart Studio. Check the toolbar in Edit mode in a disposable local place copy. Keep plugins outside the place. No Python, Rojo, server or upload is needed to install them.
4. To update, close Studio and replace the old copies. To uninstall, remove them while Studio is closed. BRC setup, updates and rollback leave Studio and its plugins alone.

- **BRCAudit.rbxmx** opens a [local asset review](studio-audit.md) from **BRC Audit → Audit**. Check unknown costs and inspect the selection before applying any shadow change.
- **BRCPivots.rbxmx** needs an existing compatible import and the original [structured GLB](glb-structure.md#restore-imported-studio-pivots). Verify the file and digest first. Select the outer Model, choose **Preview pivots** and pick that file. Match the printed SHA-256, inspect Output, then choose **Apply pivots**. Preview again and check Undo. This changes nested Model pivots only. It cannot merge split mesh references.
- **BRCSync.rbxmx** needs existing templates and a [verified delivery](project.md#deliver-a-folder-for-studio). In 0.3.0, run `brc sync Import1/handoff.json --out Review1 --json` in the asset project, then use `Review1/sync.json`. Follow the [index and placement checks](../studio/Sync/README.md#prepare-a-local-index). Missing templates block the operation.

Skip Studio's 3D Importer for these workflows. It can create cloud assets even with **Upload to Roblox** unchecked. The kit also includes the [wind sign example](wind-sign.md) and standalone client profilers under `review/`. Managed capture scripts and developer test fixtures require the source checkout.

### Build from a source project

Both 0.3.0 kits also include source projects for [Audit](../studio/Audit/default.project.json), [Pivots](../studio/Pivots/default.project.json) and [Sync](../studio/Sync/default.project.json). To rebuild them, have Rojo 7.6.1 on PATH before going offline. The older 0.2.2 kits include only the Pivots and Sync projects and require Python 3.11+ for [Sync index preparation](../studio/Sync/prepare.py).

Work in a writable folder outside the kit. Replace the placeholder with the folder containing the **native executable** and `studio`. For a managed installation, use the parent of the executable path printed during installation. The launcher in `bin` is separate. Pick a fresh output folder to keep the installed files intact.

**Windows PowerShell**

```powershell
$kit = (Resolve-Path -LiteralPath '<kit folder>').Path
New-Item -ItemType Directory -Path .\BRCPlugins -ErrorAction Stop | Out-Null
rojo build "$kit/studio/Pivots" -o .\BRCPlugins\BRCPivots.rbxmx
rojo build "$kit/studio/Sync" -o .\BRCPlugins\BRCSync.rbxmx
```

**Linux shell**

```sh
kit='/absolute/path/to/kit'
mkdir BRCPlugins &&
  rojo build "$kit/studio/Pivots" -o BRCPlugins/BRCPivots.rbxmx &&
  rojo build "$kit/studio/Sync" -o BRCPlugins/BRCSync.rbxmx
```

For Audit in 0.3.0, run `rojo build "$kit/studio/Audit" -o BRCPlugins/BRCAudit.rbxmx` in either shell. Check each build's exit status. [Install](#install-a-prebuilt-plugin) only successful builds.

For a release check, compare each rebuilt file with the same name under `plugins/` using SHA-256. The packager reads the exact flat script layout from the allowlisted sources and emits Rojo 7.6.1 XML using the Python standard library. The [candidate checks](#verify-a-local-candidate) inspect the installed script tree and compare every embedded source with the checkout.

## Install from source

Start in a trusted checkout with Python 3.11+, stable Rust and a C++ toolchain. Windows x64 also needs PowerShell 7. Linux x64 needs `sh`, `tar` and `sha256sum`. Use `python3` on Linux if needed.

```sh
python scripts/kit.py --build
```

The first build downloads locked dependencies. The command packages and installs BRC. Use the printed `launcher` path or add its folder (`~/.brc/bin` by default) to PATH. For an isolated install, add `--home PATH`. To update, check out a reviewed revision and repeat the command.

The `--run ID --sha256 HASH` option uses GitHub CLI to download a kit from `Adamulek123/brc`. It accepts successful CI runs triggered manually on `main` or by pushing an alpha tag. For a fork, use `--build` above or install a trusted archive with `python scripts/kit.py --archive PATH --sha256 HASH`. Verify the archive digest independently.

The optional developer helper also supports `python scripts/kit.py --list` and `python scripts/kit.py --use PREVIOUS_SHA256` for installed versions. A custom build or DLL host can set `BRC_ROOT` to a trusted kit or checkout containing `blender/scene_export.py`. Avoid pointing it to an input folder.

## Test a local Linux build

Tested on Ubuntu 24.04 x86-64 under WSL2. Use a Linux checkout with LF line endings, Rust 1.97.1, a C++ toolchain (`build-essential` on Ubuntu), Python 3.11+, `tar` and `sha256sum`. Run as a regular user in a writable checkout on a filesystem that honors Unix execute bits. Under WSL, prefer the Linux filesystem because a Windows mount can ignore `chmod` during the installer tests. The separate target folder keeps Linux archives out of the Windows release directory. Choose a new install directory and run name for each check.

```sh
set -eu
export CARGO_TARGET_DIR="$PWD/target/linux-check"
cargo build --locked --release --bin brc
python3 scripts/package.py
python3 scripts/test_bootstrap.py "$CARGO_TARGET_DIR/dist"
python3 scripts/release.py "$CARGO_TARGET_DIR/dist" --linux --repo Adamulek123/brc
kit="$CARGO_TARGET_DIR/dist/brc-0.3.0-linux-x86_64.tar.gz"
sh scripts/install.sh "$kit" "$(cut -d' ' -f1 "$kit.sha256")" brc-kit
python3 scripts/test_distribution.py brc-kit "$kit"
python3 scripts/test_quickstart.py brc-kit/brc
python3 scripts/test_compare_glb.py brc-kit/brc
python3 scripts/test_project.py brc-kit/brc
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
$kit = 'target/dist/brc-0.3.0-windows-x86_64.zip'
$hash = (Get-Content "$kit.sha256").Split(' ')[0]
./scripts/install.ps1 $kit $hash
python scripts/test_quickstart.py brc-kit/brc.exe
python scripts/test_compare_glb.py brc-kit/brc.exe
python scripts/test_project.py brc-kit/brc.exe
python scripts/test_kit.py brc-kit/brc.exe
python scripts/test_distribution.py brc-kit $kit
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

### Rehearse on main

Update Cargo.toml and Cargo.lock together. Review the [upgrade notes](../CHANGELOG.md) and [outstanding visual failures](release-readiness.md). After the changes merge, record the approved commit on `main`. To run both platforms and retain rehearsal kits, select **Run workflow** on `main` with **upload_kit** enabled, or use the [GitHub CLI](https://cli.github.com/manual/gh_workflow_run) once.

```sh
gh workflow run ci.yml --repo Adamulek123/brc --ref main -f upload_kit=true
```

Record the run URL. Confirm the event is `workflow_dispatch`, the workflow is `.github/workflows/ci.yml` and `head_sha` matches the approved commit. If the branch advanced, check which revision actually ran. A successful smoke job alone does not cover the release matrix.

Require **Verify windows x64** and **Verify linux x64** to succeed. A skipped platform or exhausted Actions allowance leaves it unverified. Full runs include all preview fixtures, worker and pack tests, pinned Blender 4.5.17, native import and retention checks, library inputs and manual and automatic 600-build mobile matrices. Linux also runs the [30-model visual checks](showcase/mobile.md#visual-checks) and [separate prop screen](production-props.md). Missing inputs, changed selections or new unsupported props block approval. Review measured failures even on green runs. Use `--require-all` on the independent suite to reject any missed selection.

### Collect the tagged build

With owner approval, tag the same tested commit `v<Cargo version>-alpha`. The tag triggers a fresh full matrix. Confirm the tag run's `push` event, tag, commit and both platform results. No workflow creates tags or publishes releases.

Save these four artifacts from the successful tag run within seven days. Record each artifact ID, SHA-256 and producing job. Benchmark uploads run even on failure. After a retry, select the IDs from the successful platform jobs' upload logs. Multiple attempts can leave several reports with the same name. Check each downloaded artifact ZIP against its own digest before extracting to a separate fresh directory.

| Artifact | Required contents |
| --- | --- |
| `brc-windows-x86_64` | `target/dist/` with ZIP, checksum and `get.ps1`, plus `scripts/install.ps1`, `target/brc-setup.ps1` and `release-notes.md` |
| `brc-linux-x86_64` | `target/dist/` with tarball, checksum and `get.sh`, plus `scripts/install.sh` and `release-notes-linux.md` |
| `benchmarks-windows-x86_64` | `library.json`, `packs.json`, `mobile.json`, `automatic.json` |
| `benchmarks-linux-x86_64` | Same four reports plus `production/report.json`, `props/report.json` and `details/regions.json` |

The workflow audits the tracked tree and runs `scripts/release.py` on each platform's distribution directory. The script checks the archive name, checksum, generated installer, x64 executable and bundled files against the checkout and release build. Use `--linux` for the Linux tarball, or `--setup PATH` to generate the Windows offline installer. Use `--exe PATH` to compare with a build outside the usual release directory.

### Verify the prerelease

Before publishing, get owner approval for the exact commit and visibility. Review the unsigned warning, notices and test results. Check each inner archive's SHA-256 against its sidecar. Retest clean installs on both platforms using the tag artifacts. Combine the two generated drafts (`release-notes.md` and `release-notes-linux.md`) with upgrade guidance and known failures. Keep Linux labeled as a test kit.

Prepare the same eleven attachments as [v0.2.2-alpha](https://github.com/Adamulek123/brc/releases/tag/v0.2.2-alpha). Include the common plugin instructions and safety limits once when combining the two drafts.

- Take the ZIP, tarball, both `.sha256` files, `get.ps1`, `get.sh`, `brc-setup.ps1`, `install.ps1` and `install.sh` from the successful tag run.
- Create `validation.json` from that run. Include the tag, commit, workflow URL, archive and binary hashes, report hashes, measured results, failures and scope of local checks. Exclude private paths and raw captures.
- Generate `SHA256SUMS` over the ten files above, including `validation.json`. Keep the release marked as a prerelease. Compare the published manifest to the local copy, then verify every fresh download against it before updating the advertised version.
