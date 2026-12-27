"""Exercise static scene packing without Blender, Studio, downloads or Pillow."""

import base64
import hashlib
import json
import math
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from test_source import encode_glb, png, rgb_png, triangle
from test_worker import ask, mcp_server, text_worker

ROOT = Path(__file__).resolve().parents[1]


def grid(n, *, thin_corner=False):
    """Planar indexed mesh with enough internal edges for an alternate LOD."""
    xyz = [(x / n, y / n, 0.0) for y in range(n + 1) for x in range(n + 1)]
    if thin_corner:
        # Only the first face uses vertex 0. Its height rounds to zero on the wire.
        xyz[n + 1] = (0.0, 0.000001, 0.0)
    indices = []
    for y in range(n):
        for x in range(n):
            i = y * (n + 1) + x
            indices.extend((i, i + 1, i + n + 1, i + n + 1, i + 1, i + n + 2))
    positions = b"".join(struct.pack("<3f", *pt) for pt in xyz)
    normals = struct.pack("<3f", 0, 0, 1) * len(xyz)
    faces = struct.pack(f"<{len(indices)}H", *indices)
    binary = positions + normals + faces
    info = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}, "indices": 2}]}
        ],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteLength": len(positions)},
            {"buffer": 0, "byteOffset": len(positions), "byteLength": len(normals)},
            {
                "buffer": 0,
                "byteOffset": len(positions) + len(normals),
                "byteLength": len(faces),
            },
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(xyz),
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [1, 1, 0],
            },
            {"bufferView": 1, "componentType": 5126, "count": len(xyz), "type": "VEC3"},
            {
                "bufferView": 2,
                "componentType": 5123,
                "count": len(indices),
                "type": "SCALAR",
            },
        ],
    }
    return encode_glb(info, binary)


def gradient():
    rows = (bytes([100 + 25 * y, 125, 225 - 50 * y]) * 4 for y in range(4))
    return rgb_png(4, 4, rows)


def payload(module):
    item = ET.fromstring(module.read_bytes()).find("Item/Item")
    data = "".join(
        chunk.findtext("Properties/string[@name='Value']")
        for chunk in [item, *item.findall("Item")]
    ).encode()
    assert (
        item.findtext("Properties/string[@name='Name']")
        == "model/1-" + hashlib.sha256(data).hexdigest()
    )
    return json.loads(data), len(data)


