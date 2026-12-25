"""Offline agent workflow regression. Uses an original two-face mesh and no packages."""

import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path


def png(color):
    def chunk(name, body):
        return (
            struct.pack(">I", len(body))
            + name
            + body
            + struct.pack(">I", zlib.crc32(name + body))
        )

    header = struct.pack(">2I5B", 256, 256, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress((b"\0" + color * (768 // len(color))) * 256))
        + chunk(b"IEND", b"")
    )


def source(
    normals=None,
    seam=False,
    external=None,
    dead=False,
    bad=False,
    singular=False,
    tangent=False,
):
    """Two coplanar faces share one duplicated corner and one index, plus a loose vertex."""
    xyz = [
        (0.0, 0.0, 0.0),
        (1.0, 0.0, 0.0),
        (1.0, 1.0, 0.0),
        (0.0, 1.0, 0.0),
        (0.0, 0.0, 0.0),
        (3.0, 3.0, 1.0),
    ]
    uv = [(x, y) for x, y, z in xyz]
    if seam:
        uv[4] = (1.0, 1.0)
    idx = [0, 0, 0] if dead else [0, 1, 2, 4, 2, 3, 1, 1, 2]
    if bad:
        idx[0] = 45
    data = bytearray()
    views = []
    attrs = []

    def stream(spec, rows, kind, component):
        offset = len(data)
        for row in rows:
            data.extend(struct.pack("<" + spec, *row))
        attrs.append(
            {
                "bufferView": len(views),
                "componentType": component,
                "type": kind,
                "count": len(rows),
            }
        )
        views.append(
            {"buffer": 0, "byteLength": len(data) - offset, "byteOffset": offset}
        )
        return len(views) - 1

    attributes = {"POSITION": stream("3f", xyz, "VEC3", 5126)}
    attrs[0].update(min=[0, 0, 0], max=[3, 3, 1])
    attributes["TEXCOORD_0"] = stream("2f", uv, "VEC2", 5126)
    if normals is not None:
        attributes["NORMAL"] = stream("3f", [normals] * len(xyz), "VEC3", 5126)
    if tangent:
        tangents = [(1.0, 0.0, 0.0, 1.0)] * len(xyz)
        tangents[4] = (1.0, 0.0, 0.0, -1.0)
        attributes["TANGENT"] = stream("4f", tangents, "VEC4", 5126)
    primitive = {
        "attributes": attributes,
        "indices": stream("I", [(i,) for i in idx], "SCALAR", 5125),
    }
    scene = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [{"mesh": 0}, {"mesh": 0, "translation": [1, 0, 0]}],
        "meshes": [{"primitives": [primitive]}],
        "accessors": attrs,
        "buffers": [{"byteLength": len(data)}],
        "bufferViews": views,
    }
    if singular:
        scene["nodes"][0]["scale"] = [0.0, 1.0, 1.0]
    if external:
        scene.update(
            images=[{"uri": external}],
            textures=[{"source": 0}],
            materials=[{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        )
        primitive["material"] = 0
    header = json.dumps(scene).encode()
    header += b" " * (-len(header) % 4)
    return (
        struct.pack(
            "<4sIII4s", b"glTF", 2, 28 + len(header) + len(data), len(header), b"JSON"
        )
        + header
        + struct.pack("<I4s", len(data), b"BIN\0")
        + data
    )


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def assert_repaired(path, vertices, tangent=False):
    raw = path.read_bytes()
    size = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20 : 20 + size])
    binary = raw[28 + size :]
    assert len(binary) == doc["buffers"][0]["byteLength"]

    def attr(i, spec):
        a = doc["accessors"][i]
        view = doc["bufferViews"][a["bufferView"]]
        start = view["byteOffset"]
        rows = list(
            struct.iter_unpack(spec, binary[start : start + view["byteLength"]])
        )
        assert len(rows) == a["count"]
        return rows

    p = doc["meshes"][0]["primitives"][0]
    assert attr(p["attributes"]["NORMAL"], "<3f") == [(0.0, 0.0, 1.0)] * vertices
    assert len(attr(p["attributes"]["POSITION"], "<3f")) == vertices
    assert len(attr(p["attributes"]["TEXCOORD_0"], "<2f")) == vertices
    if tangent:
        assert [x[-1] for x in attr(p["attributes"]["TANGENT"], "<4f")] == [
            1,
            1,
            1,
            -1,
            1,
        ]
    assert [i for (i,) in attr(p["indices"], "<I")] == [
        0,
        1,
        2,
        0 if vertices == 4 else 3,
        2,
        vertices - 1,
    ]


def exercise(exe, root):
    def cli(*args, code=0):
        result = subprocess.run(
            [exe, *args, "--json"],
            cwd=root,
            capture_output=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == code, result
        reply = json.loads(result.stdout)
        assert reply["exit"] == code, reply
        return reply.get("result")

    (root / "white.png").write_bytes(png(b"\xff" * 3))
    (root / "black.png").write_bytes(png(b"\0" * 3))
    (root / "input.glb").write_bytes(source(external="white.png"))
    before = sha(root / "input.glb")
    assert cli("doctor")["native_glb"]
    inspected = cli("inspect", "input.glb")
    assert inspected["triangles"] == 6 and inspected["stored_triangles"] == 3
    assert inspected["textures"]["rgba_bytes"] == 256**2 * 4
    assert {i["code"] for i in inspected["issues"]} == {
        "missing_normals",
        "unreferenced_vertices",
        "zero_area_triangles",
    }
    assert inspected["repairable"] and inspected["source_sha256"] == before
    repaired = cli("repair", "input.glb", "--output", "clean.glb")
    assert repaired["after"]["triangles"] == 4 and not repaired["after"]["issues"]
    assert_repaired(root / "clean.glb", 4)
    cli("repair", "input.glb", "--output", "input.glb", code=2)
    cli("repair", "input.glb", "--output", "clean.glb", code=2)
    assert sha(root / "input.glb") == before
    assert sha(root / "clean.glb") == repaired["after"]["source_sha256"]
    assert cli("compare", "white.png", "white.png")["metrics"]["iou"] == 1
    assert not cli("compare", "white.png", "black.png", code=1)["gate_passed"]
    cli("compare", "black.png", "white.png", code=2)
    assert not (root / "runs").exists()
    with subprocess.Popen(
        [exe, "--worker"],
        cwd=root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as worker:

        def ask(code=0, **data):
            print(json.dumps(data), file=worker.stdin, flush=True)
            row = json.loads(worker.stdout.readline())
            assert row["exit"] == code, row
            return row.get("result")

        assert ask(op="inspect", input="input.glb") == inspected
        for opts, count in [
            ({"seam": True}, 5),
            ({"normals": (0, 0, 0)}, 4),
            ({"normals": (0, 0, 1)}, 4),
            ({"normals": (0, 0, 1), "tangent": True}, 5),
        ]:
            (root / "source.glb").write_bytes(source(**opts))
            ask(op="repair", input="source.glb", output="good.glb")
            assert_repaired(root / "good.glb", count, opts.get("tangent", False))
            (root / "good.glb").unlink()
        for raw in [
            source(bad=True),
            source(dead=True),
            source(tangent=True),
            source(external="../white.png"),
            source()[:-1],
            source() + b"suffix",
            b"",
        ]:
            (root / "source.glb").write_bytes(raw)
            ask(2, op="repair", input="source.glb", output="bad.glb")
            assert not (root / "bad.glb").exists()
        ask(2, op="doctor", input="input.glb")
        ask(2, op="repair", input="input.glb", output="no.glb", extra=True)
        assert not (root / "no.glb").exists()
        (root / "missing.glb").write_bytes(
            source(external="missing.png", singular=True)
        )
        issues = ask(op="inspect", input="missing.glb")["issues"]
        assert {"singular_transform", "missing_image"} <= {x["code"] for x in issues}
        job = {
            "name": "control",
            "input": "clean.glb",
            "direct_glb": True,
            "lods": 5,
            "atlas_size": 64,
        }
        full = ask(**job)
        path = root / full["game_module"]
        actual = ask(op="verify", input=full["game_module"], sha256=sha(path))
        assert actual["packet_sha256"] == full["studio_key"].split("-")[-1]
        assert actual["packet_bytes"] == full["packet_bytes"]
        assert actual["texture_rgba_bytes"] == full["texture_rgba_bytes"]
        assert actual["triangles"] == full["triangles"]
        assert cli("verify", path) == dict(actual, expected_sha256=None)
        assert not ask(1, op="verify", input=full["game_module"], sha256="0" * 64)[
            "gate_passed"
        ]
        for invalid in [None, "", "z" * 64]:
            ask(2, op="verify", input=full["game_module"], sha256=invalid)
        for old, new in [
            (b"runtimeOnly=true", b"runtimeOnly=false"),
            (b'"version":1', b'"version":2'),
            (b"</roblox>", b"</roblox>!"),
            (b"model/1-", b"model/1-0"),
        ]:
            raw = path.read_bytes()
            assert old in raw
            (root / "broken.rbxmx").write_bytes(raw.replace(old, new, 1))
            ask(2, op="verify", input="broken.rbxmx")
        # A nonuniform map must cross the 180k XML property boundary.
        (root / "gradient.png").write_bytes(png(bytes(range(256))))
        (root / "large.glb").write_bytes(source((0, 0, 1), external="gradient.png"))
        large = ask(**dict(job, name="large", input="large.glb", atlas_size=256))
        module = large["game_module"]
        large_check = ask(op="verify", input=module)
        assert large_check["packet_bytes"] == large["packet_bytes"] > 180_000
        packet_digest = sha(root / large["evidence"] / "model/1.json")
        assert large_check["packet_sha256"] == packet_digest
        wrong_pin = ask(1, op="verify", input=module, sha256=packet_digest)
        assert wrong_pin == dict(
            large_check, expected_sha256=packet_digest, gate_passed=False
        )
        raw = (root / module).read_bytes()
        chunk = b'<string name="Name">1</string>'
        assert chunk in raw
        (root / "wrong-part.rbxmx").write_bytes(
            raw.replace(chunk, chunk.replace(b"1", b"2"), 1)
        )
        ask(2, op="verify", input="wrong-part.rbxmx")
        fit = ask(
            1,
            fit={
                "input": "clean.glb",
                "triangles": 64,
                "texture_bytes": 0,
                "packet_bytes": 1,
            },
        )
        (root / "miss.json").write_text(json.dumps({"result": fit, "exit": 1}))
        assert "texture_rgba_bytes" in {
            x["code"] for x in ask(op="explain", input="miss.json")["actions"]
        }
        for budget_only in (True, False):
            passing = ask(
                brief=True,
                fit={
                    "input": "clean.glb",
                    "triangles": 64,
                    "texture_bytes": 1310720,
                    "packet_bytes": 2000000,
                    "budget_only": budget_only,
                },
            )
            selected = passing["selected"]
            assert selected["module"]
            (root / "pass.json").write_text(json.dumps(passing))
            explained = ask(op="explain", input="pass.json")
            assert explained["reported_gate"] is (None if budget_only else True)
            assert explained["actions"][0]["code"] == (
                "unscored" if budget_only else "verified_fit"
            )
            assert ask(op="verify", input=selected["module"])["packet_valid"]
        diagnostic = {
            "fit": True,
            "gate_passed": False,
            "candidates": [
                {
                    "visual_passed": False,
                    "metrics": {"iou": 0.8, "color": 0.01},
                    "coverage": {"iou": mask},
                }
                for mask in (0.7, 0.98)
            ],
        }
        (root / "coverage.json").write_text(json.dumps(diagnostic))
        notes = ask(op="explain", input="coverage.json")
        assert notes["visual_misses"] == 2
        assert {a["code"]: a["count"] for a in notes["actions"]} == {
            "iou": 2,
            "coverage_loss": 1,
            "lit_mask_difference": 1,
        }
        assert (
            cli("explain", "runs/control/manifest.json")["actions"][0]["code"]
            == "unscored"
        )
        assert ask(op="doctor")["blender_executed"] is False
        worker.stdin.close()
    assert worker.returncode == 0
    with subprocess.Popen(
        [exe, "mcp", "--root", root],
        cwd=root.parent,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as server:

        def rpc(method, params=None, notify=False):
            req = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            if not notify:
                req["id"] = 7
            print(json.dumps(req), file=server.stdin, flush=True)
            if not notify:
                return json.loads(server.stdout.readline())["result"]

        rpc("initialize", {"protocolVersion": "2025-11-25"})
        rpc("notifications/initialized", notify=True)
        tools = {t["name"]: t for t in rpc("tools/list")["tools"]}
        for name in ("doctor", "inspect", "compare", "explain", "repair", "verify"):
            assert f"brc_{name}" in tools

        def call(name, **args):
            return rpc("tools/call", {"name": "brc_" + name, "arguments": args})[
                "structuredContent"
            ]

        assert call("inspect", input="input.glb")["result"] == inspected
        assert (
            call("repair", input="input.glb", output="mcp.glb")["result"]["after"]
            == repaired["after"]
        )
        assert call("repair", input="input.glb", output="../escape.glb")["exit"] == 2
        assert call("inspect", input=str(root / "input.glb"))["exit"] == 2
        assert call("verify", input=full["game_module"])["result"]["packet_valid"]
        assert call("compare", input="white.png", other="black.png")["exit"] == 1
        assert call("explain", input="miss.json")["exit"] == 0
        server.stdin.close()
    assert server.returncode == 0


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for automation checks")
    work = Path(".local/agent28")
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as directory:
        exercise(Path(sys.argv[1]).resolve(), Path(directory).resolve())
    print("Agent automation checks passed")
