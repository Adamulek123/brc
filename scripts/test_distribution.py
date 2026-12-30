"""Offline checks for an installed native kit and the draft release inputs."""

import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PurePosixPath

from audit_snapshot import unexpected_artifact
from package import ROOT, bootstrap, contents, kit_file, plugin_files, windows_contents
from release import ARCHIVE, LINUX_ARCHIVE, TAG, linux_notes, notes, verify, verify_linux

WATCH_COMMAND = (
    "brc watch inputs --groups --profile standard --format glb "
    "--cache-dir Cache --audit studio.json --json"
)


def check_sources(work):
    assert unexpected_artifact(PurePosixPath("app/.ENV.local"))
    assert not unexpected_artifact(PurePosixPath("app/.environment.md"))
    guide = work / "effects.md"
    guide.touch()

    def rejected():
        try:
            kit_file("docs/effects.md", guide, {})
        except ValueError as error:
            assert "Missing or invalid kit file" in str(error)
            return
        raise AssertionError("Accepted an invalid guide")

    rejected()
    if os.name != "nt":
        guide.unlink()
        guide.symlink_to(ROOT / "docs/effects.md")
        rejected()


def check_plugin(model, sources):
    root = ET.fromstring(model)
    assert root.tag == "roblox" and root.attrib == {"version": "4"}
    script, = root
    assert len(script) == len(sources)
    items = [script, *script[1:]]
    for i, (key, source) in enumerate(sources.items()):
        item = items[i]
        assert item.tag == "Item" and (not i or len(item) == 1)
        assert item.attrib == {"class": "ModuleScript" if i else "Script", "referent": str(i)}
        props = item[0]
        assert props.tag == "Properties" and all(not len(p) for p in props)
        expected = [("string", "Name", key)]
        if not i:
            expected.append(("token", "RunContext", "0"))
        expected.append(("string", "Source", source))
        assert [(p.tag, p.get("name"), p.text) for p in props] == expected, key


def check_plugin_inputs(work):
    studio = work / "studio"
    for plugin in ("Pivots", "Sync", "Audit"):
        folder = studio / plugin
        folder.mkdir(parents=True)
        for path in (ROOT / "studio" / plugin).glob("*"):
            if path.suffix in (".luau", ".json"):
                shutil.copyfile(path, folder / path.name)

    def rejected():
        try:
            plugin_files(studio)
        except ValueError:
            return
        raise AssertionError("Accepted invalid Studio project")

    audit = studio / "Audit/default.project.json"
    spec = audit.read_bytes()
    audit.unlink()
    rejected()
    audit.write_text("{}")
    rejected()
    audit.write_bytes(spec)

    project = studio / "Sync/default.project.json"
    original = project.read_bytes()
    for bad in (
        original.replace(b"Sync.luau", b"../Audit/Audit.luau"),
        original.replace(b"BRCSync", b"../BRCSync"),
        original.replace(b"{", b'{"name":"BRCSync",', 1),
        original.replace(b'"Sync":', b'"Other":{"$path":"Sync.luau"},"Sync":'),
    ):
        project.write_bytes(bad)
        rejected()
    project.write_bytes(original)
    module = studio / "Sync/Sync.luau"
    for bad in (b"", b"  ", b"--\0", b"\xff"):
        module.write_bytes(bad)
        rejected()
    text = '-- <&> ]]> "π"\nreturn {}\n'
    module.write_bytes(text.replace("\n", "\r\n").encode())
    plugins = plugin_files(studio)
    assert plugins == plugin_files(studio)
    check_plugin(plugins["plugins/BRCSync.rbxmx"], {
        "BRCSync": (studio / "Sync/Plugin.server.luau").read_text(encoding="utf-8"),
        "Sync": text,
    })
    if os.name != "nt":
        (studio / "Sync").rename(work / "linked")
        (studio / "Sync").symlink_to(work / "linked", target_is_directory=True)
        rejected()


