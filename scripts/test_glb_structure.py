"""Generate a hinged double door and exercise an independent GLB decoder. No DCC required."""

from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
import tempfile

from test_kit import runner
from test_source import encode_glb, png, triangle
from test_worker import ask, mcp_server, text_worker


def chunks(data):
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", data)
    assert (magic, version, length, kind) == (b"glTF", 2, len(data), b"JSON")
    end = 20 + size
    doc = json.loads(data[20:end])
    length, kind = struct.unpack_from("<I4s", data, end)
    assert kind == b"BIN\0" and end + 8 + length == len(data)
    return doc, data[end + 8:]


def yaw(angle):
    return [0, math.sin(angle / 2), 0, math.cos(angle / 2)]


def doors():
    # The first draw references mesh 1. Its repeated, reflected copy has the
    # same name. A separate mesh is shared across moving and fixed parents.
    doc = dict(
        asset={"version": "2.0"}, scene=0,
        scenes=[dict(name="Workshop", nodes=[0])],
        nodes=[
            dict(name="Entry", translation=[3, 0, -2], rotation=yaw(.23),
                 scale=[1.1, 1, .9], children=[1, 2, 8]),
            dict(name="Left hinge", translation=[-1, 0, 0], rotation=yaw(-.15), children=[3]),
            dict(name="Right hinge", translation=[1, 0, 0], scale=[-1, 1, 1], children=[4]),
            dict(name="Leaf", mesh=1, children=[5, 6]),
            dict(name="Leaf", mesh=1, children=[7]),
            dict(name="Handle", mesh=0, translation=[.87, 1, .06], scale=[.08, .16, 1]),
            dict(name="Grip_Attachment", translation=[.89, 1.1, .13], rotation=yaw(.5)),
            dict(name="Handle", mesh=0, translation=[.87, 1, .06], scale=[.08, .16, 1]),
            dict(name="Lintel", mesh=0, matrix=[2, 0, 0, 0, 0, .1, 0, 0,
                                               0, 0, 1, 0, -1, 2.01, 0, 1]),
        ],
        bufferViews=[], accessors=[],
        materials=[dict(doubleSided=True, pbrMetallicRoughness=dict(baseColorFactor=color))
                   for color in ([.3, .1, .04, 1], [.6, .4, .2, 1])],
    )
    data = bytearray()

    def accessor(rows, fmt, **fields):
        data.extend(bytes(-len(data) % 4))
        start = len(data)
        for row in rows:
            data.extend(struct.pack("<" + fmt, *row))
        doc["accessors"].append(dict(bufferView=len(doc["bufferViews"]), count=len(rows), **fields))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=start, byteLength=len(data) - start))
        return len(doc["accessors"]) - 1

    def panel(n, height, z, material):
        points = [(x / n, y * height / n, z) for y in range(n + 1) for x in range(n + 1)]
        corners = []
        for y in range(n):
            for x in range(n):
                i = y * (n + 1) + x
                corners.extend((j,) for j in (i, i + 1, i + n + 2, i, i + n + 2, i + n + 1))
        pos = accessor(points, "3f", type="VEC3", componentType=5126, min=[0, 0, z], max=[1, height, z])
        normal = accessor([(0, 0, 1)] * len(points), "3f", type="VEC3", componentType=5126)
        indices = accessor(corners, "H", type="SCALAR", componentType=5123)
        return dict(attributes=dict(POSITION=pos, NORMAL=normal), indices=indices, material=material)

    doc["meshes"] = [
        dict(name="Brass", primitives=[panel(1, 1, 0, 1)]),
        dict(name="Door panel", primitives=[panel(12, 2, 0, 0), panel(1, .09, .01, 1)]),
    ]
    doc["buffers"] = [dict(byteLength=len(data))]
    return doc, data


def read(doc, data, index):
    a = doc["accessors"][index]
    view = doc["bufferViews"][a["bufferView"]]
    offset = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    formats = {(5123, "SCALAR"): "H", (5126, "VEC2"): "2f",
               (5126, "VEC3"): "3f", (5126, "VEC4"): "4f"}
    fmt = struct.Struct("<" + formats[a["componentType"], a["type"]])
    stride = view.get("byteStride", fmt.size)
    return [fmt.unpack_from(data, offset + stride * i) for i in range(a["count"])]


