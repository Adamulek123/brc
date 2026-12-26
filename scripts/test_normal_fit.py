"""Check relief transfer, per-request isolation and hard budgets in the installed kit."""

import json
import math
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


def relief(root, *, transmission=False):
    # Four smooth ridges on a 32 by 32 quad grid, with an initially flat map.
    verts = []
    uv = []
    normals = []
    ind = []
    count = 32
    for j in range(count + 1):
        for i in range(count + 1):
            x = i / count
            y = j / count
            v = math.tau * x * 4
            z = 0.006 * math.cos(v)
            verts.extend([x, y, z])
            dx = 0.006 * math.tau * 4 * math.sin(v)
            h = math.hypot(dx, 1.0)
            normals.extend([dx / h, 0.0, 1.0 / h])
            uv.extend([x, 1 - y])
            if i < count and j < count:
                a = j * (count + 1) + i
                b = a + count + 1
                ind.extend([a, a + 1, b, b, a + 1, a + count + 2])
    chunks = []
    accessors = []
    views = []
    for values, w, t in [
        (verts, 3, "f"),
        (normals, 3, "f"),
        (uv, 2, "f"),
        (ind, 1, "I"),
    ]:
        raw = struct.pack("<" + t * len(values), *values)
        views.append(
            {"buffer": 0, "byteOffset": sum(map(len, chunks)), "byteLength": len(raw)}
        )
        accessors.append(
            {
                "bufferView": len(chunks),
                "componentType": 5126 if t == "f" else 5125,
                "count": len(values) // w,
                "type": {3: "VEC3", 2: "VEC2", 1: "SCALAR"}[w],
            }
        )
        chunks.append(raw)
    accessors[0].update(min=[0, 0, -0.006], max=[1, 1, 0.006])
    binary = b"".join(chunks)
    glb = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                        "indices": 3,
                        "material": 0,
                    }
                ]
            }
        ],
        "materials": [{"name": "metal"}],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(binary)}],
    }
    if transmission:
        ext = "KHR_materials_transmission"
        glb["extensionsUsed"] = [ext]
        glb["materials"][0]["extensions"] = {ext: {"transmissionFactor": 0.55}}
    d = json.dumps(glb).encode()
    d += (-len(d) % 4) * b" "
    (root / ("glass.glb" if transmission else "fan.glb")).write_bytes(
        b"glTF"
        + struct.pack("<III", 2, 28 + len(d) + len(binary), len(d))
        + b"JSON"
        + d
        + struct.pack("<I", len(binary))
        + b"BIN\x00"
        + binary
    )


def check(exe, root):
    relief(root)
    job = {
        "input": "fan.glb",
        "triangles": 64,
        "texture_bytes": 1310720,
        "packet_bytes": 3200000,
        "parts": 24,
        "adaptive": True,
        "coverage_control": True,
    }
    baked = {**job, "bake_normals": True}

    def invoke(request, expected):
        p = subprocess.run(
            [exe, "--json", "-"],
            check=False,
            cwd=root,
            input=json.dumps(request).encode(),
            capture_output=True,
        )
        assert p.returncode == expected, (p.stderr, p.stdout[:500])
        return json.loads(p.stdout)["result"]

    batch = invoke([job, baked, job], 0)["fits"]
    a, b, c = [x["result"]["selected"] for x in batch]

    def data(x):
        return (root / x["module"]).read_bytes()

    assert data(a) == data(c) != data(b)
    assert b["actual"]["texture_rgba_bytes"] > a["actual"]["texture_rgba_bytes"]
    assert b["actual"]["triangles"] == a["actual"]["triangles"] <= 64
    assert data(invoke({"fit": baked}, 0)["selected"]) == data(b)
    limited = invoke({"fit": {**baked, "texture_bytes": 16}}, 1)
    assert limited["selected"] is None

    # An explicit reference forces serial execution even on this small GLB.
    # Check both directions across a budget change and a failed row.
    ref = batch[0]["result"]["control"]["reference"]
    external = dict(job, coverage_control=False, reference=ref)
    missing = dict(external, reference="missing.png")
    for first, second, before, after in [(job, baked, a, b), (baked, job, b, a)]:
        other = dict(external, bake_normals=second.get("bake_normals", False))
        jobs = [first, dict(other, texture_bytes=0), other, missing, second]
        rows = invoke(jobs, 2)["fits"]
        assert [row["exit"] for row in rows] == [0, 1, 0, 2, 0]
        assert data(rows[0]["result"]["selected"]) == data(before)
        assert data(rows[2]["result"]["selected"]) == data(after)
        assert data(rows[4]["result"]["selected"]) == data(after)

    # Coalescing before scheduling could pair the third file with the fan
    # and send its translucent pixels to the opaque-only renderer.
    relief(root, transmission=True)
    glass = dict(job, input="glass.glb")
    tail = invoke([job, baked, glass], 0)["fits"][2]["result"]["selected"]
    assert data(tail) == data(invoke({"fit": glass}, 0)["selected"])

    def automatic(texture_bytes):
        profile = {
            "triangles": 64,
            "parts": 24,
            "texture_bytes": texture_bytes,
            "packet_bytes": 3200000,
        }
        (root / "brc.json").write_text(
            json.dumps({"version": 1, "profiles": {"standard": profile}})
        )
        return invoke(
            {
                "op": "optimize",
                "input": "fan.glb",
                "target": "roblox-mobile",
                "brief": True,
            },
            0,
        )

    rich = automatic(1310720)["selected"]
    assert rich["decisions"]["normal_transfer"] and data(rich) == data(b)
    tight = automatic(a["actual"]["texture_rgba_bytes"])
    assert tight["selected"]["decisions"]["retried_without_transfer"]
    assert tight["candidates"][0]["violations"] and data(tight["selected"]) == data(a)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=".") as scratch:
        check(Path(sys.argv[1]).resolve(), Path(scratch).resolve())