def check_studio_files(kit):
    # Check the kit independently of the packager's allowlist and of Rojo.
    expected = {
        "Audit/report.schema.json", "Motion/WindSign.luau",
        "Sync/prepare.py", "Sync/README.md",
    }
    plugins = {
        "Sync": ("Sync",), "Pivots": ("Hierarchy", "Pivots"),
        "Audit": ("Audit", "Findings", "Shadows"),
    }
    assert {p.name for p in (kit / "plugins").iterdir()} == {
        f"BRC{plugin}.rbxmx" for plugin in plugins
    }
    for plugin, modules in plugins.items():
        project = f"{plugin}/default.project.json"
        tree = {"$path": "Plugin.server.luau"}
        for module in modules:
            tree[module] = {"$path": f"{module}.luau"}
            expected.add(f"{plugin}/{module}.luau")
        expected.update((project, f"{plugin}/Plugin.server.luau"))
        assert json.loads((kit / "studio" / project).read_bytes()) == {
            "name": f"BRC{plugin}", "tree": tree,
        }
        name = f"BRC{plugin}"
        folder = kit / "studio" / plugin
        sources = {name: (folder / "Plugin.server.luau").read_text(encoding="utf-8")}
        for module in modules:
            sources[module] = (folder / f"{module}.luau").read_text(encoding="utf-8")
        path = kit / "plugins" / f"{name}.rbxmx"
        assert path.resolve() == path and path.is_file()
        check_plugin(path.read_bytes(), sources)
    studio = kit / "studio"
    actual = {p.relative_to(studio).as_posix() for p in studio.rglob("*") if p.is_file()}
    assert actual == expected, actual ^ expected
    for path in expected - {"Sync/README.md"}:
        assert (studio / path).read_bytes() == (ROOT / "studio" / path).read_bytes(), path
    generator = "examples/wind-sign/generate.py"
    assert (kit / generator).read_bytes() == (ROOT / generator).read_bytes()
    for tool in ("client_profile.luau", "relight_profile.luau"):
        assert (kit / "review" / tool).read_bytes() == (ROOT / "scripts" / tool).read_bytes()
    for page, target in (
        ("distribution", "studio/Pivots/default.project.json"),
        ("distribution", "studio/Sync/default.project.json"),
        ("distribution", "studio/Sync/prepare.py"),
        ("studio-audit", "studio/Audit/Audit.luau"),
        ("studio-audit", "studio/Audit/report.schema.json"),
        ("wind-sign", "studio/Motion/WindSign.luau"),
        ("wind-sign", generator),
        ("advanced", "review/client_profile.luau"),
        ("relighting", "review/relight_profile.luau"),
    ):
        assert f"](../{target})" in (kit / "docs" / f"{page}.md").read_text(encoding="utf-8")


def check_sync_index(kit, work):
    # Simulate a first delivery from an unrelated asset directory without Studio.
    project = work / "asset project"
    project.mkdir()
    exe = kit / ("brc.exe" if os.name == "nt" else "brc")

    def run(*args):
        return subprocess.check_output(args, cwd=project, timeout=90)

    python = [sys.executable, "-I", "-B"]
    run(*python, kit / "examples/wind-sign/generate.py", "Props")
    build = json.loads(run(exe, "optimize", "Props", "--format", "auto", "--out", "Import1", "--json"))
    assert build["result"]["status"] == "ready"
    manifest = "Import1/handoff.json"
    assert json.loads(run(exe, "handoff", manifest, "--json"))["result"]["gate_passed"]
    prepare = [*python, kit / "studio/Sync/prepare.py", manifest]
    run(*prepare, "Review1", "--brc", exe)
    entries = json.loads((project / manifest).read_bytes())
    header, *rows = json.loads((project / "Review1/sync.json").read_bytes())
    assert header == "brc-sync-1" and len(rows) == len(entries) == 2
    assert {row[0]: row[1] for row in rows} == {key: item["sha256"] for key, item in entries.items()}
    assert all(len(row) == 9 and row[2] == 1 for row in rows)
    caps = json.loads(run(exe, "--capabilities", "--json"))["result"]
    assert "sync" in caps["project"]["local_cli"]
    command = (exe, "sync", manifest, "--out", "Native", "--json")
    run(*command, "--plan")
    assert not (project / "Native").exists()
    run(*command)
    native, *items = json.loads((project / "Native/sync.json").read_bytes())
    assert native == header and len(items) == len(rows)
    for item, row in zip(sorted(items), sorted(rows)):
        assert item[:3] == row[:3]
        assert struct.pack("<6f", *item[3:]) == struct.pack("<6f", *row[3:])
    changed = (project / next(iter(entries.values()))["path"]).resolve()
    assert changed.is_relative_to(project) and changed.suffix == ".glb"
    with changed.open("ab") as file:
        file.write(b"changed")
    failed = subprocess.run(
        [*prepare, "Review2", "--brc", exe], cwd=project, capture_output=True, timeout=90
    )
    assert failed.returncode == 1 and b"digest mismatch" in failed.stderr, failed
    assert not (project / "Review2").exists()
    failed = subprocess.run(
        [exe, "sync", manifest, "--out", "Bad", "--json"], cwd=project, timeout=90,
        capture_output=True,
    )
    assert failed.returncode and not (project / "Bad").exists()