def local_faces(doc, data, prim):
    positions = read(doc, data, prim["attributes"]["POSITION"])
    corners = [positions[i] for i, in read(doc, data, prim["indices"])]
    # Cache optimization may reorder faces or rotate their corners. Keep winding and multiplicity.
    return Counter(min((a, b, c), (b, c, a), (c, a, b))
                   for a, b, c in zip(corners[::3], corners[1::3], corners[2::3], strict=True))


def decode(doc, data):
    def transform(node, point):
        if "matrix" in node:
            m = node["matrix"]
            return tuple(sum(m[i + j * 4] * v for j, v in enumerate((*point, 1))) for i in range(3))
        x, y, z = (p * s for p, s in zip(point, node.get("scale", [1] * 3)))
        a, b, c, d = node.get("rotation", [0, 0, 0, 1])
        assert a == c == 0  # Fixture rotations are about Y.
        u, v = 1 - 2 * b * b, 2 * b * d
        rotated = (u * x + v * z, y, -v * x + u * z)
        return tuple(p + t for p, t in zip(rotated, node.get("translation", [0] * 3)))

    origins, points = {}, {}

    def walk(index, parents):
        node = doc["nodes"][index]
        chain = [node, *parents]

        def world(p):
            for local in chain:
                p = transform(local, p)
            return p

        origins[index] = world((0, 0, 0))
        if "mesh" in node:
            points[index] = []
            for prim in doc["meshes"][node["mesh"]]["primitives"]:
                positions = read(doc, data, prim["attributes"]["POSITION"])
                normals = read(doc, data, prim["attributes"]["NORMAL"])
                assert all(n == (0, 0, 1) for n in normals)
                corners = [positions[i] for i, in read(doc, data, prim["indices"])]
                for a, b, c in zip(corners[::3], corners[1::3], corners[2::3]):
                    assert (b[0]-a[0])*(c[1]-a[1]) > (b[1]-a[1])*(c[0]-a[0])
                points[index].extend(map(world, corners))
        for child in node.get("children", []):
            walk(child, chain)

    for root in doc["scenes"][doc["scene"]]["nodes"]:
        walk(root, [])
    return origins, points


def close(a, b):
    assert math.dist(a, b) < 2e-5, (a, b)


def check_tangents(doc, data):
    attrs = doc["meshes"][0]["primitives"][0]["attributes"]
    positions = read(doc, data, attrs["POSITION"])
    uv = dict(zip(positions, read(doc, data, attrs["TEXCOORD_0"]), strict=True))
    tangents = read(doc, data, attrs["TANGENT"])
    # The fixture is a unit XY triangle with +Z normals. Invert its UV map
    # to get the directions of increasing U and decreasing V (green up).
    u, v = uv[0, 0, 0]
    ux, vx = uv[1, 0, 0]
    uy, vy = uv[0, 1, 0]
    det = (ux - u) * (vy - v) - (uy - u) * (vx - v)
    assert det != 0 and len(tangents) == 3

    def unit(x, y):
        length = math.hypot(x, y)
        return x / length, y / length

    for node in doc["nodes"]:
        sx = node.get("scale", [1, 1, 1])[0]
        tangent = unit(sx * (vy - v) / det, (v - vx) / det)
        green = unit(sx * (uy - u) / det, (u - ux) / det)
        for x, y, z, w in tangents:
            tx, ty = unit(sx * x, y)
            close((tx, ty, z), (*tangent, 0))
            # Reflection flips the handedness of the placed tangent frame.
            sign = w * math.copysign(1, sx)
            close((-ty * sign, tx * sign), green)


