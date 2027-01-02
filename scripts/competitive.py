"""Build independent GLBs for the pinned comparison. See docs/competitive.md."""

import argparse
import io
import json
import math
import platform
import shutil
import struct
import subprocess
import time
from pathlib import Path

import PIL
from PIL import Image

import mobile_compare as tools
from mobile_suite import ROOT, require, sha, work_env
from production_khronos import matches, pack_glb, scene_triangles
from production_polyhaven import download

CACHE = ROOT / ".local/competitive"
PINS = ROOT / "assets/competitive/polyhaven.json"
LIMITS = dict(triangles=6000, primitives=24, rgba_bytes=1310720, glb_bytes=3200000)
METHODS = ["blender", "gltfpack", "brc"]


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf8")


def sources(fetch):
    models = json.loads(PINS.read_bytes())["models"]
    known = "\n".join(
        p.read_text(encoding="utf8").lower()
        for p in (ROOT / "assets").rglob("*.json")
        if p.parent != PINS.parent
    )
    for key in ("asset", "sha256"):
        values = {row[key].lower() for row in models}
        require(len(models) == len(values) == 30, "expected 30 distinct props")
        require(not any(v in known for v in values), "asset in another manifest")
    CACHE.mkdir(parents=True, exist_ok=True)
    for row in models:
        path = CACHE / (row["asset"] + ".glb")
        if fetch and (not path.exists() or not matches(path.read_bytes(), row)):
            parts = {k: download(v) for k, v in row["files"].items()}
            data = pack_glb(parts.__getitem__, "model")
            require(matches(data, row), f"repacked digest mismatch: {path}")
            path.write_bytes(data)
        require(matches(path.read_bytes(), row), f"input changed: {path}")
    return models


def read_glb(path):
    data = path.read_bytes()
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", data)
    require((magic, version, length, kind) == (b"glTF", 2, len(data), b"JSON"), "bad GLB")
    doc = json.loads(data[20 : 20 + size])
    n, tag = struct.unpack_from("<I4s", data, 20 + size)
    (buf,) = doc["buffers"]
    require(tag == b"BIN\0" and 28 + size + n == length, "bad BIN")
    require("uri" not in buf and 0 <= n - buf["byteLength"] < 4, "bad buffer")
    require(not doc.get("animations") and not doc.get("skins"), "expected static GLB")
    return doc, data[28 + size :]


def view_bytes(view, binary):
    start = view.get("byteOffset", 0)
    end = start + view["byteLength"]
    require(view["buffer"] == 0 and 0 <= start < end <= len(binary), "bad view")
    return binary[start:end]


def images(doc, binary):
    for image in doc.get("images", []):
        require("uri" not in image, "external texture")
        view = doc["bufferViews"][image["bufferView"]]
        with Image.open(io.BytesIO(view_bytes(view, binary))) as im:
            require(im.format in ("JPEG", "PNG"), "unexpected encoding")
            yield image, im


def measure(path):
    doc, binary = read_glb(path)
    triangles = scene_triangles(doc, reject_instancing=True)
    require(triangles > 0, "empty scene")
    pending = list(doc["scenes"][doc.get("scene", 0)]["nodes"])
    primitives = 0
    while pending:
        node = doc["nodes"][pending.pop()]
        pending.extend(node.get("children", []))
        if "mesh" in node:
            primitives += len(doc["meshes"][node["mesh"]]["primitives"])
    sizes = []
    for _, im in images(doc, binary):
        im.load()
        sizes.append(im.size)
    return dict(
        triangles=triangles, primitives=primitives, materials=len(doc.get("materials", [])),
        sizes=sizes, rgba_bytes=sum(w * h * 4 for w, h in sizes),
        glb_bytes=path.stat().st_size, sha256=sha(path),
    )


def resize(path, output):
    """Use one proportional resize pass for both external reducers."""
    doc, binary = read_glb(path)
    pixels = sum(im.width * im.height for _, im in images(doc, binary))
    scale = math.sqrt(LIMITS["rgba_bytes"] / (4 * max(1, pixels)))
    if scale >= 1:
        shutil.copyfile(path, output)
        return
    replacements = {}
    for image, im in images(doc, binary):
        size = tuple(max(1, math.floor(n * scale)) for n in im.size)
        data = io.BytesIO()
        im.resize(size, Image.Resampling.LANCZOS).save(data, format="PNG")
        replacements[image["bufferView"]] = data.getvalue()
        image["mimeType"] = "image/png"
    payload = bytearray()
    for i, view in enumerate(doc["bufferViews"]):
        payload.extend(b"\0" * (-len(payload) % 4))
        blob = replacements[i] if i in replacements else view_bytes(view, binary)
        view.update(byteOffset=len(payload), byteLength=len(blob))
        payload.extend(blob)
    doc["buffers"][0]["byteLength"] = len(payload)
    payload.extend(b"\0" * (-len(payload) % 4))
    body = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    body += b" " * (-len(body) % 4)
    header = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(body) + len(payload), len(body), b"JSON")
    output.write_bytes(header + body + struct.pack("<I4s", len(payload), b"BIN\0") + payload)


