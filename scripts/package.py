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

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))["package"][
    "version"
]


def guide(name, path, files):
    """Rebase the quick start and distinguish source-only references offline."""
    source = path.relative_to(ROOT).as_posix()

    def link(match):
        label, url = match.groups()
        if url.startswith(("#", "https://", "http:", "mailto:")):
            return match.group()
        target, separator, anchor = url.partition("#")
        key = posixpath.normpath(posixpath.join(posixpath.dirname(source), target))
        if key in files:
            relative = posixpath.relpath(key, posixpath.dirname(name) or ".")
            return f"[{label}]({relative}{separator}{anchor})"
        if key.startswith(("/", "../")) or not (ROOT / key).exists():
            raise ValueError(f"{source}: unknown link {url}")
        return f"{label} (source checkout, `{key}`)"

    return re.sub(
        r"\[([^\]\n]+)\]\(([^)\n]+)\)", link, path.read_text(encoding="utf-8")
    ).encode()


def contents(executable):
    root = ROOT
    files = {executable.name: executable}
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "skills/brc/SKILL.md"):
        files[name] = root / name
    notices = sorted((root / "notices").rglob("*"))
    if not any(path.is_file() for path in notices):
        raise ValueError("Missing third-party license files in notices/")
    for path in notices:
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink: {path}")
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path

    for script in (
        "scene_export",
        "scene_dynamics",
        "scene_lamps",
        "scene_materials",
        "material_audit",
        "light_fit",
        "cycles_device",
    ):
        name = f"blender/{script}.py"
        files[name] = root / name
    for doc in (
        "quickstart",
        "fit-glb",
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
        files[name] = root / name
    files["START.md"] = root / "docs/quickstart.md"
    files["docs/measurements/pack-windows.json"] = (
        root / "docs/measurements/pack-windows.json"
    )
    files["docs/measurements/mobile-windows.json"] = (
        root / "docs/measurements/mobile-windows.json"
    )
    for name, path in files.items():
        if name == "START.md" or (name.startswith("docs/") and name.endswith(".md")):
            files[name] = guide(name, path, files)
        elif not path.is_file() or path.is_symlink() or not path.stat().st_size:
            raise ValueError(f"Missing or invalid kit file: {path}")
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
    files = contents(exe)
    out = target / "dist"
    out.mkdir(exist_ok=True, parents=True)
    kit = out / (f"brc-{VERSION}-{os_name}-{arch}" + (".zip" if windows else ".tar.gz"))
    if windows:
        with zipfile.ZipFile(kit, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, path in files.items():
                if isinstance(path, bytes):
                    archive.writestr(name, path)
                else:
                    archive.write(path, name)
    else:
        with tarfile.open(kit, "w:gz") as archive:
            for name, path in files.items():
                if isinstance(path, bytes):
                    info = tarfile.TarInfo(name)
                    info.size = len(path)
                    archive.addfile(info, io.BytesIO(path))
                else:
                    archive.add(path, name, recursive=False)
    sha = hashlib.sha256(kit.read_bytes()).hexdigest()
    Path(str(kit) + ".sha256").write_text(
        f"{sha}  {kit.name}\n", encoding="ascii", newline="\n"
    )
    print(json.dumps({"archive": str(kit), "sha256": sha, "bytes": kit.stat().st_size}))


if __name__ == "__main__":
    main()