def check_compact_delivery(rpc, run, source):
    # A compact receipt is a folder operation. Never drop a structure request
    # to make a folder export succeed, even when it contains just one GLB.
    work = source.parent
    folder = work / "models"
    folder.mkdir()
    (folder / source.name).write_bytes(source.read_bytes())
    opts = dict(format="glb", target="roblox-mobile", compact_reply=True)
    flags = ("--target", "roblox-mobile", "--format", "glb", "--compact-reply")
    for path, error in ((folder.name, "single .glb"), (source.name, "compact_reply requires")):
        refused = run("optimize", path, *flags, "--preserve-structure", "--out", "blocked", code=2)
        assert error in refused["error"] and not (work / "blocked").exists()
        reply = rpc("tools/call", {"name": "brc_optimize", "arguments": dict(
            opts, input=path, preserve_structure=True, out="blocked")})
        assert reply["isError"] and reply["structuredContent"]["exit"] == 2
        assert error in reply["structuredContent"]["error"] and not (work / "blocked").exists()

    cli = run("optimize", folder.name, *flags, "--out", "compact")
    remote = rpc("tools/call", {"name": "brc_optimize", "arguments": dict(
        opts, input=folder.name, out="compact-mcp")})
    for short in (cli, remote["structuredContent"]["result"]):
        assert short["compact_reply"] and short["gate_passed"]
        row, = short["assets"]
        assert row["format"] == "glb" and row["file"].endswith(".glb")
        delivery = short["delivery"]
        full = json.loads((work / delivery["report"]).read_bytes())
        selected = full["assets"][0]["fit"]["selected"]
        assert "structure" not in selected and selected["actual"]["mesh_parts"] < 7
        assert (work / row["file"]).read_bytes() == (work / selected["glb"]).read_bytes()
        assert run("handoff", delivery["manifest"])["gate_passed"]