def check_link(root, doc, url):
    path, _, anchor = url.partition("#")
    target = (doc.parent / path).resolve() if path else doc
    assert target.is_relative_to(root) and target.is_file(), (doc, url)
    if anchor:
        headings = re.findall(r"^#+ (.+)$", target.read_text(encoding="utf-8"), re.MULTILINE)
        assert anchor in {
            re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings
        }, (doc, url)


def check_studio_evidence(kit):
    limits = (kit / "docs/release-readiness.md").read_text(encoding="utf-8")
    studio = limits.split("## Studio import and local plugins\n", 1)[1].split("## Candidate checks", 1)[0]
    for evidence in (
        "9,701 placements", "4,100 findings", "no partial list",
        "32 selected door placements", "Native Undo restored", "Redo reapplied",
        "clipboard transfer remain unverified",
        "Native import of quality tiers remains experimental and unverified",
        "14 swaps", "EditableMesh", "EditableImage", "zero measured pivot drift",
        "unlit source base color", "fully opaque alpha", "device performance",
    ):
        assert evidence in studio, evidence


def check_kit(kit):
    check_studio_files(kit)
    check_studio_evidence(kit)
    project = (kit / "docs/project.md").read_text(encoding="utf-8")
    grouped = project.split("## Deliver several budgeted groups together\n", 1)[1].split("\n## ", 1)[0]
    for example in (
        "brc explain Import1/report.json --json", "brc explain blocked.json --json",
        "brc audit inputs --groups --json", "brc audit studio.json --input inputs --groups --json",
        WATCH_COMMAND, "brc explain Revisions/r000002/report.json --json",
    ):
        assert example in grouped, example
    legal = ["LICENSE", "THIRD_PARTY_NOTICES.md"]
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
    for path in [*legal, *licenses, "blender/scene_export.py", "skills/brc/SKILL.md"]:
        assert (kit / path).read_bytes() == (ROOT / path).read_bytes(), path
    # --help skips Blender's import path. Isolate the kit from checkout modules.
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", """
import sys
from unittest.mock import MagicMock
sys.path.insert(0, sys.argv[1])
for name in ("bpy", "mathutils", "numpy"):
    sys.modules[name] = MagicMock()
