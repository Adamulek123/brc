"""Audit one Windows x64 alpha and print draft notes. No network or tag writes."""

import argparse
import base64
import hashlib
import os
import zipfile
from pathlib import Path

from package import (
    REPO,
    TAG,
    VERSION,
    bootstrap,
    release_base,
    windows_arch,
    windows_contents,
)

ARCHIVE = f"brc-{VERSION}-windows-x86_64.zip"


def verify(tag, directory, executable=None, repo=REPO):
    if tag != TAG:
        raise ValueError(f"Expected tag {TAG}, got {tag!r}")
    kit = directory / ARCHIVE
    checksum = directory / (ARCHIVE + ".sha256")
    installer = directory / "get.ps1"
    if {p.name for p in directory.iterdir()} != {
        kit.name,
        checksum.name,
        installer.name,
    } or any(p.is_symlink() or not p.is_file() for p in (kit, checksum, installer)):
        raise ValueError(f"Expected only {kit.name}, its checksum and get.ps1")
    digest = hashlib.sha256(kit.read_bytes()).hexdigest()
    if checksum.read_text("ascii") != f"{digest}  {kit.name}\n":
        raise ValueError(f"Invalid checksum for {kit}")
    if installer.read_bytes() != bootstrap(kit.name, digest, repo)[1]:
        raise ValueError("Installer does not match the reviewed template and ZIP")
    expected = windows_contents()
    with zipfile.ZipFile(kit) as archive:
        if sorted(archive.namelist()) != sorted([*expected, "brc.exe"]):
            raise ValueError("Unexpected, missing or duplicate ZIP entry")
        for name, data in expected.items():
            if (
                archive.getinfo(name).file_size != len(data)
                or archive.read(name) != data
            ):
                raise ValueError(f"Kit file differs from source checkout: {name}")
        with archive.open("brc.exe") as binary:
            if windows_arch(binary) != "x86_64":
                raise ValueError("This alpha supports Windows x64 only")
        if executable is not None:
            with archive.open("brc.exe") as binary, executable.open("rb") as built:
                if (
                    hashlib.file_digest(binary, "sha256").digest()
                    != hashlib.file_digest(built, "sha256").digest()
                ):
                    raise ValueError("Archived binary differs from the release build")
        if archive.testzip() is not None:
            raise ValueError("Corrupt ZIP entry")
    return {kit.name: digest}


def windows_setup(directory, digest, repo):
    """Combine the reviewed installer and its pinned archive for offline use."""
    _, script = bootstrap(ARCHIVE, digest, repo)
    payload = base64.b64encode((directory / ARCHIVE).read_bytes())
    return script.rstrip() + b" -payload '" + payload + b"'\n"


def notes(repo, tag, kits):
    base = release_base(repo, tag)
    digest = kits[ARCHIVE]
    return f"""**Windows x64 only · unsigned alpha**

For trusted static props. Review transparency, fine lettering and engraving in
[known limitations](https://github.com/{repo}/blob/{tag}/docs/release-readiness.md).
The stained-glass lamp still loses fine metalwork. Clock glass can appear opaque in Studio.
Studio simulations do not establish physical phone performance.

From PowerShell on Windows x64, run the [installer]({base}/get.ps1)
if you trust this public release. No Python, Rust or administrator rights required.

```powershell
irm {base}/get.ps1 | iex
```

Build with `brc optimize prop.glb --json`. Verify the selected file with
`brc verify PATH --json`. Importing `result.selected.glb` in Studio can create
cloud assets even with **Upload to Roblox** unchecked.

For a [local preview](https://github.com/{repo}/blob/{tag}/docs/local-preview.md),
run `brc optimize prop.glb --format module --json`. Verify `result.selected.module`,
then run `brc preview PATH --json` with that module path.

For offline use download [brc-setup.ps1]({base}/brc-setup.ps1) and run
`./brc-setup.ps1`. It includes the kit. To switch back after an update,
run `brc-rollback.ps1`.

If PowerShell blocks scripts, download the [standalone ZIP]({base}/{ARCHIVE})
and follow the [portable instructions](https://github.com/{repo}/blob/{tag}/docs/distribution.md#portable-install-on-restricted-windows-machines).
Confirm the SHA-256 with the maintainer before extraction.

For manual verification with scripts enabled, download and review
[install.ps1]({base}/install.ps1) and use a fresh destination.

```powershell
./install.ps1 '{base}/{ARCHIVE}' '{digest}'
```

For a private release, download the ZIP while signed in and replace the URL
with its local path. Verify the checksum against an independently trusted
source. Keep the kit together and open `brc-kit/START.md`."""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument(
        "--exe", type=Path, help="Override the local release build path"
    )
    parser.add_argument("--tag", default=TAG)
    parser.add_argument("--setup", type=Path, help="Write a new offline Windows installer outside the kit folder")
    args = parser.parse_args()
    if not args.repo:
        parser.error("Provide --repo OWNER/REPOSITORY or GITHUB_REPOSITORY")
    exe = args.exe or args.directory.parent / "release" / "brc.exe"
    kits = verify(args.tag, args.directory, exe, args.repo)
    if args.setup:
        if args.setup.resolve().is_relative_to(args.directory.resolve()):
            parser.error("--setup must be outside the kit folder")
        setup = windows_setup(args.directory, kits[ARCHIVE], args.repo)
        with args.setup.open("xb") as file:
            file.write(setup)
    print(notes(args.repo, args.tag, kits))
