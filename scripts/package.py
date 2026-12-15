"""Build a minimal native kit from an already built release binary. No network."""

import hashlib
import json
import platform
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    os_name = {"win32": "windows", "darwin": "macos", "linux": "linux"}[sys.platform]
    arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(
        platform.machine().lower(), platform.machine().lower()
    )
    windows = os_name == "windows"
    exe = "brc.exe" if windows else "brc"
    version = tomllib.loads((root / "Cargo.toml").read_text())["package"]["version"]
    out = root / "target/dist"
    out.mkdir(exist_ok=True, parents=True)
    kit = out / (f"brc-{version}-{os_name}-{arch}" + (".zip" if windows else ".tar.gz"))
    files = {exe: root / "target/release" / exe}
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
    if windows:
        with zipfile.ZipFile(kit, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, path in files.items():
                archive.write(path, name)
    else:
        with tarfile.open(kit, "w:gz") as archive:
            for name, path in files.items():
                archive.add(path, name, recursive=False)
    sha = hashlib.sha256(kit.read_bytes()).hexdigest()
    Path(str(kit) + ".sha256").write_text(f"{sha}  {kit.name}\n", encoding="ascii")
    print(json.dumps({"archive": str(kit), "sha256": sha, "bytes": kit.stat().st_size}))


if __name__ == "__main__":
    main()
