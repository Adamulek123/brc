# Build and install BRC

## Install a specific release

Once a maintainer publishes a prerelease, open that tag in the repository's GitHub Releases. Choose the archive matching your operating system and CPU. Download and review the attached `install.ps1` (Windows) or `install.sh` (Linux and macOS). From the folder containing that script, **copy the one command for your platform from the release notes**. It includes the exact archive URL and SHA-256 for that tag. No checkout, Rust or Python is required.

The installer fetches the archive over HTTPS, checks its digest, extracts it into a new `brc-kit` directory and runs `brc --version`. Append a different, unused directory name to the command to change the destination. The installer leaves PATH unchanged. Use a writable folder and follow your machine's script execution policy. If scripts are restricted, verify the archive with your platform's SHA-256 utility and extract it manually.

Check that you trust the repository and release before running any code. A checksum from the same release detects download corruption but cannot authenticate the publisher. For independent verification, compare with a digest from a separately trusted channel. The kits are unsigned.

Open `brc-kit/START.md`. Keep the executable, `blender/` bridge and guides together. Run `./brc-kit/brc doctor --json` on Unix or `.\brc-kit\brc.exe doctor --json` in PowerShell. Use the absolute executable path from your asset workspace or add the kit to PATH yourself. The same binary runs the CLI, JSON Lines worker and MCP server. The [agent guide](agents.md#install-the-brc-skill) covers the optional bundled skill.

Supported static GLBs need no other software. For trusted .blend scenes, install Blender 4.5 and set `BLENDER` to its executable if discovery fails. A custom build or DLL host can set `BRC_ROOT` to a trusted kit or checkout containing `blender/scene_export.py`. Avoid pointing it to an input folder. Studio validation is separate.

## Build from a checkout

Install stable Rust with Cargo, Python 3.11+ for packaging and a C++ toolchain for meshoptimizer. Use a developer shell with MSVC on Windows, a C++ build toolchain on Linux or the Xcode command line tools on macOS. Run from the repository root.

```sh
cargo build --release --locked --bin brc
python scripts/package.py
```

The packager reads the existing native release binary under `target/release`, checks its version against Cargo and writes a ZIP on Windows or tar.gz on Unix under `target/dist`. Both paths honor `CARGO_TARGET_DIR`. Rebuild after source changes. The script prints JSON with the archive path, SHA-256 and size. Each archive has a sibling `.sha256` file.

Kits include the MIT [license](../LICENSE), [third-party notices](../THIRD_PARTY_NOTICES.md), the complete `notices/` directory and [portable skill](../skills/brc/SKILL.md). The allowlist excludes fixtures, local assets, caches, captures, benchmark runs, host DLLs and development scripts. Packaged guides label checkout-only references.

### Install a local build

The same helpers accept a local file or direct HTTPS archive URL, SHA-256 and optional fresh directory. These examples check consistency with a locally generated checksum. Use the actual filename from the package output.

```sh
kit=target/dist/brc-0.1.0-linux-x86_64.tar.gz
sh scripts/install.sh "$kit" "$(cut -d' ' -f1 "$kit.sha256")"
python scripts/test_distribution.py brc-kit
```

```powershell
$kit = 'target/dist/brc-0.1.0-windows-x86_64.zip'
$hash = (Get-Content "$kit.sha256").Split(' ')[0]
./scripts/install.ps1 $kit $hash
python scripts/test_distribution.py brc-kit
```

## Prepare a draft prerelease

The [CI workflow](../.github/workflows/ci.yml) builds and tests on Windows, Linux and macOS runners, checks the pinned preview corpus and exercises the installed kit on generated inputs. Manual runs also measure public models on Linux. CI artifacts expire after seven days.

Only a pushed tag matching `v` plus the Cargo package version exactly (currently `v0.1.0`) can create a draft. The prerelease flag lives on the GitHub release. A mismatched `v*` tag fails verification. Branches, pull requests and manual runs cannot create releases.

After all native jobs succeed, a separate job downloads the tested artifacts from the same run. It requires exactly one kit per OS with a matching checksum, then creates an unpublished GitHub prerelease with the six files and two installers. The notes use the actual GitHub repository, tag, filenames and hashes. No package is published automatically.

Before publishing manually, review the tag and commit, notices, release notes, checksums and signing policy. Confirm installation on clean machines for the listed CPUs. If an upload failed, inspect the draft for missing assets before retrying. The workflow never replaces a release.