def check(exe, work):
    doc, raw = doors()
    source = work / "doors.glb"
    source.write_bytes(encode_glb(doc, raw))
    run = runner(exe, work)
    flags = ("--target", "roblox-mobile", "--format", "glb")
    opts = ("optimize", source.name, *flags, "--preserve-structure")
    plan = run(*opts, "--plan")
    assert plan["preserve_structure"] and not (work / "runs").exists()
    for fmt in ("module", "auto"):
        run("optimize", source.name, "--format", fmt, "--preserve-structure", code=2)
    (work / "saved.blend").touch()
    run("optimize", "saved.blend", *flags, "--preserve-structure", "--plan", code=2)
    refused = run("optimize", ".", *flags, "--preserve-structure", "--plan", code=2)
    assert "single .glb" in refused["error"]

    result = run(*opts, "--multi-angle", "--out", "delivery")
    selected = result["selected"]
    assert selected["visual_passed"] and selected["actual"]["mesh_parts"] == 7
    path = work / selected["glb"]
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    assert digest == selected["glb_sha256"]
    delivered, = (work / "delivery").glob("*.glb")
    assert delivered.read_bytes() == payload
    assert list(run("handoff", result["delivery"]["manifest"])["verdicts"].values()) == ["ok"]
    verified = run("verify", selected["glb"], "--sha256", digest)
    assert verified["gate_passed"] and verified["triangles"] == 586 and verified["mesh_parts"] == 7
    assert verified["structure"] == selected["structure"] == dict(
        nodes=9, meshes=2, mesh_instances=5, stored_primitives=3, stored_triangles=292)
    out, binary = chunks(payload)
    assert out["scenes"] == doc["scenes"]
    assert [m["name"] for m in out["meshes"]] == ["Brass", "Door panel"]
    for source_mesh, fitted_mesh in zip(doc["meshes"], out["meshes"], strict=True):
        for src, dst in zip(source_mesh["primitives"], fitted_mesh["primitives"], strict=True):
            assert local_faces(doc, raw, src) == local_faces(out, binary, dst)
    assert len(out["nodes"]) == len(doc["nodes"])
    for a, b in zip(out["nodes"], doc["nodes"]):
        assert a.keys() == b.keys()
        for key in a:
            if key in ("rotation", "matrix", "scale", "translation"):
                close(a[key], b[key])
            else:
                assert a[key] == b[key]
    origins, points = decode(out, binary)
    all_points = sum(points.values(), [])
    for key, op in (("min", min), ("max", max)):
        close(verified["bounds"][key], [op(v) for v in zip(*all_points)])

    for angle in (-.15, -1.3):
        for scene in (doc, out):
            scene["nodes"][1]["rotation"] = yaw(angle)
        expected, original = decode(doc, raw)
        moved, fitted = decode(out, binary)
        for i in expected:
            close(moved[i], expected[i])
        for i in original:
            # Cache optimization can reorder triangles.
            assert len(original[i]) == len(fitted[i])
            for a, b in zip(sorted(set(original[i])), sorted(set(fitted[i])), strict=True):
                close(a, b)
    for i in (0, 1, 2, 4, 7, 8):
        close(origins[i], moved[i])
    assert math.dist(origins[6], moved[6]) > .8 and math.dist(origins[5], moved[5]) > .8
    assert points[4] == fitted[4] and points[8] == fitted[8] and points[3] != fitted[3]
    reimport = run("optimize", selected["glb"], *flags, "--preserve-structure", "--fast")
    assert reimport["selected"]["structure"] == verified["structure"]

    fit = dict(input=source.name, format="glb", preserve_structure=True, budget_only=True,
               triangles=100, texture_bytes=524288, packet_bytes=1600000, parts=7)
    checked = dict(fit, budget_only=False, coverage_control=True, multi_angle=True)
    reduced = run("-", request={"fit": checked})["selected"]
    assert reduced["visual_passed"] and reduced["multi_angle"]["passed"]
    actual = reduced["actual"]
    assert 0 < actual["triangles"] <= 100 and actual["mesh_parts"] == 7
    assert run("verify", reduced["glb"])["triangles"] == actual["triangles"]
    small, data = chunks((work / reduced["glb"]).read_bytes())
    assert small["nodes"] == chunks(payload)[0]["nodes"]
    _, reduced_points = decode(small, data)
    assert len(reduced_points[3]) == len(reduced_points[4]) < len(points[3])
    small["nodes"][1]["rotation"] = yaw(-1.3)
    shifted, swung = decode(small, data)
    for i in moved:
        close(shifted[i], moved[i])
    assert reduced_points[3] != swung[3] and reduced_points[4] == swung[4]
    for key, limit, violation in (("parts", 6, "mesh_parts"), ("texture_bytes", 0, "texture_rgba_bytes"),
                                  ("packet_bytes", 1, "packet_bytes")):
        failed = run("-", request={"fit": dict(fit, **{key: limit})}, code=1)
        assert failed["selected"] is None and not failed["resource_passed"]
        assert all(violation in row["violations"] for row in failed["candidates"])

    # Even one face per placement cannot fit. Counting only the stored
    # primitive would incorrectly pass the minimum triangle budget.
    copies = deepcopy(doc)
    copies["meshes"] = copies["meshes"][:1]
    copies["nodes"] = [dict(mesh=0, translation=[2 * i, 0, 0]) for i in range(20)]
    copies["scenes"][0]["nodes"] = list(range(20))
    (work / "copies.glb").write_bytes(encode_glb(copies, raw))
    limits = dict(fit, input="copies.glb", triangles=16, parts=20)
    failed = run("-", request={"fit": limits}, code=1)
    assert failed["selected"] is None
    assert all("triangles" in row["violations"] and row["actual"]["mesh_parts"] == 20
               for row in failed["candidates"])
    assert all(not (work / row["evidence"] / "Scene.glb").exists() for row in failed["candidates"])

    with text_worker(exe, work) as worker:
        rows = ask(worker, [checked, dict(fit, preserve_structure=False), checked], 0)["fits"]
        a, flat, b = [row["result"]["selected"] for row in rows]
        assert a["glb_sha256"] == b["glb_sha256"] == reduced["glb_sha256"]
        assert flat["actual"]["mesh_parts"] < 7 and "structure" not in flat
    with mcp_server(exe, work) as rpc:
        check_compact_delivery(rpc, run, source)
        reply = rpc("tools/call", {"name": "brc_optimize", "arguments": dict(
            input=source.name, format="glb", preserve_structure=True, fast=True, target="roblox-mobile")})
        assert reply["structuredContent"]["result"]["selected"]["structure"] == verified["structure"]
        reply = rpc("tools/call", {"name": "brc_optimize", "arguments": dict(
            input=source.name, format="glb", preserve_structure=True, out="mcp-delivery")})
        delivered, = (work / "mcp-delivery").glob("*.glb")
        assert reply["structuredContent"]["result"]["selected"]["structure"] == verified["structure"]
        assert delivered.read_bytes() == payload

    # Reversing child order makes the mirrored copy the simplification source.
    mirrored = deepcopy(doc)
    mirrored["nodes"][0]["children"] = [2, 1, 8]
    (work / "mirror.glb").write_bytes(encode_glb(mirrored, raw))
    chosen = run("optimize", "mirror.glb", *flags, "--preserve-structure", "--fast")["selected"]
    mirror, packed = chunks((work / chosen["glb"]).read_bytes())
    assert mirror["nodes"][0]["children"] == [2, 1, 8]
    decode(mirror, packed)

    # Rebuild tangent frames in local space, including on an unindexed mesh
    # whose first placement mirrors X. Keep a second unnamed root.
    normal, pixels = chunks(triangle(png(128, 204, 230)))
    normal["materials"] = [dict(normalTexture={"index": 0})]
    normal["nodes"] = [dict(mesh=0, scale=[-2, 1, 1]), dict(mesh=0)]
    normal["scenes"][0]["nodes"] = [0, 1]
    (work / "normal.glb").write_bytes(encode_glb(normal, pixels))
    linked = run("optimize", "normal.glb", *flags, "--preserve-structure", "--fast")["selected"]
    mesh, packed = chunks((work / linked["glb"]).read_bytes())
    assert mesh["nodes"] == normal["nodes"] and len(mesh["meshes"]) == 1
    check_tangents(mesh, packed)
    assert run("verify", linked["glb"])["triangles"] == 2
    # Long material names could be amplified once per tinted primitive.
    normal["materials"][0]["name"] = "x" * 1025
    (work / "long.glb").write_bytes(encode_glb(normal, pixels))
    assert "1024" in run("optimize", "long.glb", *flags, "--preserve-structure", code=2)["error"]
    del normal["materials"][0]["name"]
    # Near-parallel world axes can reverse winding after inspection rotation.
    unstable = deepcopy(normal)
    c, s = .5425881743431091, .8399988412857056
    unstable["scenes"][0]["nodes"] = [0]
    unstable["nodes"] = [
        dict(children=[1], scale=[1, 1, 3e-8]),
        dict(mesh=0, matrix=[c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0, 0, 0, 1]),
    ]
    (work / "unstable.glb").write_bytes(encode_glb(unstable, pixels))
    refused = run("optimize", "unstable.glb", *flags, "--preserve-structure", "--fast", code=2)
    assert "transform" in refused["error"]
    normal["materials"][0]["alphaMode"] = "BLEND"
    normal["materials"][0]["pbrMetallicRoughness"] = dict(baseColorFactor=[1, 1, 1, .4])
    (work / "alpha.glb").write_bytes(encode_glb(normal, pixels))
    run("optimize", "alpha.glb", *flags, "--preserve-structure", code=2)

    # More than 256 primitive instances are refused before geometry expansion.
    many = deepcopy(out)
    many["nodes"].extend(dict(mesh=0) for _ in range(250))
    many["nodes"][0]["children"].extend(range(9, 259))
    (work / "many.glb").write_bytes(encode_glb(many, binary))
    run("verify", "many.glb", code=2)
    run("optimize", "many.glb", *flags, "--preserve-structure", code=2)

    tiny = deepcopy(doc)
    tiny["nodes"][5]["scale"] = [1e-7, 1e-7, 1]
    (work / "tiny.glb").write_bytes(encode_glb(tiny, raw))
    refused = run("optimize", "tiny.glb", *flags, "--preserve-structure", "--fast", code=2)
    assert "packet grid" in refused["error"]

    for edit in (
        lambda nodes: nodes[6].update(scale=[0, 1, 1]),
        lambda nodes: nodes[6].update(name="x" * 1025),
        lambda nodes: nodes[6].update(rotation=[0, 0, 0, 2]),
        lambda nodes: nodes[6].update(children=[0]),
        lambda nodes: nodes[4]["children"].append(6),
        lambda nodes: nodes.append(dict(name="Detached")),
        lambda nodes: nodes[8]["matrix"].__setitem__(1, .3),
    ):
        bad = deepcopy(out)
        edit(bad["nodes"])
        (work / "bad.glb").write_bytes(encode_glb(bad, binary))
        run("verify", "bad.glb", code=2)
        run("optimize", "bad.glb", *flags, "--preserve-structure", code=2)
    print("Door", hashlib.sha256(source.read_bytes()).hexdigest(), digest, selected["actual"], actual)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for structure checks")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as scratch:
        check(Path(sys.argv[1]).resolve(), Path(scratch))