def invoke(work, cmd, log, row):
    row[log + "_command"] = list(map(str, cmd))
    with (work / log).open("wb") as stream, (work / (log + ".err")).open("wb") as err:
        proc = subprocess.run(cmd, stdout=stream, stderr=err, cwd=work, env=work_env(work), timeout=120)
    row[log + "_exit"] = proc.returncode
    return proc.returncode


def prepare(work, source, count, method):
    work.mkdir()
    out = work / "output.glb"
    row = {}
    start = time.perf_counter()
    try:
        if method == "brc":
            cmd = [tools.BRC, "optimize", source, "--target", "roblox-mobile", "--format", "glb", "--json"]
            code = invoke(work, cmd, "build.json", row)
            row["ms"] = (time.perf_counter() - start) * 1000
            reply = json.loads((work / "build.json").read_bytes())
            require(code == reply["exit"], "inconsistent exit")
            if code:
                row["status"] = {1: "refused", 2: "error"}[code]
                row["reason"] = reply.get("error") or "see build.json for rejected candidates"
                return row
            selected = reply["result"]["selected"]
            out = work / selected["glb"]
            cmd = [tools.BRC, "verify", out, "--sha256", selected["glb_sha256"], "--json"]
            require(invoke(work, cmd, "verify.json", row) == 0, "verify failed")
            require(sha(out) == selected["glb_sha256"], "selected digest mismatch")
        else:
            intermediate = work / "reduced.glb"
            target = min(count, LIMITS["triangles"])
            if method == "blender":
                cmd = tools.reducer_command(method, source, intermediate, count, target)
            else:
                cmd = [tools.PACK, "-i", source, "-o", intermediate, "-noq",
                       "-si", str(target / count), "-sp", "-se", "1", "-sa"]
            require(invoke(work, cmd, "reduce.log", row) == 0, "reduction failed")
            row["reduction_ms"] = (time.perf_counter() - start) * 1000
            resize(intermediate, out)
            row["ms"] = (time.perf_counter() - start) * 1000
        row.update(status="built", file=out.relative_to(work.parent).as_posix(), costs=measure(out))
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        row.setdefault("ms", (time.perf_counter() - start) * 1000)
        row.update(status="error", reason=str(exc))
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    models = sources(args.fetch)
    tools.OUT.mkdir(parents=True, exist_ok=True)
    tools.install_pack(args.fetch)
    out = args.out.resolve()
    out.mkdir(parents=True)
    report = dict(
        limits=LIMITS, pins_sha256=sha(PINS), platform=platform.platform(),
        python=platform.python_version(), pillow=PIL.__version__,
        revision=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        blender=subprocess.check_output([tools.BLENDER, "-v"], text=True).splitlines()[0],
        tools={p.name: sha(p) for p in (tools.BLENDER, tools.BRC, tools.PACK)}, models=[],
    )
    for i, model in enumerate(models):
        name = model["asset"]
        folder = out / name
        folder.mkdir()
        original = folder / "original.glb"
        shutil.copyfile(CACHE / (name + ".glb"), original)
        costs = measure(original)
        require(costs["triangles"] == model["triangles"], "source count mismatch")
        rows = {"original": dict(status="built", file=original.name, costs=costs, ms=0)}
        offset = i % len(METHODS)
        for method in METHODS[offset:] + METHODS[:offset]:
            rows[method] = prepare(folder / method, original, costs["triangles"], method)
        for row in rows.values():
            if row["status"] == "built":
                row["over"] = [k for k, cap in LIMITS.items() if row["costs"][k] > cap]
        report["models"].append(dict(asset=name, rows=rows))
        save(out / "builds.json", report)
        print(name, *(k + "=" + v["status"] for k, v in rows.items()), flush=True)


if __name__ == "__main__":
    main()
