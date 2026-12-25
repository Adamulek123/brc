"""Import untouched GLBs into Blender and benchmark fit on each saved file."""

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def save():
    import bpy

    source, output = sys.argv[sys.argv.index("--") + 1 :]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if bpy.ops.import_scene.gltf(filepath=source) != {"FINISHED"}:
        raise ValueError("Blender import failed")
    if bpy.data.actions or bpy.data.armatures or bpy.data.shape_keys:
        raise ValueError("expected a static model")
    bpy.context.view_layer.update()
    bpy.ops.file.pack_all()
    if bpy.ops.wm.save_as_mainfile(filepath=output, compress=False) != {"FINISHED"}:
        raise ValueError("Blender save failed")


def measure(exe, work, request, *, timeout=1800):
    # Poll the actual descendants, never unrelated sessions. Wait for exit
    # before reading the reply, as for the native cold endpoint.
    import psutil

    configured = os.environ.get("BLENDER") or "blender"
    blender = Path(shutil.which(configured) or configured).resolve(strict=True)
    peak = 0
    saw_blender = False
    with (
        tempfile.TemporaryFile(dir=work) as inp,
        tempfile.TemporaryFile(dir=work) as out,
    ):
        start = time.perf_counter_ns()
        deadline = start + timeout * 1_000_000_000
        inp.write(json.dumps(request).encode())
        inp.seek(0)
        with psutil.Popen(
            [str(exe), "--json", "-"], cwd=work, stdin=inp, stdout=out
        ) as proc:
            while proc.poll() is None:
                try:
                    children = proc.children(recursive=True)
                    current = proc.memory_info().rss
                except psutil.NoSuchProcess:
                    proc.wait()
                    break
                if time.perf_counter_ns() >= deadline:
                    for process in [proc, *children]:
                        try:
                            process.kill()
                        except psutil.NoSuchProcess:
                            pass
                    proc.wait()
                    psutil.wait_procs(children, timeout=5)
                    raise subprocess.TimeoutExpired(str(exe), timeout)
                for child in children:
                    try:
                        current += child.memory_info().rss
                        if not saw_blender and Path(child.exe()).resolve() == blender:
                            saw_blender = True
                    except psutil.NoSuchProcess:
                        continue
                peak = max(peak, current)
                try:
                    proc.wait(timeout=0.01)
                except psutil.TimeoutExpired:
                    pass
            out.seek(0)
            raw = out.read()
            reply = json.loads(raw)
            wall = (time.perf_counter_ns() - start) / 1e6
            if reply["exit"] != proc.returncode or proc.returncode not in (0, 1):
                raise ValueError(reply.get("error", proc.returncode))
    if not saw_blender:
        raise ValueError("missed Blender in memory samples")
    return reply, {
        "wall_ms": round(wall, 3),
        "peak_bytes": peak,
        "reply_bytes": len(raw),
    }


def distinct_faces(source):
    """Blender validates away duplicate faces within each indexed primitive."""
    raw = source.read_bytes()
    size = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20 : 20 + size])
    counts = []
    for mesh in doc["meshes"]:
        count = 0
        for prim in mesh["primitives"]:
            acc = doc["accessors"][prim["indices"]]
            view = doc["bufferViews"][acc["bufferView"]]
            if "sparse" in acc or "byteStride" in view or prim.get("mode", 4) != 4:
                raise ValueError("expected contiguous triangle indices")
            offset = 28 + size + view.get("byteOffset", 0) + acc.get("byteOffset", 0)
            code = {5121: "B", 5123: "H", 5125: "I"}[acc["componentType"]]
            fmt = "<3" + code
            stride = struct.calcsize(fmt)
            indices = memoryview(raw)[offset : offset + stride * (acc["count"] // 3)]
            count += len({tuple(sorted(t)) for t in struct.iter_unpack(fmt, indices)})
        counts.append(count)

    def faces(index):
        node = doc["nodes"][index]
        own = counts[node["mesh"]] if "mesh" in node else 0
        return own + sum(faces(child) for child in node.get("children", []))

    return sum(faces(root) for root in doc["scenes"][doc.get("scene", 0)]["nodes"])


def saved(args, model, dest, verify_pack):
    from mobile_suite import POLICIES, ROOT, require, sha

    os.environ["BRC_ROOT"] = str(ROOT)
    os.environ["BLENDER"] = args.blender
    path = dest / "input.blend"
    cmd = [
        args.blender,
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        "--python",
        str(Path(__file__).resolve()),
        "--",
        str(ROOT / model["path"]),
        str(path),
    ]
    p = subprocess.run(cmd, cwd=dest, capture_output=True, check=False, timeout=600)
    if p.returncode:
        raise RuntimeError((p.stdout + p.stderr)[-1800:])
    original = dict(model, path=str(path), sha256=sha(path))
    spec = {"fit": dict(POLICIES["standard"], input=str(path)), "brief": True}
    rows = None
    samples = []
    for _ in range(args.trials):
        with tempfile.TemporaryDirectory(dir=dest) as tmp:
            work = Path(tmp)
            reply, sample = measure(args.exe, work, spec, timeout=args.saved_timeout)
            if (
                rows is None
                and reply["result"]["control"]["source_triangles"] != model["triangles"]
            ):
                original["triangles"] = distinct_faces(ROOT / model["path"])
            observed = verify_pack(
                original, ["standard"], work, dest, reply["exit"], [reply]
            )
            require(
                rows is None or observed == rows,
                "different output across saved file trials",
            )
            samples.append(sample)
            rows = observed
    require(sha(path) == original["sha256"], "saved file changed during compilation")
    rows["standard"]["blend_bytes"] = path.stat().st_size
    rows["standard"]["duplicate_faces_removed"] = (
        model["triangles"] - original["triangles"]
    )
    rows["standard"]["blend_sha256"] = original["sha256"]
    path.unlink()
    return rows, {"cold": samples}


if __name__ == "__main__":
    save()
