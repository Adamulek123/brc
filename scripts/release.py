"""Verify the native CI downloads and prepare draft notes. No network access."""

import hashlib
import os
import re
import sys
from pathlib import Path

from package import VERSION


def verify(tag, directory):
    if tag != f"v{VERSION}":
        raise ValueError(f"Expected tag v{VERSION}, got {tag!r}")

    kits = {}
    for system in ("windows", "linux", "macos"):
        suffix = ".zip" if system == "windows" else ".tar.gz"
        prefix = f"brc-{VERSION}-{system}-"
        matches = list(directory.glob(f"{prefix}*{suffix}"))
        if len(matches) != 1:
            raise ValueError(f"Expected one {system} archive, found {len(matches)}")
        kit = matches[0]
        arch = kit.name[len(prefix) : -len(suffix)]
        if arch not in {"x86_64", "aarch64"}:
            raise ValueError(f"Unexpected architecture: {kit}")
        digest = hashlib.sha256(kit.read_bytes()).hexdigest()
        checksum = directory / (kit.name + ".sha256")
        if checksum.read_text("ascii") != f"{digest}  {kit.name}\n":
            raise ValueError(f"Invalid checksum for {kit}")
        kits[kit.name] = digest
    expected = set(kits) | {name + ".sha256" for name in kits}
    if {path.name for path in directory.iterdir()} != expected:
        raise ValueError("Unexpected files in release artifacts")
    return kits


def notes(repo, tag, kits):
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("Expected GitHub owner/repository")
    base = f"https://github.com/{repo}/releases/download/{tag}"
    lines = [
        (
            f"Download and review [install.ps1]({base}/install.ps1) for Windows or "
            f"[install.sh]({base}/install.sh) for Linux and macOS. From its folder, "
            "run the command for your platform. Use a fresh destination."
        ),
    ]
    for name, digest in kits.items():
        shell, command = (
            ("powershell", "./install.ps1")
            if name.endswith(".zip")
            else ("sh", "sh ./install.sh")
        )
        lines.append(
            f"### {name}\n\n```{shell}\n{command} '{base}/{name}' '{digest}'\n```"
        )
    lines.append(
        "Keep the kit together and open `brc-kit/START.md`. These builds are unsigned."
    )
    return "\n\n".join(lines)


if __name__ == "__main__":
    tag = os.environ["GITHUB_REF_NAME"]
    kits = verify(tag, Path(sys.argv[1]))
    print(notes(os.environ["GITHUB_REPOSITORY"], tag, kits))
