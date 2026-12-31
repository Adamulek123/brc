"""Audit one unsigned x64 kit and print draft notes. No network or tag writes."""

import argparse
import base64
import hashlib
import os
import stat
import tarfile
import zipfile
from pathlib import Path

from package import (
    REPO,
    TAG,
    VERSION,
    bootstrap,
    contents,
    release_base,
    windows_arch,
    windows_contents,
)

ARCHIVE = f"brc-{VERSION}-windows-x86_64.zip"
LINUX_ARCHIVE = f"brc-{VERSION}-linux-x86_64.tar.gz"


def check_files(tag, directory, repo, name, script):
    if tag != TAG:
        raise ValueError(f"Expected tag {TAG}, got {tag!r}")
    kit = directory / name
    checksum = directory / (name + ".sha256")
    installer = directory / script
    if {p.name for p in directory.iterdir()} != {
        kit.name,
        checksum.name,
        installer.name,
    } or any(p.is_symlink() or not p.is_file() for p in (kit, checksum, installer)):
        raise ValueError(f"Expected only {kit.name}, its checksum and {script}")
    digest = hashlib.sha256(kit.read_bytes()).hexdigest()
    if checksum.read_text("ascii") != f"{digest}  {kit.name}\n":
        raise ValueError(f"Invalid checksum for {kit}")
    if installer.read_bytes() != bootstrap(kit.name, digest, repo)[1]:
        raise ValueError("Installer does not match the reviewed template and archive")
    return kit, digest


def verify(tag, directory, executable=None, repo=REPO):
    kit, digest = check_files(tag, directory, repo, ARCHIVE, "get.ps1")
    expected = windows_contents()
    with zipfile.ZipFile(kit) as archive:
        for entry in archive.infolist():
            if entry.orig_filename != entry.filename or stat.S_IFMT(entry.external_attr >> 16) not in (
                0, stat.S_IFREG
            ):
                raise ValueError(f"Invalid ZIP entry: {entry.orig_filename!r}")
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


def verify_linux(tag, directory, executable, repo=REPO):
    kit, digest = check_files(tag, directory, repo, LINUX_ARCHIVE, "get.sh")
    expected = contents()
    binary = executable.read_bytes()
    # ELF64, little endian, EM_X86_64. The file name alone cannot identify the CPU.
    if binary[:6] != b"\x7fELF\x02\x01" or binary[18:20] != b"\x3e\x00":
        raise ValueError("Expected a Linux x86-64 executable")
    expected["brc"] = binary
    with tarfile.open(kit, "r:gz") as archive:
        for entry in archive:
            data = expected.pop(entry.name, None)
            mode = 0o755 if entry.name == "brc" else 0o644
            if data is None or not entry.isfile() or entry.mode != mode:
                raise ValueError(f"Unexpected, duplicate or invalid tar entry: {entry.name}")
            if entry.size != len(data) or archive.extractfile(entry).read() != data:
                raise ValueError(f"Kit file differs from source or build: {entry.name}")
    if expected:
        raise ValueError(f"Missing kit files: {sorted(expected)}")
    return digest


def workflow_notes(repo, tag):
    source = f"https://github.com/{repo}/blob/{tag}"
    return f"""For a first prop, run `brc optimize prop.glb --json` in your asset folder.
On success verify `result.selected.glb` with `brc verify "PATH" --sha256 "DIGEST" --json`
using `result.selected.glb_sha256`. For a module, verify `result.selected.module`
with `brc verify "PATH" --json`. See the [upgrade notes]({source}/CHANGELOG.md).

On Windows or Linux, compare two supported static GLBs with
`brc compare prop.glb "PATH" --out Views1 --json`. Choose a fresh output folder
and inspect all five CPU views in `Views1/index.html`. Stop on any failed check.
For a folder of props, start with `brc audit Props --json`. For [separately budgeted groups]({source}/docs/project.md#deliver-several-budgeted-groups-together),
configure `brc.json` and run `brc optimize inputs --groups --out Import1 --brief --compact-reply --json`.
All groups must pass. Run `brc explain Import1/report.json --json` on the saved
report and `brc handoff Import1/handoff.json --json` to verify the delivery.

To [watch the same groups]({source}/docs/project.md#audit-and-watch-a-grouped-project),
save a local Audit handoff as `studio.json` and start with a fresh `Revisions` folder.
Run `brc watch inputs --groups --profile standard --format glb --cache-dir Cache --audit studio.json --json`.
The first build sets a baseline. On a new `ready` event, open `result.review.html`.
Preview any proposed `updates.json` in Sync and approve the intended hosts before applying.
In an [offline check]({source}/docs/release-readiness.md#offline-watch-check) with
500 GLBs, three edits required three fits and reused 497. All 15 CPU views passed.
Watch proposed three IDs for four recorded placements. No Studio changes were applied.
Different inputs or budgets can require more fits.

The [Beacon Reach demo]({source}/examples/showcase/README.md)
uses a source checkout, Python and Blender to build a lighthouse and a paint revision.

Both kits include [prebuilt local plugins]({source}/docs/distribution.md#install-a-prebuilt-plugin)
in `plugins/` beside the native executable. Transfer the desired files to the
Studio machine, open **Plugins Folder**, close Studio, copy them there and
restart Studio. Installation is manual and needs no Python or Rojo.

- `BRCAudit.rbxmx` reviews costs and previews shadow changes.
- `BRCSync.rbxmx` updates placements from existing templates. Prepare the index with
  `brc sync Import1/handoff.json --out Review1 --json` after verifying the delivery.
- `BRCPivots.rbxmx` restores pivots on compatible existing imports. It cannot merge split mesh references.

The [Studio Edit tests]({source}/docs/release-readiness.md#studio-import-and-local-plugins)
covered Audit cancellation and Sync Undo and Redo through modules. Check the
installed toolbar, file picker and clipboard transfer in a disposable copy.
Studio's 3D Importer can create cloud assets
even with **Upload to Roblox** unchecked. In one door import, Studio centered
both hinge pivots and assigned distinct mesh IDs to linked handles.

Review the [known limitations]({source}/docs/release-readiness.md).
Hollow tinted glass remains experimental and outside strict visual acceptance.
The [offline material comparison]({source}/scripts/material_fidelity/README.md#extended-comparison-after-189)
still shows failures on all three hollow vessels. The native Glass experiment
failed all six amber and jade view checks and lost the transparent backing.
BRC does not automatically substitute native Glass.

For repeated props, start with optimized native meshes and Automatic render
fidelity. Native import of quality tiers remains experimental and unverified.
The [local textured Play test]({source}/docs/release-readiness.md#local-quality-tier-checks)
checked UVs and base color. The clock dials stayed black and Low showed faceting,
a seam and color bleed. Check pivots and materials at every tier under your own lighting.
The [Studio benchmark]({source}/docs/studio-residency.md#december-30-studio-results)
did not establish an adaptive memory or FPS advantage. Phone performance remains unverified."""


