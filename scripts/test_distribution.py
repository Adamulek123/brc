"""Offline checks for an installed native kit and the draft release inputs."""

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from package import ROOT, VERSION
from release import notes, verify


def check_kit(kit):
    legal = ["LICENSE", "THIRD_PARTY_NOTICES.md", "skills/brc/SKILL.md"]
    licenses = [
        p.relative_to(ROOT) for p in (ROOT / "notices").rglob("*") if p.is_file()
    ]
    assert licenses
    notices = (kit / "notices/dependencies.txt").read_text(encoding="utf-8")
    for package in tomllib.loads((ROOT / "Cargo.lock").read_text(encoding="utf-8"))[
        "package"
    ]:
        if "source" in package:
            identity = package["name"] + " " + package["version"]
            assert re.search(
                r"(?m)(?:^| / )" + re.escape(identity) + r"(?: / |$)", notices
            ), identity
    for path in [*legal, *licenses, "blender/scene_export.py"]:
        assert (kit / path).read_bytes() == (ROOT / path).read_bytes(), path
    assert not (kit / "scripts").exists()
    start = kit / "START.md"
    assert "](docs/project.md)" in start.read_text(encoding="utf-8")
    for doc in (
        start,
        kit / "THIRD_PARTY_NOTICES.md",
        kit / "skills/brc/SKILL.md",
        *kit.glob("docs/*.md"),
    ):
        for url in re.findall(r"\]\(([^)\n]+)\)", doc.read_text(encoding="utf-8")):
            if url.startswith(("#", "https://", "http:", "mailto:")):
                continue
            path, _, anchor = url.partition("#")
            target = (doc.parent / path).resolve()
            assert target.is_relative_to(kit) and target.is_file(), (doc, url)
            if anchor:
                headings = re.findall(
                    r"^#+ (.+)$", target.read_text(encoding="utf-8"), re.MULTILINE
                )
                assert anchor in {
                    re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-")
                    for h in headings
                }, (doc, url)


def check_installer(work):
    script = ROOT / "scripts"
    if os.name == "nt":
        cmd = ["pwsh", "-NoProfile", "-File", script / "install.ps1"]
    else:
        cmd = ["sh", script / "install.sh"]
    bad = work / "bad archive"
    bad.write_bytes(b"corrupt")
    dest = work / "brc-kit"

    def rejected(error):
        result = subprocess.run(
            [*cmd, bad, "0" * 64], cwd=work, capture_output=True, check=False
        )
        assert result.returncode and error in result.stderr, result

    rejected(b"SHA-256 mismatch")
    assert not dest.exists()
    dest.mkdir()
    rejected(b"new directory")
    assert not list(dest.iterdir()) and not list(work.glob(".brc-*"))


def check_release(directory):
    tag = "v" + VERSION
    for suffix in ("windows-x86_64.zip", "macos-aarch64.tar.gz", "linux-x86_64.tar.gz"):
        kit = directory / f"brc-{VERSION}-{suffix}"
        kit.write_bytes(suffix.encode())
        digest = hashlib.sha256(kit.read_bytes()).hexdigest()
        checksum = directory / (kit.name + ".sha256")
        checksum.write_text(f"{digest}  {kit.name}\n", encoding="ascii")
    kits = verify(tag, directory)
    body = notes("owner/project", tag, kits)
    assert len(kits) == 3
    for name, digest in kits.items():
        assert f"/owner/project/releases/download/{tag}/{name}' '{digest}'" in body

    def rejected(ref):
        try:
            verify(ref, directory)
        except (ValueError, FileNotFoundError):
            return
        raise AssertionError(f"Accepted invalid release {ref}")

    rejected(tag + "-other")
    extra = directory / "mobile.json"
    extra.touch()
    rejected(tag)
    extra.unlink()
    kit.write_bytes(b"corrupt")
    rejected(tag)
    kit.unlink()
    checksum.unlink()
    rejected(tag)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for distribution checks")
    check_kit(Path(sys.argv[1]).resolve(strict=True))
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check_installer(Path(temp))
        assets = Path(temp) / "assets"
        assets.mkdir()
        check_release(assets)
    print("Kit links and notices, installer safeguards and release checks passed")
