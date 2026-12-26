"""Compare one trusted static GLB and one BRC scene module in five Blender views."""

import argparse
import base64
import hashlib
import json
import os
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from production_suite import ROOT, apply_colors, apply_views, check_views, require, sha

INPUT_ERRORS = (
    OSError,
    TypeError,
    ValueError,
    RuntimeError,
    LookupError,
    AttributeError,
    ArithmeticError,
    ET.ParseError,
    struct.error,
    subprocess.SubprocessError,
)


def pin(path, expected=None):
    require(path.is_file(), f"expected file {path}")
    digest = sha(path)
    if expected is not None:
        require(digest == expected.lower(), f"SHA-256 mismatch for {path.name}")
    return digest


def source_snapshot(source, work, pinned):
    """Make relative PNG/JPEGs self-contained for production_colors.flags()."""
    with source.open("rb") as f:
        magic, version, length, size, kind = struct.unpack("<4sIII4s", f.read(20))
        require(
            (magic, version, kind) == (b"glTF", 2, b"JSON")
            and length == source.stat().st_size
            and size <= length - 20,
            "expected complete GLB 2.0",
        )
        doc = json.loads(f.read(size))
        require(
            all("uri" not in b for b in doc["buffers"]),
            "embed geometry buffers inside the GLB",
        )
        images = []
        for i, image in enumerate(doc.get("images", [])):
            uri = image.get("uri", "")
            if "uri" not in image or uri.startswith("data:"):
                continue
            rel = unquote(uri, errors="strict")
            require(
                not any(c in rel for c in ":\\?#")
                and all(part not in ("", ".", "..") for part in rel.split("/")),
                "expected a relative local image path",
            )
            path = (source.parent / rel).resolve(strict=True)
            mime = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg"}.get(
                path.suffix.lower()
            )
            require(
                mime and path.is_relative_to(source.parent) and path.is_file(),
                "expected a PNG or JPEG under the source folder",
            )
            require(path.stat().st_size <= 64 << 20, "external texture exceeds 64 MiB")
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            require(
                pinned.setdefault(path, digest) == digest, "external texture changed"
            )
            images.append({"index": i, "uri": uri, "sha256": digest})
            image["uri"] = f"data:image/{mime};base64," + base64.b64encode(data).decode(
                "ascii"
            )
        if not images:
            return source, images
        staged = work / "source.glb"
        header = json.dumps(doc, allow_nan=False, separators=(",", ":")).encode()
        header += b" " * (-len(header) % 4)
        with staged.open("xb") as dst:
            dst.write(
                struct.pack(
                    "<4sIII4s",
                    magic,
                    version,
                    length - size + len(header),
                    len(header),
                    kind,
                )
            )
            dst.write(header)
            shutil.copyfileobj(f, dst)
        return staged, images


