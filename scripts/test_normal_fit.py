"""Check relief transfer, per-request isolation and hard budgets in the installed kit."""

import base64
import json
import math
import struct
import sys
import tempfile
from pathlib import Path

from test_kit import runner
from test_source import encode_glb, rgb_png
from test_pack import payload


def relief(root, *, transmission=False, textured=False):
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
    if textured:
        glb["images"] = [{"uri": "bars.png"}]
        glb["textures"] = [{"source": 0}]
        glb["materials"][0]["pbrMetallicRoughness"] = {
            "baseColorTexture": {"index": 0},
            "metallicFactor": 0.0,
        }
    if transmission:
        ext = "KHR_materials_transmission"
        glb["extensionsUsed"] = [ext]
        glb["materials"][0]["extensions"] = {ext: {"transmissionFactor": 0.55}}
    path = root / ("glass.glb" if transmission else "fan.glb")
    path.write_bytes(encode_glb(glb, binary))


def normal_map(module):
    packet, _ = payload(module)
    normal = packet["maps"]["NormalMap"]
    rgba = base64.b64decode(normal["rgba"], validate=True)
    assert rgba and len(rgba) == 4 * normal["size"] ** 2
    return rgba


def check(exe, root):
    relief(root)
    limits = {
        "triangles": 64,
        "texture_bytes": 1310720,
        "packet_bytes": 3200000,
        "parts": 24,
    }
    job = {
        "input": "fan.glb",
        **limits,
        "adaptive": True,
        "coverage_control": True,
    }
    baked = {**job, "bake_normals": True}

    run = runner(exe, root)
    batch = run("-", request=[job, baked, job])["fits"]
    a, b, c = [x["result"]["selected"] for x in batch]

    def data(x):
        return (root / x["module"]).read_bytes()

    assert data(a) == data(c) != data(b)
    flat = normal_map(root / a["module"])
    assert flat == bytes((128, 128, 255, 255)) * (len(flat) // 4)
    relief_map = normal_map(root / b["module"])
    # The ridges slope in both X directions. Overlap texels can remain flat.
    x, y, z = (relief_map[i::4] for i in range(3))
    assert min(x) < 128 < max(x)
    assert max(x) - min(x) > max(y) - min(y) and min(z) > 240
    assert b["actual"]["texture_rgba_bytes"] > a["actual"]["texture_rgba_bytes"]
    assert b["actual"]["triangles"] == a["actual"]["triangles"] <= 64
    standalone = run("-", request={"fit": baked})["selected"]
    assert data(standalone) == data(b)

    def check_overrun(candidate, limit):
        assert "texture_rgba_bytes" in candidate["violations"], candidate
        assert candidate["actual"]["texture_rgba_bytes"] > limit, candidate

    limit = 16
    limited = run("-", request={"fit": {**baked, "texture_bytes": limit}}, code=1)
    assert limited["selected"] is None and limited["resource_passed"] is False
    check_overrun(limited["candidates"][0], limit)

    # An explicit reference forces serial execution even on this small GLB.
    # Check both directions across a budget change and a failed row.
    ref = batch[0]["result"]["control"]["reference"]
    external = dict(job, coverage_control=False, reference=ref)
    missing = dict(external, reference="missing.png")
    for first, second, before, after in [(job, baked, a, b), (baked, job, b, a)]:
        other = dict(external, bake_normals=second.get("bake_normals", False))
        jobs = [first, dict(other, texture_bytes=0), other, missing, second]
        rows = run("-", request=jobs, code=2)["fits"]
        assert [row["exit"] for row in rows] == [0, 1, 0, 2, 0]
        assert data(rows[0]["result"]["selected"]) == data(before)
        assert data(rows[2]["result"]["selected"]) == data(after)
        assert data(rows[4]["result"]["selected"]) == data(after)

    # Coalescing before scheduling could pair the third file with the fan
    # and send its translucent pixels to the opaque-only renderer.
    relief(root, transmission=True)
    glass = dict(job, input="glass.glb")
    tail = run("-", request=[job, baked, glass])["fits"][2]["result"]["selected"]
    assert data(tail) == data(run("-", request={"fit": glass})["selected"])

    def automatic(texture_bytes):
        profile = dict(limits, texture_bytes=texture_bytes)
        (root / "brc.json").write_text(
            json.dumps({"version": 1, "profiles": {"standard": profile}})
        )
        return run(
            "-",
            request={
                "op": "optimize",
                "format": "module",
                "input": job["input"],
                "target": "roblox-mobile",
                "brief": True,
            },
        )

    rich = automatic(limits["texture_bytes"])["selected"]
    assert rich["decisions"]["normal_transfer"] and data(rich) == data(b)
    flat_limit = a["actual"]["texture_rgba_bytes"]
    tight = automatic(flat_limit)
    assert tight["selected"]["decisions"]["retried_without_transfer"]
    check_overrun(tight["candidates"][0], flat_limit)
    assert data(tight["selected"]) == data(a)


def packet_limits(exe, root):
    relief(root, textured=True)
    run = runner(exe, root)
    request = {"op": "optimize", "input": "fan.glb", "profile": "custom", "format": "module"}
    limits = dict(triangles=1200, texture_bytes=800000, packet_bytes=1000000, parts=1)

    def policy(cap):
        profile = dict(limits, packet_bytes=cap)
        (root / "brc.json").write_text(
            json.dumps({"version": 1, "profiles": {"custom": profile}})
        )

    # A ramp favors geometry. Stripes benefit from the larger atlas. The
    # narrowest stripes fail at 128px, so the ordinary search must continue.
    for step, choice in [(0, "geometry"), (2, "geometry"), (8, "texture")]:
        values = range(256) if not step else [220, 50] * (128 // step)
        row = b"".join(bytes([x]) * (3 * (step or 1)) for x in values)
        (root / "bars.png").write_bytes(rgb_png(256, 256, [row] * 256))
        policy(limits["packet_bytes"])
        # Measure the ordinary no-transfer packet, then miss it by 500 bytes.
        fit = dict(input="fan.glb", adaptive=True, coverage_control=True, **limits)
        flat = run("-", request={"fit": fit})
        cap = flat["selected"]["actual"]["packet_bytes"] - 500
        policy(cap)
        plan = run("-", request=dict(request, plan=True))
        assert plan["plan"]["packet_refit"]["max_extra_trials"] == 1
        for options in ({"fast": True}, {"reference": flat["control"]["reference"]}):
            other = run("-", request=dict(request, plan=True, **options))
            assert "packet_refit" not in other["plan"]
        manual = run("-", request={"fit": dict(fit, packet_bytes=cap)})
        assert manual["selected"]["atlas_size"] == (256 if step == 2 else 128)
        assert all(c["budget"] in (1200, 600) for c in manual["candidates"])
        before = set(root.rglob("Scene.rbxmx"))
        tight = run("-", request=request)
        selected = tight["selected"]
        assert selected["decisions"]["packet_choice"] == choice
        assert selected["decisions"]["review_other_angles"]
        # A deferred fit must export only the winner, whichever strategy won.
        prior = set(root.rglob("Scene.glb"))
        exported = run("-", request=dict(request, format="glb"))
        winner = exported["selected"]
        for key in ("actual", "metrics", "decisions", "atlas_size", "budget"):
            assert winner[key] == selected[key], key
        assert set(root.rglob("Scene.glb")) - prior == {root / winner["glb"]}
        assert sum("glb" in c for c in exported["candidates"]) == 1
        assert all("module" not in c for c in exported["candidates"])
        run("verify", winner["glb"], "--sha256", winner["glb_sha256"])
        auto = run("-", request=dict(request, format="auto"))
        assert auto["selected"]["glb_sha256"] == winner["glb_sha256"]
        assert auto["selected"]["decisions"] == winner["decisions"]
        assert set(root.rglob("Scene.glb")) - prior == {
            root / winner["glb"], root / auto["selected"]["glb"]
        }
        if step == 2:
            assert selected["budget"] == 600 and selected["atlas_size"] == 256
            assert any(
                c["atlas_size"] == 128 and c["visual_passed"] is False
                for c in tight["candidates"]
            )
        assert set(root.rglob("Scene.rbxmx")) - before == {root / selected["module"]}
        run("verify", selected["module"])
        assert tight["limits"] == dict(
            triangles=1200, texture_rgba_bytes=800000, packet_bytes=cap, mesh_parts=1
        )
        assert all(selected["actual"][k] <= v for k, v in tight["limits"].items())
        retries = [c for c in tight["candidates"] if c["decisions"].get("packet_refit")]
        assert len(retries) == 1 and retries[0]["visual_passed"]
        assert tight["candidates"][0]["decisions"]["normal_transfer"]
        assert tight["candidates"][1]["decisions"]["retried_without_transfer"]
        assert retries[0]["decisions"]["retried_without_transfer"]
        assert retries[0]["atlas_size"] == 256 and 900 <= retries[0]["budget"] < 1200
        manifest_path = root / selected["evidence"] / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        assert manifest["resources"]["limits"] == tight["limits"]
        assert manifest["game_module"] == selected["module"]
        assert manifest["comparison"]["metrics"] == selected["metrics"]
        brief = run("-", request=dict(request, brief=True))
        assert brief["selected"]["decisions"] == selected["decisions"]
        assert (root / brief["selected"]["module"]).read_bytes() == (
            root / selected["module"]
        ).read_bytes()

    # With all 2048 source triangles the normal map is flat. The retry
    # reduces the mesh, activating the bake and overflowing the packet again.
    # It must yield to the ordinary 128px candidate without another retry.
    limits["triangles"] = 2048
    policy(limits["packet_bytes"])
    full = run("-", request=request)["selected"]
    assert not full["decisions"]["normal_transfer"]
    policy(full["actual"]["packet_bytes"] - 500)
    fallback = run("-", request=request)
    retries = [c for c in fallback["candidates"] if c["decisions"].get("packet_refit")]
    assert len(retries) == 1 and retries[0]["violations"] == ["packet_bytes"]
    assert retries[0]["decisions"]["normal_transfer"] and not retries[0]["module"]
    assert fallback["selected"]["atlas_size"] == 128
    assert "packet_choice" not in fallback["selected"]["decisions"]
    run("verify", fallback["selected"]["module"])

    policy(0)
    before = set(root.rglob("Scene.rbxmx"))
    rejected = run("-", request=request, code=1)
    assert rejected["selected"] is None and not rejected["resource_passed"]
    assert rejected["candidates"]
    assert all(not c["decisions"].get("packet_refit") for c in rejected["candidates"])
    assert set(root.rglob("Scene.rbxmx")) == before


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for normal fit checks")
    with tempfile.TemporaryDirectory(dir=".") as scratch:
        check(Path(sys.argv[1]).resolve(), Path(scratch).resolve())
        packet_limits(Path(sys.argv[1]).resolve(), Path(scratch).resolve())
