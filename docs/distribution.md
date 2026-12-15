# Build and install BRC

Ship a versioned native archive. Keep the executable, trusted Blender bridge and core guides together. A user with a supported GLB needs none of the build tools. A .blend user also needs Blender 4.5. Use the same binary for the CLI, JSON Lines worker and MCP server.

## From a checkout

Install stable Rust with Cargo and a C++ toolchain for meshoptimizer. Use a developer shell with MSVC on Windows, a C++ build toolchain on Linux or the Xcode command line tools on macOS. Run from the repository root.

```sh
cargo build --release --locked --bin brc
./target/release/brc --capabilities --json
python scripts/package.py
```

Packaging needs Python 3.11+ on the build machine. The package script takes the existing native release binary, so rebuild after source changes. The ZIP on Windows and tar.gz on Unix are named by version, OS and CPU. The script prints a JSON object with archive path, SHA-256 and size. The allowlist excludes fixtures, local assets, caches, captures, benchmark runs, host DLLs and development scripts.

Use the archive only on its matching platform. Keep the extracted directory together. Put it on PATH or specify the executable's absolute path. A custom build location or embedded DLL host can set BRC_ROOT to the trusted kit or checkout containing blender/scene_export.py. Avoid pointing it to an input folder. Set BLENDER to a Blender 4.5 executable to override discovery. Studio validation is a separate workflow.

## From an archive

There is no public release URL yet. These helpers take a local file or a direct HTTPS archive URL and an independently trusted SHA-256 digest. Use a new destination. The local examples check consistency with a locally generated checksum. A checksum downloaded from the same untrusted origin cannot establish authenticity.

```sh
kit=target/dist/brc-0.1.0-linux-x86_64.tar.gz
sh scripts/install.sh "$kit" "$(cut -d' ' -f1 "$kit.sha256")" brc-kit
./brc-kit/brc --capabilities --json
```

```powershell
$kit = 'target/dist/brc-0.1.0-windows-x86_64.zip'
$hash = (Get-Content "$kit.sha256").Split(' ')[0]
./scripts/install.ps1 $kit $hash brc-kit
./brc-kit/brc.exe --capabilities --json
```

When a release exists, substitute the trusted release address and digest. The shell installer uses curl, verifies the archive, then extracts it. The PowerShell helper uses Invoke-WebRequest. Neither runs downloaded installer text or modifies the user's PATH. Users without scripts can verify the archive with their platform's hash utility, unpack and read START.md.

## Release boundary

The [CI workflow](../.github/workflows/ci.yml) builds and tests on Windows, Linux and macOS runners, checks the pinned preview corpus, then exercises the installed kit on a generated GLB outside the checkout. The optional manual run also measures four hash-verified public models on Linux. Artifacts expire after seven days. The workflow does not create releases.

Before public distribution the owner still needs to choose a project license, review third-party and asset notices, select the repository and release location, run the native jobs, verify runtime dependencies on clean machines and approve release signing. Keep the benchmark corpus and its separate asset terms in the checkout. No license is granted by this packaging recipe.
