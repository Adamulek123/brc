"""Build a minimal native kit from an already built release binary. No network."""

import hashlib
import io
import json
import os
import platform
import posixpath
import re
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

from kit import BRIDGE_FILES, REPO

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))["package"][
    "version"
]
TAG = f"v{VERSION}-alpha"

# Both platforms ship source projects. Keep fixtures, captures and test places out.
STUDIO_FILES = (
    "studio/Pivots/default.project.json",
    "studio/Pivots/Plugin.server.luau",
    "studio/Pivots/Hierarchy.luau",
    "studio/Pivots/Pivots.luau",
    "studio/Sync/default.project.json",
    "studio/Sync/Plugin.server.luau",
    "studio/Sync/Sync.luau",
    "studio/Sync/prepare.py",
    "studio/Sync/README.md",
    "studio/Audit/Audit.luau",
    "studio/Audit/report.schema.json",
    "studio/Motion/WindSign.luau",
    "examples/wind-sign/generate.py",
)


def release_base(repo, tag):
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("Expected GitHub owner/repository")
    return f"https://github.com/{repo}/releases/download/{tag}"


def bootstrap(name, digest, repo=REPO):
    """Pin each standalone installer to its exact, platform-specific archive."""
    base = release_base(repo, TAG)
    if not re.fullmatch(r"\d+\.\d+\.\d+", VERSION) or not re.fullmatch(
        r"[0-9a-f]{64}", digest
    ):
        raise ValueError("Expected a release version and SHA-256")
    script = {
        f"brc-{VERSION}-windows-x86_64.zip": "get.ps1",
        f"brc-{VERSION}-linux-x86_64.tar.gz": "get.sh",
    }[name]
    template = (ROOT / "scripts" / (script + ".in")).read_text("ascii")
    return script, (
        template.replace("@BASE@", base)
        .replace("@ARCHIVE@", name)
        .replace("@SHA256@", digest)
        .replace("@VERSION@", VERSION)
        .encode("ascii")
    )


def guide(name, path, files):
    """Rebase the quick start and distinguish source-only references offline."""
    source = path.relative_to(ROOT).as_posix()

    def link(match):
        label, url = match.groups()
        if url.startswith(("#", "https://", "http:", "mailto:")):
            return match.group()
        target, separator, anchor = url.partition("#")
        key = posixpath.normpath(posixpath.join(posixpath.dirname(source), target))
        # Standalone review tools live under review/ in the kit.
        if key.startswith("scripts/"):
            review = "review/" + key.removeprefix("scripts/")
            if review in files:
                key = review
        if key in files:
            relative = posixpath.relpath(key, posixpath.dirname(name) or ".")
            return f"[{label}]({relative}{separator}{anchor})"
        if key.startswith(("/", "../")) or not (ROOT / key).exists():
            raise ValueError(f"{source}: unknown link {url}")
        return f"{label} (source checkout, `{key}`)"

    return re.sub(
        r"\[([^\]\n]+)\]\(([^)\n]+)\)", link, path.read_text(encoding="utf-8")
    ).encode()


def windows_arch(binary):
    """Use the executable's PE machine field, even under Windows emulation."""
    header = binary.read(64)
    if len(header) == 64 and header[:2] == b"MZ":
        binary.seek(int.from_bytes(header[60:64], "little"))
        pe = binary.read(6)
        if pe[:4] == b"PE\0\0":
            machine = int.from_bytes(pe[4:6], "little")
            if machine in (0x8664, 0xAA64):
                return "x86_64" if machine == 0x8664 else "aarch64"
    raise ValueError("Expected a Windows x64 or ARM64 executable")


