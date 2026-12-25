"""Compare a trusted self-contained static GLB with a verified BRC module."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def measure(work):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import bpy
    import production_colors as color
    import production_views as geometry

    job = json.loads((work / "job.json").read_bytes())
    color.flags(Path(job["source"]))  # Reject external resources before importing.
    geo = geometry.compare(job)
    geometry.references.cache_clear()
    rgb = color.compare(job, work / "images")
    for key in ("source_triangles", "module_triangles", "packet_sha256", "directions"):
        if geo[key] != rgb[key]:
            raise ValueError(f"inconsistent views: {key}")
    if not len(geo["ious"]) == len(rgb["ious"]) == len(rgb["colors"]) == 5:
        raise ValueError("incomplete view set")
    report = dict(blender=bpy.app.version_string, geometry=geo, base_color=rgb,
                  gate_passed=geo["passed"] and rgb["passed"], release_verified=False)
    (work / "result.json").write_text(json.dumps(report, allow_nan=False), encoding="utf-8")


@contextmanager
def workspace(parent):
    if os.name != "nt":
        with tempfile.TemporaryDirectory(dir=parent) as temp:
            yield Path(temp).resolve()
        return
    # Windows TemporaryDirectory applies an owner-only ACL that excludes
    # restricted tokens. Inherit the trusted project's permissions instead.
    work = parent.resolve() / (".brc-review-" + secrets.token_hex(16))
    work.mkdir()
    try:
        yield work
    finally:
        shutil.rmtree(work)


def compare(source, module, output, blender):
    if output.exists() or output.is_symlink():
        raise ValueError("choose a new output directory")
    source, module = source.resolve(strict=True), module.resolve(strict=True)
    if source.suffix.lower() != ".glb" or module.suffix.lower() != ".rbxmx":
        raise ValueError("expected source.glb and Scene.rbxmx")
    executable = shutil.which(blender)
    if not executable:
        raise ValueError("Blender 4.5 not found. Set BLENDER or pass --blender with the executable path.")
    job = dict(source=str(source), module=str(module),
               source_sha256=digest(source), module_sha256=digest(module))
    with workspace(output.parent) as work:
        (work / "job.json").write_text(json.dumps(job), encoding="utf-8")
        command = [str(Path(executable).resolve()), "-b", "--factory-startup", "--disable-autoexec",
                   "--python-exit-code", "2", "--python", str(Path(__file__).resolve()),
                   "--", str(work)]
        subprocess.run(command, cwd=work, check=True, stdout=sys.stderr, timeout=1200,
                       env={**os.environ, "TEMP": str(work), "TMP": str(work), "TMPDIR": str(work)})
        report = json.loads((work / "result.json").read_bytes())
        if digest(source) != job["source_sha256"] or digest(module) != job["module_sha256"]:
            raise ValueError("inputs changed during review")
        images = work / "images"
        report["images"] = {f"{i}.png": digest(images / f"{i}.png") for i in range(1, 6)}
        reply = {"exit": 0 if report["gate_passed"] else 1, "result": report}
        output.mkdir()
        for name in report["images"]:
            (images / name).rename(output / name)
        with (output / "report.json").open("x", encoding="utf-8") as file:
            json.dump(reply, file, indent=2, allow_nan=False)
        return reply


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path)
    parser.add_argument("module", type=Path)
    parser.add_argument("output", type=Path, help="new directory under an existing parent")
    parser.add_argument("--blender", default=os.environ.get("BLENDER") or "blender")
    try:
        reply = compare(**vars(parser.parse_args()))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        reply = {"exit": 2, "error": str(error)}
    print(json.dumps(reply, allow_nan=False))
    return reply["exit"]


if __name__ == "__main__":
    if "bpy" in sys.modules and "--" in sys.argv:
        measure(Path(sys.argv[sys.argv.index("--") + 1]))
    else:
        sys.exit(main())
