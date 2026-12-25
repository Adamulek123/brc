"""Audit one Windows x64 alpha and print draft notes. No network or tag writes."""

import argparse
import hashlib
import os
import re
import zipfile
from pathlib import Path

from package import REPO, TAG, VERSION, bootstrap, windows_arch, windows_contents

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


def notes(repo, tag, kits):
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("Expected GitHub owner/repository")
    base = f"https://github.com/{repo}/releases/download/{tag}"
    digest = kits[ARCHIVE]
    return f"""**Windows x64 only · unsigned alpha**

For trusted static props. Review transparency, fine lettering and engraving in
[known limitations](https://github.com/{repo}/blob/{tag}/docs/release-readiness.md).
The stained-glass lamp still loses fine metalwork.
Studio simulations do not establish physical phone performance.

From PowerShell on Windows x64, run the [installer]({base}/get.ps1)
if you trust this public release. No Python, Rust or administrator rights required.

```powershell
irm {base}/get.ps1 | iex
```

For private or offline use, save get.ps1 alongside the ZIP and run
`./get.ps1`. For manual verification, download and review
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
    args = parser.parse_args()
    if not args.repo:
        parser.error("Provide --repo OWNER/REPOSITORY or GITHUB_REPOSITORY")
    exe = args.exe or args.directory.parent / "release" / "brc.exe"
    print(notes(args.repo, args.tag, verify(args.tag, args.directory, exe, args.repo)))
