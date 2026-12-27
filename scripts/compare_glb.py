"""Compare a trusted self-contained static GLB with a verified BRC module."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def image_hashes(folder):
    return {f"{i}.png": digest(folder / f"{i}.png") for i in range(1, 6)}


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
    report = dict(blender=bpy.app.version_string, geometry=geo, base_color=rgb,
                  images=image_hashes(work / "images"),
                  gate_passed=geo["passed"] and rgb["passed"], release_verified=False)
    (work / "result.json").write_text(json.dumps(report, allow_nan=False), encoding="utf-8")


# Independently check the ordered slots and edge-on substitutions in mobile-matrix.md.
VIEW_SLOTS = (
    ((1, 0, 0), (1, -2, 3)),
    ((0, 1, 0), (3, 1, -2)),
    ((0, 0, 1), (-2, 3, 1)),
    ((1, 1, 1), (2, 1, 3)),
    ((-2, 1, 1), (1, 3, 2)),
)


def valid_directions(directions):
    return isinstance(directions, (list, tuple)) and len(directions) == len(VIEW_SLOTS) and all(
        isinstance(direction, (list, tuple))
        and all(type(x) is int for x in direction)
        and tuple(direction) in slot
        for direction, slot in zip(directions, VIEW_SLOTS, strict=True)
    )


def validate(report, job):
    """Check the Blender handoff against the same gates as the checkout verifier."""
    geo, rgb = report["geometry"], report["base_color"]
    for key in ("source_sha256", "module_sha256"):
        if not geo[key] == rgb[key] == job[key]:
            raise ValueError(f"{key} mismatch")
    for key in ("source_triangles", "module_triangles", "packet_sha256", "directions"):
        if geo[key] != rgb[key]:
            raise ValueError(f"inconsistent views: {key}")
    for view in (geo, rgb):
        if any(type(view[key]) is not int or view[key] <= 0 for key in ("source_triangles", "module_triangles")):
            raise ValueError("invalid triangle count")
        if not valid_directions(view["directions"]):
            raise ValueError("expected five different views")
    if not re.fullmatch("[0-9a-f]{64}", geo["packet_sha256"]):
        raise ValueError("invalid packet digest")
    for values in (geo["ious"], rgb["ious"], rgb["colors"]):
        if len(values) != 5 or not all(type(v) in (float, int) and 0 <= v <= 1 for v in values):
            raise ValueError("invalid five-view metrics")
    geometry_ok = min(geo["ious"]) >= 0.95
    color_ok = min(rgb["ious"]) >= 0.95 and max(rgb["colors"]) <= 0.06
    if (rgb["scope"] != "opaque_base_color" or geo["passed"] is not geometry_ok
            or rgb["passed"] is not color_ok or report["gate_passed"] is not (geometry_ok and color_ok)
            or report["release_verified"] is not False):
        raise ValueError("inconsistent review verdict")


@contextmanager
def workspace(parent, *, prefix=None):
    if os.name != "nt":
        with tempfile.TemporaryDirectory(prefix=prefix, dir=parent) as temp:
            yield Path(temp).resolve()
        return
    # Windows TemporaryDirectory applies an owner-only ACL that excludes
    # restricted tokens. Inherit the trusted project's permissions instead.
    work = parent.resolve() / ((prefix or ".brc-review-") + secrets.token_hex(16))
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
        validate(report, job)
        if digest(source) != job["source_sha256"] or digest(module) != job["module_sha256"]:
            raise ValueError("inputs changed during review")
        images = work / "images"
        if report["images"] != image_hashes(images):
            raise ValueError("images changed during review")
        reply = {"exit": 0 if report["gate_passed"] else 1, "result": report}
        output.mkdir()
        for name in report["images"]:
            (images / name).rename(output / name)
        with (output / "report.json").open("x", encoding="utf-8") as file:
            json.dump(reply, file, indent=2, allow_nan=False)
        return reply


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path)
    parser.add_argument("module", type=Path)
    parser.add_argument("output", type=Path, help="new directory under an existing parent")
    parser.add_argument("--blender", default=os.environ.get("BLENDER") or "blender")
    try:
        reply = compare(**vars(parser.parse_args()))
    except (OSError, ValueError, KeyError, TypeError, OverflowError, subprocess.SubprocessError) as error:
        reply = {"exit": 2, "error": str(error)}
    print(json.dumps(reply, allow_nan=False))
    return reply["exit"]


if __name__ == "__main__":
    if "bpy" in sys.modules and "--" in sys.argv:
        measure(Path(sys.argv[sys.argv.index("--") + 1]))
    else:
        sys.exit(main())