import production_views
""", str((kit / "review").resolve())],
        check=True,
    )
    for tool in ("compare_glb", "mobile_views", "production_views", "production_colors",
                 "mobile_suite", "bench_mobile", "mobile_assets", "pinned_download"):
        script = tool + ".py"
        assert (kit / "review" / script).read_bytes() == (ROOT / "scripts" / script).read_bytes()
    subprocess.run(
        [sys.executable, "-B", kit / "review/compare_glb.py", "--help"],
        check=True, capture_output=True,
    )
    assert not (kit / "scripts").exists()
    index = (kit / "docs/README.md").read_text(encoding="utf-8")
    for guide in (
        "glb-structure.md", "optimize-failures.md", "studio-audit.md", "wind-sign.md",
        "distribution.md#install-a-prebuilt-plugin", "../studio/Sync/README.md",
        "project.md#deliver-several-budgeted-groups-together", "project.md#rebuild-changed-props",
        "project.md#audit-and-watch-a-grouped-project", "project.md#review-changed-placements",
        "asset-report.md#compare-two-glb-files", "fit-glb.md#switch-prop-quality-during-play",
        "production-props.md", "studio-residency.md#december-30-studio-results",
    ):
        assert f"]({guide})" in index, guide
    start = kit / "START.md"
    if os.name == "nt":
        assert "unsigned alpha" in start.read_text(encoding="utf-8")
    assert "](docs/project.md)" in start.read_text(encoding="utf-8")
    assert "](docs/asset-report.md)" in start.read_text(encoding="utf-8")
    assert "](docs/distribution.md#install-a-prebuilt-plugin)" in start.read_text(encoding="utf-8")
    assert "result.asset_report" in (kit / "docs/asset-report.md").read_text(encoding="utf-8")
    for doc in (
        start,
        kit / "CHANGELOG.md",
        kit / "THIRD_PARTY_NOTICES.md",
        kit / "skills/brc/SKILL.md",
        kit / "studio/Sync/README.md",
        *kit.glob("docs/*.md"),
    ):
        for url in re.findall(r"\]\(([^)\n]+)\)", doc.read_text(encoding="utf-8")):
            if url.startswith(("https://", "http:", "mailto:")):
                continue
            check_link(kit, doc, url)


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
    if os.name != "nt":
        target = dest / "new kit"

        def install(accepted=False, path=target):
            digest = hashlib.sha256(bad.read_bytes()).hexdigest()
            result = subprocess.run([*cmd, bad, digest, path], cwd=work, capture_output=True)
            assert (result.returncode == 0) == accepted, result
            installed = work / path
            assert installed.exists() == accepted and not list(installed.parent.glob(".brc-*"))

        install()  # Corrupt tarball with its correct checksum.
        stub = work / "brc"
        for body in ("echo wrong", "echo brc 1.2.3; echo extra", "echo brc 1.2.3; exit 1",
                     "echo brc 1.2.3"):
            stub.write_text("#!/bin/sh\n" + body + "\n")
            stub.chmod(0o755)
            with tarfile.open(bad, "w:gz") as archive:
                archive.add(stub, "brc")
            install(accepted=body == "echo brc 1.2.3")
        assert (target / "brc").read_bytes() == stub.read_bytes()
        # Exercise tar's host separator, checksum escaping and trailing newlines.
        for parent in ("localhost:kit", "dir\nname", "folder\n"):
            (work / parent).mkdir()
            install(accepted=True, path=Path(parent) / "new kit")


def damaged_plugins(files):
    # Pin a fresh digest and installer for each case to reach the member checks.
    path = "plugins/BRCSync.rbxmx"
    other = [(name, data) for name, data in files.items() if name != path]
    data = files[path]
    yield other
    yield [*other, ("plugins/../BRCSync.rbxmx", data)]
    yield [*other, (path, data.replace(b"BRCSync", b"BRCFake"))]
    yield [*files.items(), ("plugins/brcsync.rbxmx", data)]


def check_notes(body):
    # Check each platform's draft independently, including links outside the kit.
    prefix = f"https://github.com/owner/project/blob/{TAG}/"
    for url in re.findall(r"\]\(([^)\n]+)\)", body):
        if url.startswith(f"https://github.com/owner/project/releases/download/{TAG}/"):
            continue
        assert url.startswith(prefix), url
        check_link(ROOT, ROOT / "README.md", url.removeprefix(prefix))
    body = " ".join(body.split())
    for required in (
        "unsigned alpha", "brc doctor --json", "result.selected.glb_sha256",
        "brc compare", "brc audit", "examples/showcase/README.md",
        "docs/project.md#deliver-several-budgeted-groups-together",
        "brc optimize inputs --groups", "brc explain Import1/report.json --json",
        "docs/project.md#audit-and-watch-a-grouped-project", WATCH_COMMAND,
        "docs/release-readiness.md#offline-watch-check", "result.review.html", "updates.json",
        "500 GLBs", "three fits and reused 497", "15 CPU views passed",
        "three IDs for four recorded placements", "No Studio changes were applied",
        "BRCAudit.rbxmx", "BRCSync.rbxmx", "BRCPivots.rbxmx", "plugins/",
        "docs/distribution.md#install-a-prebuilt-plugin", "Plugins Folder",
        "restart Studio", "no Python or Rojo", "existing templates", "brc sync",
        "Upload to Roblox", "all three hollow vessels", "all six amber and jade",
        "docs/release-readiness.md#studio-import-and-local-plugins",
        "installed toolbar, file picker and clipboard transfer",
        "docs/release-readiness.md#local-quality-tier-checks",
        "Native import of quality tiers remains experimental and unverified",
        "clock dials stayed black", "faceting, a seam and color bleed",
        "did not establish an adaptive memory or FPS advantage",
    ):
        assert required in body, required
    assert "Rojo 7.6.1" not in body


def check_release(directory):
    kit = directory / ARCHIVE
    checksum = directory / (kit.name + ".sha256")

    files = windows_contents()

    def build(machine=0x8664, extra=None, entries=None):
        # A non-executable PE header isolates the release architecture check.
        exe = b"MZ" + bytes(58) + (64).to_bytes(4, "little")
        exe += b"PE\0\0" + machine.to_bytes(2, "little")
        with zipfile.ZipFile(kit, "w") as archive:
            archive.writestr("brc.exe", exe)
            for name, data in files.items() if entries is None else entries:
                archive.writestr(name, data)
            if extra:
                archive.writestr(extra, b"private")
        digest = hashlib.sha256(kit.read_bytes()).hexdigest()
        checksum.write_text(f"{digest}  {kit.name}\n", encoding="ascii")
        (directory / "get.ps1").write_bytes(bootstrap(kit.name, digest)[1])

    def rejected(ref=TAG, executable=None):
        try:
            verify(ref, directory, executable)
        except (ValueError, FileNotFoundError):
            return
        raise AssertionError(f"Accepted invalid release {ref}")

    build()
    kits = verify(TAG, directory)
    body = notes("owner/project", TAG, kits)
    check_notes(body)
    assert list(kits) == [ARCHIVE]
    assert (
        f"/owner/project/releases/download/{TAG}/{ARCHIVE}' '{kits[ARCHIVE]}'" in body
    )
    assert "unsigned" in body and "install.ps1" in body and "install.sh" not in body
    assert f"/{TAG}/CHANGELOG.md" in body and "result.selected.glb_sha256" in body
    assert f"/{TAG}/docs/studio-residency.md#december-30-studio-results" in body
    assert f"/{TAG}/docs/production-props.md" in body
    assert f"/releases/download/{TAG}/validation.json" in body
    assert "--format module" in body and '"format":"module"' in body
    assert f"/{TAG}/docs/agents.md#review-visual-risks" in body
    assert f"/{TAG}/scripts/material_fidelity/README.md#extended-comparison-after-189" in body
    assert (
        f"irm https://github.com/owner/project/releases/download/{TAG}/get.ps1 | iex"
        in body
    )
    (directory / "get.ps1").write_bytes(b"changed")
    rejected()
    build()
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
    for entries in damaged_plugins(files):
        build(entries=entries)
        rejected()
    link = zipfile.ZipInfo("plugins/BRCPivots.rbxmx")
    link.create_system = 3
    link.external_attr = 0o120777 << 16
    build(entries=[(link if name == link.filename else name, data) for name, data in files.items()])
    rejected()
    kit.unlink()
    checksum.unlink()
    rejected()


def check_linux_release(directory, exe):
    kit = directory / LINUX_ARCHIVE
    installer = directory / "get.sh"
    checksum = directory / (kit.name + ".sha256")
    binary = b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00"
    exe.write_bytes(binary)
    files = list(contents().items())

    def build(entries, mode=0o755):
        with tarfile.open(kit, "w:gz") as archive:
            for name, data in [*entries, ("brc", exe.read_bytes())]:
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                entry.mode = mode if name == "brc" else 0o644
                archive.addfile(entry, io.BytesIO(data))
        digest = hashlib.sha256(kit.read_bytes()).hexdigest()
        checksum.write_text(f"{digest}  {kit.name}\n", encoding="ascii")
        installer.write_bytes(bootstrap(kit.name, digest)[1])
        return digest

    def rejected():
        try:
            verify_linux(TAG, directory, exe)
        except ValueError:
            return
        raise AssertionError("Accepted invalid Linux test kit")

    digest = build(files)
    assert verify_linux(TAG, directory, exe) == digest
    body = linux_notes("owner/project", TAG, digest)
    check_notes(body)
    assert "Linux x64 test kit" in body and "sha256sum -c -" in body
    assert 'export PATH="${BRC_HOME:-$HOME/.brc}/bin:$PATH"' in body
    assert digest in body and f"/{TAG}/{kit.name}" in body and f"/{TAG}/get.sh" in body
    exe.write_bytes(binary + b"changed")
    rejected()
    exe.write_bytes(binary)
    installer.write_bytes(b"changed")
    rejected()
    # Even a byte-identical build cannot ship under the wrong CPU label.
    exe.write_bytes(binary[:18] + b"\xb7\x00")
    build(files)
    rejected()
    exe.write_bytes(binary)
    for entries in (files[1:], [*files, files[0]], [*files, ("private", b"x")]):
        build(entries)
        rejected()
    for entries in damaged_plugins(dict(files)):
        build(entries)
        rejected()
    build(files, mode=0o644)
    rejected()


def check_updates(work, archive, installed):
    home = work / "test home"
    key = hashlib.sha256(archive.read_bytes()).hexdigest()

    def run(*options, error=None):
        proc = subprocess.run(
            [sys.executable, installed / "update/kit.py", "--home", home, *options],
            capture_output=True,
            check=False,
        )
        if error:
            expected = b"Kit update failed. " + error
            assert proc.returncode and expected in proc.stderr, proc
            return
        assert not proc.returncode, proc
        return json.loads(proc.stdout)

    run("--archive", archive, "--sha256", "0" * 64, error=b"wrong kit format or digest")
    assert not home.exists()
    result = run("--archive", archive, "--sha256", key)
    assert run("--list") == [key]
    restored = run("--use", key)
    assert restored == result
    launcher = Path(result["launcher"])
    before = launcher.read_bytes()
    run("--use", "f" * 64, error=b"kit is missing or changed")
    assert launcher.read_bytes() == before
    assert (
        subprocess.check_output([launcher, "--version"], text=True).strip()
        == result["version"]
    )
    bridge = Path(result["executable"]).parent / "blender/scene_export.py"
    source = bridge.read_bytes()
    bridge.unlink()
    previous = before.replace(key.encode(), b"0" * 64)
    launcher.write_bytes(previous)
    missing = b"missing or invalid Blender bridge file: blender/scene_export.py"
    for options in [("--use", key), ("--archive", archive, "--sha256", key)]:
        run(*options, error=missing)
        assert launcher.read_bytes() == previous
    bridge.write_bytes(source)
    launcher.write_text("custom script")
    run("--use", key, error=b"refusing to replace an unmanaged file")
    assert launcher.read_text() == "custom script"


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for distribution checks")
    installed = Path(sys.argv[1]).resolve(strict=True)
    check_kit(installed)
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check_sync_index(installed, Path(temp))
        check_sources(Path(temp))
        check_plugin_inputs(Path(temp))
        check_installer(Path(temp))
        if len(sys.argv) > 2:
            check_updates(Path(temp), Path(sys.argv[2]).resolve(strict=True), installed)
        assets = Path(temp) / "assets"
        assets.mkdir()
        check_release(assets)
        linux = Path(temp) / "linux"
        linux.mkdir()
        check_linux_release(linux, Path(temp) / "test-elf")
    print("Kit links and notices, installer safeguards and release checks passed")