def check_worker(root, w):
    for directory, color in [("A", (215, 65, 90)), ("B", (40, 192, 50))]:
        folder = root / directory
        folder.mkdir()
        (folder / "tile.glb").write_bytes(triangle())
        (folder / "foo.png").write_bytes(png(*color))
    first = {"input": "A/tile.glb"}
    second = {"input": "B/tile.glb"}
    req = {
        "op": "pack",
        "assets": [dict(first, placements=[[0, 0, 0], [4, 0, 0, 90]]), second, first],
        "triangles": 100,
        "texture_bytes": 1000,
        "packet_bytes": 100000,
        "parts": 10,
        "collision_boxes": True,
        "lod_distance": 20,
    }
    invalid = [
        {"assets": []},
        {"assets": [[]]},
        {"assets": [first] * 65},
        {"assets": [first, {"input": "missing.glb"}]},
        {"triangles": -1},
        {"texture_bytes": None},
        {"packet_bytes": []},
        {"parts": 1.5},
        {"name": "../invalid"},
        {"name": None},
        {"budget_only": None},
        {"lod_distance": 0},
        {"lod_distance": None},
        {"no_such_key": True},
    ]
    invalid.extend(
        {"assets": [dict(first, **kwargs)]}
        for kwargs in (
            {"bad": 1},
            {"placements": []},
            {"placements": [[0, 0]]},
            {"placements": [[0, 0, 0, 0, 0]]},
            {"placements": [[0, 0, 2e6]]},
            {"placements": [[0, 0, 0]] * 1025},
            {"weight": 0},
            {"weight": 101},
        )
    )
    for options in invalid:
        ask(w, dict(req, **options), 2)
    planned = ask(w, dict(req, plan=True))
    assert planned["resource_passed"] is None and planned["gate_passed"] is None
    assert planned["placements"] == 4 and planned["distinct_inputs"] == 2
    assert sum(len(group["placements"]) for group in planned["plan"]["groups"]) == 4
    # Reuse only exact spellings. Every occurrence still contributes and validates.
    alias = {"input": "A/./tile.glb"}
    repeated = dict(req, plan=True, assets=[first, alias, dict(first, weight=7)])
    plan = ask(w, repeated)["plan"]
    assert [g["asset"] for g in plan["groups"]] == [1, 2, 1]
    assert plan["assets"][0]["copies"] == 2 and plan["assets"][0]["weight"] == 7
    for bad, error in [
        ({"weight": 0}, "assets[2].weight"),
        ({"placements": [[0, 0, 2e6]]}, "assets[2] expects finite"),
    ]:
        invalid_group = dict(req, plan=True, assets=[first, second, dict(first, **bad)])
        ask(w, invalid_group, 2, error=error)
    tile = root / first["input"]
    tile.unlink()
    ask(w, repeated, 2, error="assets[0].input")
    tile.write_bytes(triangle())
    assert ask(w, repeated)["plan"] == plan
    blocked = ask(w, dict(req, parts=3, collision_boxes=True, plan=True))
    assert blocked["part_blocker"]["minimum_excess"] == 1
    assert not (root / "runs").exists()
    result = ask(w, dict(req, name="station"))
    assert result["gate_passed"] and result["resource_passed"]
    assert sum(1 for _ in (root / "runs").glob("*/Scene.rbxmx")) == 1
    selected = result["selected"]
    module = root / selected["module"]
    packet, n = payload(module)
    assert packet["kind"] == "pack" and packet["version"] == 1
    assert [g["asset"] for g in packet["groups"]] == [1, 2, 1]
    assert packet["groups"][0]["placements"][1] == [4, 0, 0, 90]
    mesh, = packet["meshes"]
    xyz = list(struct.iter_unpack("<3h6x", base64.b64decode(mesh["pose"], validate=True)))
    assert len(xyz) == 3 and sorted(mesh["indices"]) == [0, 1, 2]
    axes = list(zip(*xyz))
    bounds = [[extreme(axis) / 16383 for axis in axes] for extreme in (min, max)]
    for a, color in zip(packet["assets"], [(215, 65, 90), (40, 192, 50)], strict=True):
        assert a["parts"][0]["mesh"] == 1
        data = packet["maps"][a["maps"]["ColorMap"] - 1]
        assert base64.b64decode(data["rgba"])[:3] == bytes(color)
        for actual, expected in zip(a["bounds"], bounds, strict=True):
            for value, target in zip(actual, expected, strict=True):
                assert math.isclose(value, target, abs_tol=1e-6), (actual, expected)
    cost = selected["actual"]
    assert result["remaining"]["parts"] == result["limits"]["parts"] - cost["parts"]
    assert cost == {
        "triangles": 4,
        "parts": 8,
        "texture_bytes": sum(row["size"] ** 2 * 4 for row in packet["maps"]),
        "packet_bytes": n,
    }
    stats = selected["statistics"]
    assert stats["mesh_parts_by_lod"] == [4, 4] and stats["collision_boxes"] == 4
    assert stats["texture_rgba_bytes"] < stats["unshared_texture_rgba_bytes"]
    assert stats["unshared_texture_rgba_bytes"] == 64
    check = ask(w, {"op": "verify", "input": selected["module"]})
    assert all(check[key] == value for key, value in stats.items())
    # Corrupt an index and regenerate the XML digest. Structural verification
    # must catch the bad reference even though SHA-256 now agrees.
    corrupt = module.read_bytes().replace(b'"mesh":1', b'"mesh":9', 1)
    original = selected["studio_key"].split("-")[-1].encode()
    body = corrupt.split(b'<string name="Value"><![CDATA[')[1].split(b"]]>")[0]
    (root / "broken.rbxmx").write_bytes(
        corrupt.replace(original, hashlib.sha256(body).hexdigest().encode())
    )
    ask(w, {"op": "verify", "input": "broken.rbxmx"}, 2, error="invalid mesh reference")
    ask(w, dict(req, name="station"), 2)
    exact = ask(w, dict(req, **cost, brief=True, name="exact"))
    assert exact["selected"] == dict(selected, module=exact["selected"]["module"])
    assert "selected" not in exact["assets"][0]
    assert (root / exact["selected"]["module"]).read_bytes() == module.read_bytes()
    for key in cost:
        rejected = ask(w, dict(req, **{key: cost[key] - 1}, name=f"miss-{key}"), 1)
        assert not rejected["resource_passed"] and rejected["selected"] is None
        assert rejected["attempts"][0]["violations"] == [key]
        assert not (root / rejected["evidence"] / "Scene.rbxmx").exists()
    unscored = ask(w, dict(req, budget_only=True))
    assert unscored["gate_passed"] is None and unscored["resource_passed"]
    # Replacing an external texture invalidates the previous request's maps.
    (root / "B/foo.png").write_bytes((root / "A/foo.png").read_bytes())
    changed = ask(w, req)["selected"]
    assert changed["actual"]["texture_bytes"] == cost["texture_bytes"] - 4
    assert changed["studio_key"] != selected["studio_key"]
    (root / "gradient.glb").write_bytes(triangle(gradient()))
    small = ask(
        w,
        dict(
            req,
            assets=[{"input": "gradient.glb"}],
            texture_bytes=70000,
            packet_bytes=500000,
            budget_only=True,
        ),
    )
    assert (
        len(small["attempts"]) == 2
        and small["selected"]["actual"]["texture_bytes"] <= 70000
    )
    assert small["assets"][0]["selected"]["atlas_size"] == 128
    flat = grid(20)
    (root / "flat.glb").write_bytes(flat)
    (root / "flat2.glb").write_bytes(flat)
    planes = ask(
        w,
        dict(
            req,
            assets=[{"input": "flat.glb"}, {"input": "flat2.glb", "weight": 3}],
            triangles=400,
            packet_bytes=1000000,
        ),
    )
    assert [a["limits"]["triangles"] for a in planes["assets"]] == [100, 300]
    s = planes["selected"]["statistics"]
    assert 0 < s["triangles"][1] < s["triangles"][0] <= 400
    assert s["mesh_templates"] > s["unique_meshes"]
    ask(w, {"op": "verify", "input": planes["selected"]["module"]})
    (root / "thin.glb").write_bytes(grid(1, thin_corner=True))
    thin = ask(w, dict(req, assets=[{"input": "thin.glb", "placements": [[0, 0, 0, 0]]}]))
    module = thin["selected"]["module"]
    packed, _ = payload(root / module)
    mesh, = packed["meshes"]
    assert len(mesh["uv"]) == 3 and sorted(mesh["indices"]) == [0, 1, 2]
    ask(w, {"op": "verify", "input": module})
    return req