def linux_notes(repo, tag, digest):
    base = release_base(repo, tag)
    return f"""**Linux x64 test kit · unsigned alpha**

Download [get.sh]({base}/get.sh) and the [archive]({base}/{LINUX_ARCHIVE})
into the same folder. Review the installer before running it offline.

```sh
printf '%s  %s\\n' '{digest}' '{LINUX_ARCHIVE}' | sha256sum -c - &&
  sh get.sh
```

After installation run `export PATH="${{BRC_HOME:-$HOME/.brc}}/bin:$PATH"` in this shell,
then `brc doctor --json`. For portable use, extract the verified archive into
a fresh folder and use the absolute path to its `brc` from your asset folder.

{workflow_notes(repo, tag)}"""


def windows_setup(directory, digest, repo):
    """Combine the reviewed installer and its pinned archive for offline use."""
    _, script = bootstrap(ARCHIVE, digest, repo)
    payload = base64.b64encode((directory / ARCHIVE).read_bytes())
    return script.rstrip() + b" -payload '" + payload + b"'\n"


def notes(repo, tag, kits):
    base = release_base(repo, tag)
    digest = kits[ARCHIVE]
    return f"""**Windows x64 · unsigned alpha**

From PowerShell on Windows x64, run the [installer]({base}/get.ps1)
if you trust this public release. No Python, Rust or administrator rights required.

```powershell
irm {base}/get.ps1 | iex
```

Run `brc doctor --json`. As in 0.2.2, `optimize` prefers GLB across explicit
targets, profiles, folders, JSON and MCP. If your integration reads
`selected.module`, request `--format module` or `"format":"module"`.

{workflow_notes(repo, tag)}

Inspect transparency, fine lettering and engraving on trusted static props.
The stained-glass lamp still loses fine metalwork. Clock glass can appear opaque in Studio.
Check [shared emission tint](https://github.com/{repo}/blob/{tag}/docs/agents.md#review-visual-risks)
in lit and unlit views. For builds older than 0.2.2, rebuild Scene and Pack
modules for the single-texel opacity fix.

See the [separate prop screen](https://github.com/{repo}/blob/{tag}/docs/production-props.md)
and [validation report]({base}/validation.json) for measured failures.

For a [local preview](https://github.com/{repo}/blob/{tag}/docs/local-preview.md),
run `brc optimize prop.glb --format module --json`. Use `result.selected.module`
for `brc verify "PATH" --json`, then `brc preview "PATH" --json`.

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
    parser.add_argument("--linux", action="store_true", help="Audit the Linux x64 test kit")
    parser.add_argument("--setup", type=Path, help="Write a new offline Windows installer outside the kit folder")
    args = parser.parse_args()
    if not args.repo:
        parser.error("Provide --repo OWNER/REPOSITORY or GITHUB_REPOSITORY")
    if args.linux:
        if args.setup:
            parser.error("--setup is only available for Windows")
        exe = args.exe or args.directory.parent / "release" / "brc"
        digest = verify_linux(args.tag, args.directory, exe, args.repo)
        print(linux_notes(args.repo, args.tag, digest))
        raise SystemExit(0)
    exe = args.exe or args.directory.parent / "release" / "brc.exe"
    kits = verify(args.tag, args.directory, exe, args.repo)
    if args.setup:
        if args.setup.resolve().is_relative_to(args.directory.resolve()):
            parser.error("--setup must be outside the kit folder")
        setup = windows_setup(args.directory, kits[ARCHIVE], args.repo)
        with args.setup.open("xb") as file:
            file.write(setup)
    print(notes(args.repo, args.tag, kits))