def scene_cost(module):
    # Unlike mobile_suite.packet_cost(), allow desktop maps and additional LODs.
    xml = ET.parse(module)
    (first,) = xml.findall("./Item[@class='ModuleScript']/Item[@class='StringValue']")
    name = "Properties/string[@name='Name']"
    parts = sorted(
        first.findall("./Item[@class='StringValue']"),
        key=lambda x: int(x.findtext(name)),
    )
    require(
        all(p.findtext(name) == str(i) for i, p in enumerate(parts, 1)),
        "missing or duplicate packet chunk",
    )
    raw = "".join(
        p.findtext("Properties/string[@name='Value']") for p in [first, *parts]
    ).encode()
    key = hashlib.sha256(raw).hexdigest()
    require(
        first.findtext("Properties/string[@name='Name']") == "model/1-" + key,
        "packet digest mismatch",
    )
    packet = json.loads(raw)
    triangles = sum(len(part["levels"][0]) // 3 for part in packet["parts"])
    texture = 0
    for row in packet["maps"].values():
        size = row["size"]
        require(type(size) is int and 1 <= size <= 1024, "invalid scene map size")
        actual = len(base64.b64decode(row["rgba"], validate=True))
        require(actual == 4 * size * size, "invalid scene map payload")
        texture += actual
    return key, {
        "triangles": triangles,
        "texture_rgba_bytes": texture,
        "packet_bytes": len(raw),
    }


def blender_main(work):
    import bpy
    import production_colors
    import production_views

    job = json.loads((work / "job.json").read_bytes())
    try:
        geo = production_views.compare(job)
        production_views.references.cache_clear()
        rgb = production_colors.compare(job, work / "images" if job["images"] else None)
        data = {
            "geometry": {"id": "asset", **geo},
            "color": {"id": "asset", **rgb},
            "blender": bpy.app.version_string,
        }
        if job["lit"]:
            from verify_lighting import compare

            data["lit"] = compare(job, work)
    except INPUT_ERRORS as exc:
        data = {"error": f"{type(exc).__name__}: {exc}"}
    with (work / "result.json").open("x", encoding="utf-8") as file:
        json.dump(data, file, allow_nan=False)


def evaluate(blender, work, job, actual):
    with (work / "job.json").open("x", encoding="utf-8") as f:
        json.dump(job, f)
    command = [
        blender,
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        "--python",
        str(Path(__file__).resolve()),
        "--",
        str(work),
    ]
    with (work / "blender.log").open("xb+") as log:
        proc = subprocess.run(
            command,
            check=False,
            cwd=work,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=1200,
            env={
                **os.environ,
                "TEMP": str(work),
                "TMP": str(work),
                "TMPDIR": str(work),
            },
        )
        if proc.returncode:
            log.seek(max(0, log.tell() - 1600))
            raise RuntimeError(
                f"Blender exit {proc.returncode}: {log.read().decode(errors='replace')}"
            )
    result = json.loads((work / "result.json").read_bytes())
    if "error" in result:
        raise ValueError(result["error"])
    geo, rgb = result["geometry"], result["color"]
    row = {"source_triangles": geo["source_triangles"], "actual": actual}
    rows = {"asset": row}
    require(
        geo["source_triangles"] == rgb["source_triangles"] > 0,
        "source triangle count changed",
    )
    check_views([job], [geo], rows)
    check_views([job], [rgb], rows)
    apply_views(rows, [geo])
    apply_colors(rows, [rgb])
    if job["lit"]:
        lit = result["lit"]
        views = lit["views"]
        require(
            len(views) == 6
            and {(v["pitch"], v["yaw"], v["light_scale"]) for v in views}
            == {
                (pitch, yaw, s)
                for pitch, yaw in ((-15, 20), (35, 115), (60, 230))
                for s in (0.25, 1.0)
            },
            "missing lit views",
        )
        for v in views:
            require(
                0 <= v["iou"] <= 1
                and 0 <= v["color"] <= 1
                and v["passed"] is (v["iou"] >= 0.95 and v["color"] <= 0.06),
                "invalid lit verdict",
            )
        require(
            lit["passed"] is all(v["passed"] for v in views), "inconsistent lit result"
        )
        row["lit"] = lit
        if not lit["passed"] and row["status"] == "passed":
            row["status"] = "lighting"
    row.update(
        blender=result["blender"],
        min_silhouette_iou=min(geo["ious"]),
        min_color_iou=min(rgb["ious"]),
        max_color_mae=max(rgb["colors"]),
    )
    return row


def verify(args, work):
    binary = shutil.which(args.blender)
    require(binary, "set BLENDER or --blender to a Blender 4.5 executable")
    blender = Path(binary).resolve(strict=True)
    output = args.output
    if output is not None:
        require(
            output.parent.is_dir() and not output.exists() and not output.is_symlink(),
            "choose a fresh output directory under an existing parent",
        )
    source = args.source.resolve(strict=True)
    module = args.module.resolve(strict=True)
    require(
        source.suffix.lower() == ".glb" and module.suffix.lower() == ".rbxmx",
        "expected source.glb and Scene.rbxmx",
    )
    src_sha = pin(source, args.source_sha256)
    mod_sha = pin(module, args.module_sha256)
    pinned = {source: src_sha, module: mod_sha}
    key, actual = scene_cost(module)
    snapshot, images = source_snapshot(source, work, pinned)
    if args.manifest:
        pinned[args.manifest] = pin(args.manifest)
        manifest = json.loads(args.manifest.read_bytes())
        require(
            manifest["source_sha256"] == src_sha
            and manifest["studio_key"] == "model/1-" + key,
            "manifest source or packet digest mismatch",
        )
        require(
            manifest["triangles"][0] == actual["triangles"]
            and manifest["packet_bytes"] == actual["packet_bytes"]
            and manifest["texture_rgba_bytes"] == actual["texture_rgba_bytes"],
            "manifest costs mismatch",
        )
        require(
            sorted(manifest.get("external_images", []), key=lambda img: img["index"])
            == images,
            "manifest external texture mismatch",
        )
    job = {
        "id": "asset",
        "source": str(snapshot),
        "module": str(module),
        "source_sha256": src_sha if snapshot == source else sha(snapshot),
        "module_sha256": mod_sha,
        "packet_sha256": key,
        "images": output is not None,
        "lit": args.lit,
    }
    row = evaluate(blender, work, job, actual)
    for path, digest in pinned.items():
        pin(path, digest)
    row.update(
        source_sha256=src_sha,
        module_sha256=mod_sha,
        packet_sha256=key,
        manifest_sha256=pinned.get(args.manifest),
        external_images=images,
        evaluated_glb_sha256=job["source_sha256"],
        limits={"min_iou": 0.95, "max_color_mae": 0.06},
        gate_passed=row["status"] == "passed",
        release_verified=False,
    )
    reply = {"exit": 0 if row["gate_passed"] else 1, "result": row}
    if output is not None:
        output.mkdir()
        row["images"] = []
        for i in range(1, 6):
            name = f"{i}.png"
            with (
                (work / "images" / name).open("rb") as src,
                (output / name).open("xb") as dst,
            ):
                shutil.copyfileobj(src, dst)
            row["images"].append({"file": name, "sha256": sha(output / name)})
        if args.lit:
            for label in ("source", "module"):
                for angle in range(1, 4):
                    for light in range(1, 3):
                        name = f"{label}-{angle}-{light}.png"
                        with (
                            (work / name).open("rb") as src,
                            (output / name).open("xb") as dst,
                        ):
                            shutil.copyfileobj(src, dst)
                        row["images"].append(
                            {"file": name, "sha256": sha(output / name)}
                        )
        with (output / "report.json").open("x", encoding="utf-8") as file:
            json.dump(reply, file, indent=2, allow_nan=False)
    return reply


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


@contextmanager
def workspace(parent):
    if os.name != "nt":
        with tempfile.TemporaryDirectory(prefix="verify-", dir=parent) as temp:
            yield Path(temp).resolve()
        return
    # Windows TemporaryDirectory applies an owner-only ACL that excludes
    # restricted tokens. Inherit the trusted project's permissions instead.
    work = parent.resolve() / ("verify-" + secrets.token_hex(16))
    work.mkdir()
    try:
        yield work
    finally:
        shutil.rmtree(work)


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path)
    parser.add_argument("module", type=Path)
    parser.add_argument("--blender", default=os.environ.get("BLENDER") or "blender")
    parser.add_argument(
        "--manifest", type=Path, help="optional original native GLB build manifest"
    )
    parser.add_argument("--source-sha256")
    parser.add_argument("--module-sha256")
    parser.add_argument(
        "--lit",
        action="store_true",
        help="also require six independent Cycles comparisons",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="fresh directory for five comparison images and report.json",
    )
    try:
        args = parser.parse_args()
        scratch = ROOT / ".local"
        scratch.mkdir(exist_ok=True)
        with workspace(scratch) as work:
            reply = verify(args, work)
    except INPUT_ERRORS as exc:
        reply = {"exit": 2, "error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(reply, allow_nan=False))
    return reply["exit"]


if __name__ == "__main__":
    if "bpy" in sys.modules and "--" in sys.argv:
        blender_main(Path(sys.argv[sys.argv.index("--") + 1]))
    else:
        sys.exit(main())