def check_mcp(exe, root, spec, expected):
    with mcp_server(exe, root) as rpc:
        def call(**kw):
            return rpc(
                "tools/call", {"name": "brc_pack", "arguments": dict(spec, **kw)}
            )["structuredContent"]

        def compare(**args):
            return rpc("tools/call", {"name": "brc_pack_diff", "arguments": args})["structuredContent"]

        initial = set((root / "runs").iterdir())
        weighted = json.loads(json.dumps(spec))
        weighted["assets"][2]["weight"] = 100
        (root / "weighted.json").write_text(json.dumps(weighted))
        expected_diff = {
            "placements": [],
            "weights": [{"input": "A/tile.glb", "before": 1, "after": 100}],
        }
        assert compare(input="weighted.json", against="spec.json")["result"]["diff"] == expected_diff
        weighted["assets"][0]["weight"] = 50
        (root / "same.json").write_text(json.dumps(weighted))
        assert compare(input="same.json", against="weighted.json")["result"]["diff"] == {"placements": []}
        compared = compare(input="next.json", against="spec.json")
        assert compared["result"]["diff"]["placements"][0]["after"]["pose"] == [4, 0, 0, 45]
        assert compared["result"]["name"] == "revised"
        assert compared["result"]["limits"]["parts"] == 3
        assert compared["result"]["diff"]["name"] == {"before": None, "after": "revised"}
        removed = compare(input="spec.json", against="next.json")
        assert removed["result"]["diff"]["name"] == {"before": "revised", "after": None}
        assert "name" not in compare(input="next.json", against="next.json")["result"]["diff"]
        renamed = dict(spec, name="renamed", parts=3)
        renamed["assets"] = json.loads((root / "next.json").read_text())["assets"]
        (root / "rename.json").write_text(json.dumps(renamed))
        assert compare(input="rename.json", against="next.json")["result"]["diff"] == {
            "placements": [], "name": {"before": "revised", "after": "renamed"}
        }
        assert compared["result"]["part_blocker"]["minimum_excess"] == 1
        assert compare(input="../next.json", against="spec.json")["exit"] == 2
        assert compare(input="next.json", against="spec.json", plan=False)["exit"] == 2
        invalid = dict(spec, assets=[{"input": str(root / "A/tile.glb")}])
        (root / "outside.json").write_text(json.dumps(invalid))
        assert compare(input="next.json", against="outside.json")["exit"] == 2
        # A previous successful diff must not bypass the next MCP root check.
        tile = root / "A/tile.glb"
        tile.unlink()
        tile.mkdir()
        failed = compare(input="next.json", against="spec.json")
        assert failed["exit"] == 2 and "expected regular input file" in failed["error"]
        tile.rmdir()
        tile.write_bytes(triangle())
        assert compare(input="next.json", against="spec.json") == compared
        assert set((root / "runs").iterdir()) == initial
        schema = next(
            t for t in rpc("tools/list")["tools"] if t["name"] == "brc_pack"
        )["inputSchema"]
        assert schema["properties"]["assets"]["maxItems"] == 64
        absolute = call(assets=[{"input": str(root / "A/tile.glb")}], plan=True)
        assert absolute["exit"] == 2
        traversal = call(assets=[{"input": "A/../A/tile.glb"}], plan=True)
        assert traversal["exit"] == 2 and "parent traversal" in traversal["error"]
        planned = call(plan=True, name="mcp")
        assert planned["result"]["decision"]["status"] == "planned"
        assert planned["result"]["placements"] == 4
        assert not (root / "runs" / "mcp").exists()
        rejected = call(parts=7, name="mcp-miss")
        assert rejected["exit"] == 1 and rejected["result"]["selected"] is None
        assert rejected["result"]["decision"]["blockers"] == ["resources"]
        emitted = call(name="mcp")
        assert emitted["result"]["decision"]["status"] == "passed"
        assert (
            emitted["exit"] == 0
            and emitted["result"]["selected"]["studio_key"] == expected
        )


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions for scene pack tests")
    exe = Path(sys.argv[1]).resolve()
    scratch = ROOT / ".local" / "pack28"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        root = Path(tmp)
        with text_worker(exe, cwd=root) as w:
            req = check_worker(root, w)
        req.pop("op")
        (root / "spec.json").write_text(json.dumps(req), encoding="utf-8")
        cli = subprocess.run(
            [exe, "pack", "spec.json", "--json"],
            cwd=root,
            capture_output=True,
            check=True,
        )
        selected = json.loads(cli.stdout)["result"]["selected"]
        assert selected["actual"]["parts"] == 8
        command = [exe, "preview", selected["module"], "--json"]
        assert subprocess.run(command + ["--freeze-static"], cwd=root, capture_output=True).returncode == 2
        place = json.loads(subprocess.check_output(command, cwd=root))["result"]
        assert place["kind"] == "pack" and (root / place["output"]).is_file()
        changed = json.loads(json.dumps(req))
        changed["assets"][0]["placements"][1][3] = 45
        changed["assets"][2]["weight"] = 100
        changed["parts"] = 3
        changed["name"] = "revised"
        (root / "next.json").write_text(json.dumps(changed), encoding="utf-8")
        preview = subprocess.check_output(
            [exe, "pack", "next.json", "--plan", "--against", "spec.json", "--json"], cwd=root
        )
        diff = json.loads(preview)["result"]["plan"]["diff"]
        assert diff["name"] == {"before": None, "after": "revised"}
        assert diff["limits"]["after"]["parts"] == 3
        assert diff["weights"] == [{"input": "A/tile.glb", "before": 1, "after": 100}]
        change, = diff["placements"]
        assert (change["group"], change["instance"]) == (1, 2)
        assert change["before"]["pose"] == [4, 0, 0, 90]
        assert change["after"]["pose"] == [4, 0, 0, 45]
        built = subprocess.run(
            [exe, "pack", "next.json", "--against", "spec.json", "--json"], cwd=root, capture_output=True
        )
        result = json.loads(built.stdout)["result"]
        assert built.returncode == 1 and result["selected"] is None and result["diff"] == diff
        check_mcp(exe, root, req, selected["studio_key"])
    print(
        "Scene pack planning, weighted fit, sharing, LODs, bounds, rejection and recovery passed"
    )


if __name__ == "__main__":
    main()
