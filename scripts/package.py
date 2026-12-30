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
from xml.dom.minidom import Document

from kit import BRIDGE_FILES, REPO

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))["package"][
    "version"
]
TAG = f"v{VERSION}-alpha"

# Only flat Script projects with these exact ModuleScript children are supported.
PLUGINS = {
    "Pivots": ("Hierarchy", "Pivots"),
    "Sync": ("Sync",),
    "Audit": ("Audit", "Findings", "Shadows"),
}
STUDIO_FILES = (
    "studio/Sync/prepare.py",
    "studio/Sync/README.md",
    "studio/Audit/report.schema.json",
    "studio/Motion/WindSign.luau",
    "examples/wind-sign/generate.py",
)


def plugin_model(name, sources):
    """Match Rojo 7.6.1's XML layout, including Legacy RunContext on the root."""
    def element(parent, tag, attributes):
        child = parent.appendChild(doc.createElement(tag))
        for key, value in attributes.items():
            child.setAttribute(key, value)
        return child

    with Document() as doc:
        model = element(doc, "roblox", {"version": "4"})
        root = element(model, "Item", {"class": "Script", "referent": "0"})
        for index, (script, data) in enumerate(sources.items()):
            source = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            if not source.strip() or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", source):
                raise ValueError(f"Invalid XML source: {name}/{script}")
            item = root
            if index:
                item = element(root, "Item", {"class": "ModuleScript", "referent": str(index)})
            props = item.appendChild(doc.createElement("Properties"))
            element(props, "string", {"name": "Name"}).appendChild(doc.createTextNode(script))
            if not index:
                element(props, "token", {"name": "RunContext"}).appendChild(doc.createTextNode("0"))
            code = element(props, "string", {"name": "Source"})
            node = doc.createTextNode if "]]>" in source else doc.createCDATASection
            code.appendChild(node(source))
        return model.toprettyxml(indent="  ", encoding="utf-8").rstrip()


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key in Studio project")
    return result


def plugin_files(studio):
    """Bundle the reviewed projects and build each plugin from those same bytes."""
    files = {}
    for plugin, modules in PLUGINS.items():
        folder = studio / plugin
        prefix = f"studio/{plugin}/"
        name = f"BRC{plugin}"
        paths = {name: "Plugin.server.luau", **{m: f"{m}.luau" for m in modules}}
        project = "default.project.json"
        entries = [project, *paths.values()]
        # The 0.2.2 base has only the Audit library. Never accept a partial project.
        if plugin == "Audit" and VERSION == "0.2.2" and not any(
            os.path.lexists(folder / p) for p in entries if p != "Audit.luau"
        ):
            entries = ["Audit.luau"]
        for path in entries:
            file = folder / path
            if file.resolve() != file:
                raise ValueError(f"Linked Studio source: {file}")
            files[prefix + path] = kit_file(prefix + path, file, {})
        if project not in entries:
            continue
        tree = {"$path": paths[name], **{m: {"$path": paths[m]} for m in modules}}
        spec = json.loads(files[prefix + project], object_pairs_hook=unique_keys)
        if spec != {"name": name, "tree": tree}:
            raise ValueError(f"Unexpected Studio project: {folder / project}")
        sources = {key: files[prefix + path] for key, path in paths.items()}
        files[f"plugins/{name}.rbxmx"] = plugin_model(name, sources)
    return files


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
    plugins = plugin_files(ROOT / "studio")
    bundled = files | plugins
    return {name: kit_file(name, path, bundled) for name, path in files.items()} | plugins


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