def contents():
    files = {}
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "skills/brc/SKILL.md"):
        files[name] = ROOT / name
    notices = sorted((ROOT / "notices").rglob("*"))
    if not any(path.is_file() for path in notices):
        raise ValueError("Missing third-party license files in notices/")
    for path in notices:
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink: {path}")
        if path.is_file():
            files[path.relative_to(ROOT).as_posix()] = path

    for tool in ("kit.py", "install.ps1", "install.sh"):
        files[f"update/{tool}"] = ROOT / "scripts" / tool
    for name in (*BRIDGE_FILES, *STUDIO_FILES):
        files[name] = ROOT / name
    for tool in ("compare_glb", "mobile_views", "production_views", "production_colors",
                 "mobile_suite", "bench_mobile", "mobile_assets", "pinned_download"):
        files[f"review/{tool}.py"] = ROOT / "scripts" / f"{tool}.py"
    for tool in ("client_profile.luau", "relight_profile.luau"):
        files[f"review/{tool}"] = ROOT / "scripts" / tool
    for doc in (
        "README",
        "distribution",
        "release-readiness",
        "production-props",
        "studio-residency",
        "quickstart",
        "local-preview",
        "studio-audit",
        "wind-sign",
        "asset-report",
        "fit-glb",
        "glb-structure",
        "optimize-failures",
        "quality-search",
        "agents",
        "runtime",
        "generation",
        "scenes",
        "mobile-benchmark",
        "brcmesh",
        "effects",
        "fabrics",
        "contacts",
        "relighting",
        "advanced",
        "automation",
        "pack",
        "project",
        "verify-asset",
    ):
        name = f"docs/{doc}.md"
        files[name] = ROOT / name
    files["START.md"] = ROOT / "docs/quickstart.md"
    files["CHANGELOG.md"] = ROOT / "CHANGELOG.md"
    for stem in ("pack-windows", "mobile-windows"):
        name = f"docs/measurements/{stem}.json"
        files[name] = ROOT / name
    return {name: kit_file(name, path, files) for name, path in files.items()}


def kit_file(name, path, files):
    if not path.is_file() or path.is_symlink() or not path.stat().st_size:
        raise ValueError(f"Missing or invalid kit file: {path}")
    if name in ("START.md", "CHANGELOG.md", "studio/Sync/README.md") or (
        name.startswith("docs/") and name.endswith(".md")
    ):
        return guide(name, path, files)
    return path.read_bytes()


def windows_contents():
    files = contents()
    files["brc-studio.ps1"] = (ROOT / "scripts/brc-studio.ps1").read_bytes()
    files["START.md"] = (
        f"> **BRC {VERSION} · Windows · unsigned alpha**  \n"
        "> Use trusted assets. Review glass, lettering and fine details before shipping. "
        "Mobile hardware performance remains unverified.\n\n"
    ).encode() + files["START.md"]
    return files


def main():
    os_name = {"win32": "windows", "darwin": "macos", "linux": "linux"}[sys.platform]
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    windows = os_name == "windows"
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "target")).resolve()
    exe = target / "release" / ("brc.exe" if windows else "brc")
    if (
        subprocess.check_output([exe, "--version"], text=True).strip()
        != f"brc {VERSION}"
    ):
        raise ValueError(f"Rebuild {exe} for Cargo version {VERSION}")
    files = windows_contents() if windows else contents()
    files[exe.name] = exe.read_bytes()
    if windows:
        arch = windows_arch(io.BytesIO(files[exe.name]))
    out = target / "dist"
    out.mkdir(exist_ok=True, parents=True)
    kit = out / (f"brc-{VERSION}-{os_name}-{arch}" + (".zip" if windows else ".tar.gz"))
    if windows:
        with zipfile.ZipFile(kit, "w") as archive:
            for name, data in sorted(files.items()):
                # Exclude timestamps and local file metadata from the ZIP.
                archive.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED)
    else:
        with tarfile.open(kit, "w:gz") as archive:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o755 if name == exe.name else 0o644
                archive.addfile(info, io.BytesIO(data))
    sha = hashlib.sha256(kit.read_bytes()).hexdigest()
    Path(str(kit) + ".sha256").write_text(
        f"{sha}  {kit.name}\n", encoding="ascii", newline="\n"
    )
    result = {"archive": str(kit), "sha256": sha, "bytes": kit.stat().st_size}
    if os_name in ("windows", "linux") and arch == "x86_64":
        name, script = bootstrap(
            kit.name, sha, os.environ.get("GITHUB_REPOSITORY", REPO)
        )
        (out / name).write_bytes(script)
        result["installer"] = str(out / name)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
