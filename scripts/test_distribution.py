"""Offline checks for an installed native kit and the draft release inputs."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

from package import ROOT, windows_contents
from release import ARCHIVE, TAG, notes, verify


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
    for tool in ("compare_glb", "mobile_views", "production_views", "production_colors"):
        script = tool + ".py"
        assert (kit / "review" / script).read_bytes() == (ROOT / "scripts" / script).read_bytes()
    subprocess.run(
        [sys.executable, "-B", kit / "review/compare_glb.py", "--help"],
        check=True, capture_output=True,
    )
    assert not (kit / "scripts").exists()
    start = kit / "START.md"
    if os.name == "nt":
        assert "unsigned alpha" in start.read_text(encoding="utf-8")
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
    kit = directory / ARCHIVE
    checksum = directory / (kit.name + ".sha256")

    def build(machine=0x8664, extra=None):
        # A non-executable PE header isolates the release architecture check.
        exe = bytes(b"MZ" + bytes(58) + (64).to_bytes(4, "little"))
        exe += b"PE\0\0" + machine.to_bytes(2, "little")
        with zipfile.ZipFile(kit, "w") as archive:
            archive.writestr("brc.exe", exe)
            for name, data in windows_contents().items():
                archive.writestr(name, data)
            if extra:
                archive.writestr(extra, b"private")
        digest = hashlib.sha256(kit.read_bytes()).hexdigest()
        checksum.write_text(f"{digest}  {kit.name}\n", encoding="ascii")

    def rejected(ref=TAG, executable=None):
        try:
            verify(ref, directory, executable)
        except (ValueError, FileNotFoundError):
            return
        raise AssertionError(f"Accepted invalid release {ref}")

    build()
    kits = verify(TAG, directory)
    body = notes("owner/project", TAG, kits)
    assert list(kits) == [ARCHIVE]
    assert (
        f"/owner/project/releases/download/{TAG}/{ARCHIVE}' '{kits[ARCHIVE]}'" in body
    )
    assert "unsigned" in body and "install.ps1" in body and "install.sh" not in body
    rejected(TAG + "-other")
    rejected(executable=checksum)
    extra = directory / "mobile.json"
    extra.touch()
    rejected()
    extra.unlink()
    kit.write_bytes(b"corrupt")
    rejected()
    build(0xAA64)
    rejected()
    build(extra="runs/private.png")
    rejected()
    kit.unlink()
    checksum.unlink()
    rejected()


def check_updates(work, archive, installed):
    home = work / "test home"
    key = hashlib.sha256(archive.read_bytes()).hexdigest()

    def run(*options, ok=True):
        proc = subprocess.run(
            [sys.executable, installed / "update/kit.py", "--home", home, *options],
            capture_output=True,
            check=False,
        )
        assert (proc.returncode == 0) == ok, proc
        if ok:
            return json.loads(proc.stdout)

    run("--archive", archive, "--sha256", "0" * 64, ok=False)
    assert not home.exists()
    result = run("--archive", archive, "--sha256", key)
    assert run("--list") == [key] and run("--use", key) == result
    launcher = Path(result["launcher"])
    before = launcher.read_bytes()
    run("--use", "f" * 64, ok=False)
    assert launcher.read_bytes() == before
    assert (
        subprocess.check_output([launcher, "--version"], text=True).strip()
        == result["version"]
    )
    launcher.write_text("custom script")
    run("--use", key, ok=False)
    assert launcher.read_text() == "custom script"


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for distribution checks")
    check_kit(Path(sys.argv[1]).resolve(strict=True))
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check_installer(Path(temp))
        if len(sys.argv) > 2:
            check_updates(
                Path(temp),
                Path(sys.argv[2]).resolve(strict=True),
                Path(sys.argv[1]).resolve(strict=True),
            )
        assets = Path(temp) / "assets"
        assets.mkdir()
        check_release(assets)
    print("Kit links and notices, installer safeguards and release checks passed")
