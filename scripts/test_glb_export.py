"""Exercise automatic and explicit static output through the CLI, JSON worker and MCP."""

import base64
import hashlib
import io
import json
import math
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image
from test_kit import fixture, runner
from test_pack import payload
from test_source import encode_glb, rgb_png, triangle
from test_worker import ask, check_reply, mcp_server, text_worker


def chunks(data):
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", data)
    assert (magic, version, length, kind) == (b"glTF", 2, len(data), b"JSON")
    end = 20 + size
    doc = json.loads(data[20:end])
    length, kind = struct.unpack_from("<I4s", data, end)
    assert kind == b"BIN\0" and size % 4 == length % 4 == 0
    assert end + 8 + length == len(data) and doc["asset"]["version"] == "2.0"
    (buffer,) = doc["buffers"]
    used = buffer["byteLength"]
    assert "uri" not in buffer and 0 <= length - used <= 3
    assert not any(data[end + 8 + used :])
    return doc, data[end + 8 : end + 8 + used]


def unit(*v):
    length = math.hypot(*v)
    return tuple(x / length for x in v)


def textured(*, emissive=False):
    # Distinct rows, channels and texture factors expose flips and channel swaps.
    pixels = rgb_png(
        2,
        2,
        [
            bytes([95, 74, 250, 160, 95, 205]),
            bytes([125, 180, 193, 148, 166, 236]),
        ],
    )
    doc, raw = chunks(triangle(pixels))
    data = bytearray(raw)
    doc["nodes"][0].update(scale=[-2, 3, 4], rotation=unit(0, 0, 1, 1), translation=[3, -5, 7])
    # Raise C out of the XY plane and give each corner a different smooth normal.
    struct.pack_into("<f", data, 32, 1)
    doc["accessors"][0]["max"][2] = 1
    struct.pack_into("<9f", data, 36, *unit(0, -1, 1), *unit(1, -1, 1), *unit(-1, -1, 1))
    mat = doc["materials"][0]
    mat["pbrMetallicRoughness"].update(
        metallicRoughnessTexture={"index": 0}, metallicFactor=0.6, roughnessFactor=0.8
    )
    mat["normalTexture"] = {"index": 0}
    if emissive:
        mat["emissiveFactor"] = [0.2, 0.3, 0.4]
    return encode_glb(doc, data)


def check_glb(data, packet):
    doc, binary = chunks(data)

    def view(index):
        desc = doc["bufferViews"][index]
        start = desc.get("byteOffset", 0)
        end = start + desc["byteLength"]
        assert desc["buffer"] == 0 and 0 <= start < end <= len(binary)
        return binary[start:end]

    def read(index, shape):
        desc = doc["accessors"][index]
        assert desc["type"] == shape and not desc.get("normalized")
        component = desc["componentType"]
        if shape == "SCALAR":
            fmt = {5121: "B", 5123: "H", 5125: "I"}[component]
        else:
            assert component == 5126
            fmt = {"VEC2": "2f", "VEC3": "3f"}[shape]
        item = struct.Struct("<" + fmt)
        buf = view(desc["bufferView"])
        layout = doc["bufferViews"][desc["bufferView"]]
        stride = layout.get("byteStride", item.size)
        offset = desc.get("byteOffset", 0)
        assert desc["count"] == 3 and stride >= item.size and offset >= 0
        assert (layout.get("byteOffset", 0) + offset) % struct.calcsize("<" + fmt[-1]) == 0
        return [item.unpack_from(buf, offset + i * stride) for i in range(3)]

    (root,) = doc["scenes"][doc.get("scene", 0)]["nodes"]
    node = doc["nodes"][root]
    assert not {"matrix", "scale", "rotation", "translation"} & node.keys()
    (prim,) = doc["meshes"][node["mesh"]]["primitives"]
    assert prim.get("mode", 4) == 4
    attrs = prim["attributes"]
    positions = read(attrs["POSITION"], "VEC3")
    bounds = doc["accessors"][attrs["POSITION"]]
    for key, op in (("min", min), ("max", max)):
        assert math.dist(bounds[key], [op(axis) for axis in zip(*positions)]) < 0.00001
    normals = read(attrs["NORMAL"], "VEC3")
    uvs = read(attrs["TEXCOORD_0"], "VEC2")
    indices = [i for (i,) in read(prim["indices"], "SCALAR")]
    assert sorted(indices) == [0, 1, 2]

    # Source world coordinates and inverse-transpose normals, allowing packet quantization.
    xyz = [(3, -5, 7), (3, -7, 7), (0, -5, 11)]
    expected = [unit(4, 0, 3), unit(4, -6, 3), unit(4, 6, 3)]
    side = packet["maps"]["ColorMap"]["size"]
    assert side > 1
    pad = 2 / side
    uv = [(pad, pad), (1 - pad, pad), (pad, 1 - pad)]
    order = []
    for i in indices:
        j = min(range(3), key=lambda k: math.dist(positions[i], xyz[k]))
        assert math.dist(positions[i], xyz[j]) < 0.0003, positions
        assert math.dist(normals[i], expected[j]) < 0.0001, normals
        assert math.dist(uvs[i], uv[j]) < 0.00001, uvs
        order.append(j)
    # The reflected transform reverses winding. Any cyclic permutation is valid.
    assert order in ([2, 1, 0], [1, 0, 2], [0, 2, 1]), order

    channels = {}

    def image(channel, info):
        assert info.get("texCoord", 0) == 0
        texture = doc["textures"][info["index"]]
        source = doc["images"][texture["source"]]
        assert "uri" not in source and source["mimeType"] == "image/png"
        png = view(source["bufferView"])
        with Image.open(io.BytesIO(png)) as decoded:
            assert decoded.format == "PNG" and decoded.size == (side, side)
            rgba = decoded.convert("RGBA").tobytes()
            channels[channel] = dict(
                width=decoded.width, height=decoded.height, png_bytes=len(png), rgba_bytes=len(rgba)
            )
            return rgba

    def atlas(name):
        entry = packet["maps"][name]
        assert entry["size"] == side
        return base64.b64decode(entry["rgba"], validate=True)

    mat = doc["materials"][prim["material"]]
    pbr = mat["pbrMetallicRoughness"]
    assert mat.get("alphaMode", "OPAQUE") == "OPAQUE"
    assert pbr.get("baseColorFactor", [1] * 4) == [1] * 4
    assert pbr.get("metallicFactor", 1) == pbr.get("roughnessFactor", 1) == 1
    assert mat["normalTexture"].get("scale", 1) == 1
    assert image("base_color", pbr["baseColorTexture"]) == atlas("ColorMap")
    assert image("normal", mat["normalTexture"]) == atlas("NormalMap")
    packed = image("metallic_roughness", pbr["metallicRoughnessTexture"])
    assert packed[1::4] == atlas("RoughnessMap")[::4]
    assert packed[2::4] == atlas("MetalnessMap")[::4]
    return dict(
        channels=channels,
        png_bytes=sum(m["png_bytes"] for m in channels.values()),
        rgba_bytes=sum(m["rgba_bytes"] for m in channels.values()),
    )


def check_bounds(report, lo, hi, dimensions):
    bounds = report["bounds"]
    assert bounds["space"] == "glb"
    # Allow for quantization of each endpoint during export.
    assert math.dist(bounds["min"], lo) < 0.0003
    assert math.dist(bounds["max"], hi) < 0.0003
    assert math.dist(bounds["dimensions"], dimensions) < 0.0006


def check(exe, work):
    run = runner(exe, work)
    assets = work / "assets"
    assets.mkdir()
    source = textured()
    (assets / "prop.glb").write_bytes(source)
    fixture(work / "alpha.glb", alpha=True)
    (work / "glow.glb").write_bytes(textured(emissive=True))
    doc, raw = chunks(source)
    doc["materials"][0]["alphaMode"] = "BLEND"
    (work / "opaque-rgb.glb").write_bytes(encode_glb(doc, raw))
    doc["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"] = [1, 1, 1, 0.9999]
    (work / "almost.glb").write_bytes(encode_glb(doc, raw))
    (work / "saved.blend").touch()  # Plan only. No Blender process required.
    base = {"input": "assets/prop.glb", "target": "roblox-mobile"}
    opts = dict(base, format="glb")
    req = dict(opts, op="optimize")
    target = ("--target", opts["target"])
    flags = (*target, "--format", opts["format"])
    export = ("optimize", opts["input"], *flags)
    before = set(work.rglob("*"))
    plan = run(*export, "--plan")
    assert plan["gate_passed"] is None and plan.get("selected") is None
    assert run("-", request=dict(req, plan=True))["limits"] == plan["limits"]
    blend = run("optimize", "saved.blend", *flags, "--plan")
    assert blend["optimization"]["layout"] == "blender"
    assert run("optimize", "assets", *flags, "--plan")["requested_format"] == "glb"
    assert run("optimize", "assets", *target, "--format", "auto", "--plan")["requested_format"] == "auto"
    run(*export, "--profile", "standard", code=2)
    run(*export, "--format", "glb", code=2)

    with mcp_server(exe, work) as rpc, text_worker(exe, work) as worker:
        tools = rpc("tools/list")["tools"]
        schema = next(t["inputSchema"] for t in tools if t["name"] == "brc_optimize")
        assert set(schema["properties"]["format"]["enum"]) == {"glb", "auto", "module"}

        def mcp(code=0, **changes):
            call = rpc("tools/call", {"name": "brc_optimize", "arguments": dict(opts, **changes)})
            reply = call["structuredContent"]
            check_reply(reply)
            assert call["isError"] == (code != 0) and reply["exit"] == code, reply
            return reply.get("result")

        mcp(2, format="invalid")
        mcp(2, format={"glb": None})
        assert mcp(plan=True)["decision"]["status"] == "planned"
        pending = mcp(plan=True, input="saved.blend", format="auto")
        assert pending["format"] == "auto" and "format_reason" not in pending
        assert pending["plan"]["route"] == "blender"
        for invalid in (
            {"format": "invalid"},
            {"format": None},
            {"fast": True, "multi_angle": True},
            {"input": "assets", "reference": "prop.png"},
            {"format": {"module": None}},
            {"format": {"glb": None}},
        ):
            ask(worker, dict(req, **invalid), 2)
        assert ask(worker, dict(req, plan=True))["limits"] == plan["limits"]
        fit = {
            "input": base["input"],
            "triangles": 6000,
            "parts": 24,
            "texture_bytes": 1310720,
            "packet_bytes": 3200000,
        }
        ask(worker, [fit, dict(fit, format={"glb": None})], 2)
        assert set(work.rglob("*")) == before

        source_doc, source_bin = chunks(source)
        (work / "wrapped.glb").write_bytes(encode_glb(dict(source_doc, scene=2**32), source_bin))
        ask(worker, dict(req, input="wrapped.glb"), 2)
        ask(worker, dict(req, input="wrapped.glb", format="auto"), 2)
        run("optimize", "wrapped.glb", code=2)
        ask(worker, {"op": "inspect", "input": "wrapped.glb"}, 2)
        # Neither format can safely choose which scene the developer meant.
        ambiguous = dict(source_doc, scenes=[*source_doc["scenes"], {"nodes": []}])
        ambiguous.pop("scene", None)
        (work / "ambiguous.glb").write_bytes(encode_glb(ambiguous, source_bin))
        for fmt in ("glb", "auto"):
            ask(worker, dict(req, input="ambiguous.glb", format=fmt), 2, error="multiple scenes")

        for name, hints in [
            ("alpha.glb", ("alpha", "transparen", "opaque")),
            ("almost.glb", ("opaque",)),
            ("glow.glb", ("emiss",)),
        ]:
            error = run("optimize", name, *flags, code=2)["error"]
            assert any(word in error.lower() for word in hints), error

        policy = run("init")["policy"]
        standard = policy["profiles"]["standard"]
        config = work / "brc.json"

        def restrict(**limits):
            policy["profiles"]["standard"] = dict(standard, **limits)
            config.write_text(json.dumps(policy))

        restrict(packet_bytes=1)
        denied = ask(worker, req, 1)
        assert denied["selected"] is None and denied["resource_passed"] is False
        assert "packet_bytes" in denied["candidates"][0]["violations"]
        restrict(texture_bytes=0)
        blocked = mcp(1)
        assert blocked["decision"]["status"] == "blocked" and blocked["selected"] is None
        assert "texture_rgba_bytes" in blocked["candidates"][0]["violations"]
        config.unlink()
        assert not list(work.rglob("Scene.*"))

        # A normal module is the independent source of selected maps and canonical packet cost.
        default = run("optimize", opts["input"], *target, "--format", "module")["selected"]
        module = work / default["module"]
        assert module.name == "Scene.rbxmx" and "glb" not in default
        packet, size = payload(module)
        verified = run("verify", default["module"])
        assert verified["packet_valid"] and verified["packet_bytes"] == size
        assert default["actual"]["packet_bytes"] == size

        def artifact(report, original=source):
            assert report["gate_passed"] and report["resource_passed"]
            selected = report["selected"]
            assert selected["actual"] == default["actual"]
            path = work / selected["glb"]
            assert path == work / selected["evidence"] / "Scene.glb"
            manifest = json.loads(path.with_name("manifest.json").read_bytes())
            assert manifest["source_sha256"] == hashlib.sha256(original).hexdigest()
            for row in (report, selected, manifest, *report["candidates"]):
                assert not {"module", "game_module"} & row.keys(), row
            data = path.read_bytes()
            assert selected["glb_bytes"] == len(data)
            assert selected["glb_sha256"] == hashlib.sha256(data).hexdigest()
            return data

        first = run(*export)
        data = artifact(first)
        textures = check_glb(data, packet)
        selected = first["selected"]
        digest = selected["glb_sha256"]
        args = ("verify", selected["glb"], "--sha256")
        good = run(*args, digest)
        assert good["gate_passed"] and good["visual_passed"] is None
        assert good["glb_sha256"] == digest and good["glb_bytes"] == len(data)
        assert good["triangles"] == good["mesh_parts"] == 1
        check_bounds(good, [0, -7, 7], [3, -5, 11], [3, 2, 4])
        assert good["glb_textures"] == textures and "texture_rgba_bytes" not in good
        # Metallic and roughness share one RGB PNG in the GLB and use two maps in the module.
        assert textures["rgba_bytes"] * 4 == verified["texture_rgba_bytes"] * 3
        mismatch = run(*args, "0" * 64, code=1)
        assert not mismatch["gate_passed"] and mismatch["glb_sha256"] == digest
        assert mismatch["glb_textures"] == textures
        call = rpc(
            "tools/call",
            {
                "name": "brc_verify",
                "arguments": {
                    "input": selected["glb"],
                    "sha256": digest,
                },
            },
        )
        assert call["structuredContent"]["result"] == good
        # Invalid PNGs, geometry and bad lengths must not kill a running worker.
        doc, raw = chunks(data)
        last_png = doc["bufferViews"][doc["images"][-1]["bufferView"]]
        bad_crc = bytearray(raw)
        bad_crc[last_png["byteOffset"] + last_png["byteLength"] - 1] ^= 1
        index = doc["meshes"][0]["primitives"][0]["indices"]
        view = doc["bufferViews"][doc["accessors"][index]["bufferView"]]
        invalid = bytearray(raw)
        struct.pack_into("<H", invalid, view["byteOffset"], 65535)
        attrs = doc["meshes"][0]["primitives"][0]["attributes"]
        layout = doc["bufferViews"][doc["accessors"][attrs["POSITION"]]["bufferView"]]
        start, stride = layout["byteOffset"], layout["byteStride"]
        bad_sign = bytearray(raw)
        bad_sign[start + 47] ^= 128
        parallel = bytearray(raw)
        parallel[start + 32 : start + 44] = raw[start + 12 : start + 24]
        collapsed = bytearray(raw)
        collapsed[start + stride : start + stride + 12] = raw[start : start + 12]
        # A plausible but oversized box must still fail with intact geometry.
        oversized = doc["accessors"].copy()
        oversized[attrs["POSITION"]] = dict(oversized[attrs["POSITION"]], min=[-1, -8, 6])
        bounds = dict(doc["accessors"][attrs["POSITION"]])
        points = [struct.unpack_from("<3f", collapsed, start + i * stride) for i in range(3)]
        for field, op in (("min", min), ("max", max)):
            bounds[field] = [op(row) for row in zip(*points)]
        accessors = doc["accessors"].copy()
        accessors[attrs["POSITION"]] = bounds
        transform = dict(
            doc["nodes"][0], matrix=[int(i % 5 == 0) for i in range(16)], scale=[0, 0, 0]
        )

        def retarget(view_id, target):
            views = doc["bufferViews"].copy()
            views[view_id] = views[view_id].copy()
            if target is None:
                del views[view_id]["target"]
            else:
                views[view_id]["target"] = target
            return encode_glb(dict(doc, bufferViews=views), raw)

        vertices = doc["accessors"][attrs["POSITION"]]["bufferView"]
        indices = doc["accessors"][index]["bufferView"]
        for malformed in (
            retarget(vertices, 34963),
            retarget(indices, 34962),
            retarget(vertices, None),
            retarget(indices, None),
            retarget(doc["images"][0]["bufferView"], 34962),
            encode_glb(dict(doc, nodes=[transform]), raw),
            data[:-1],
            data.replace(b"IHDR", b"ihdr", 1),
            encode_glb(doc, bad_crc),
            encode_glb(doc, invalid),
            encode_glb(dict(doc, scene=2**32), raw),
            encode_glb(doc, bad_sign),
            encode_glb(doc, parallel),
            encode_glb(dict(doc, accessors=oversized), raw),
            encode_glb(dict(doc, accessors=accessors), collapsed),
        ):
            (work / "bad.glb").write_bytes(malformed)
            ask(worker, {"op": "verify", "input": "bad.glb"}, 2)
        assert ask(worker, {"op": "verify", "input": selected["glb"], "sha256": digest}) == good
        inspected = run("inspect", first["selected"]["glb"])
        assert inspected["source_sha256"] == first["selected"]["glb_sha256"]
        assert inspected["triangles"] == 1 and not inspected["textures"]["external_read"]
        assert inspected["textures"]["rgba_bytes"] == textures["rgba_bytes"]
        assert artifact(run(*export)) == data
        rgb = (work / "opaque-rgb.glb").read_bytes()
        assert artifact(run("optimize", "opaque-rgb.glb", *flags), rgb) == data
        assert artifact(run("-", request=req)) == data
        assert artifact(ask(worker, req)) == data
        result = mcp()
        assert result["decision"]["status"] == "passed"
        assert artifact(result) == data
        bare = json.loads(subprocess.check_output([exe, "optimize", opts["input"]], cwd=work))
        for automatic in (
            bare,
            run("optimize", opts["input"]),
            ask(worker, dict(base, op="optimize")),
            ask(worker, dict(req, format="auto")),
            mcp(format="auto"),
        ):
            assert automatic["requested_format"] == "auto" and automatic["format"] == "glb"
            assert "format_reason" not in automatic and artifact(automatic) == data
        assert artifact(run("optimize", opts["input"], "--format", "glb")) == data
        assert artifact(run("optimize", "opaque-rgb.glb"), rgb) == data
        assert list(work.rglob("*.rbxmx")) == [module]
        explicit = run("optimize", opts["input"], "--format", "module")
        assert (work / explicit["selected"]["module"]).read_bytes() == module.read_bytes()
        # Inspect source opacity before 0.9999 rounds up to 255 in the atlas.
        glbs = set(work.rglob("Scene.glb"))
        for name in ("alpha.glb", "almost.glb", "glow.glb"):
            plain = run("optimize", name, "--format", "module")
            for fallback in (run("optimize", name, "--brief"), mcp(input=name, format="auto")):
                row = fallback["selected"]
                assert fallback["format"] == "module" and "opaque" in fallback["format_reason"]
                assert "glb" not in row and row["actual"] == plain["selected"]["actual"]
                path = work / row["module"]
                assert path.read_bytes() == (work / plain["selected"]["module"]).read_bytes()
                manifest = json.loads(path.with_name("manifest.json").read_bytes())
                assert manifest["format_reason"] == fallback["format_reason"]
        assert set(work.rglob("Scene.glb")) == glbs
        legacy = ask(worker, dict(base, op="optimize", format="module"))["selected"]
        assert "glb" not in legacy
        assert (work / legacy["module"]).read_bytes() == module.read_bytes()
        mixed = ask(worker, [dict(fit, format=fmt) for fmt in ("glb", "module", "auto")])
        outputs = [row["result"]["selected"] for row in mixed["fits"]]
        assert (work / outputs[0]["glb"]).read_bytes() == (work / outputs[2]["glb"]).read_bytes()
        assert "glb" not in outputs[1] and (work / outputs[1]["module"]).is_file()
        assert outputs[0]["actual"] == outputs[1]["actual"] == outputs[2]["actual"]
        # Reuse a single decoded source across both formats and a strict error.
        jobs = [dict(fit, format=fmt, input="alpha.glb") for fmt in ("auto", "module", "glb", "auto")]
        mixed = ask(worker, jobs, 2)["fits"]
        assert [row["exit"] for row in mixed] == [0, 0, 2, 0]
        assert "format_reason" not in mixed[1]["result"]
        assert mixed[0]["result"]["format_reason"] == mixed[3]["result"]["format_reason"]
        assert len({(work / row["result"]["selected"]["module"]).read_bytes()
                    for row in mixed if row["exit"] == 0}) == 1

        # A non-flat constant normal needs one pixel even when all other maps become factors.
        doc, raw = chunks(triangle(rgb_png(1, 1, [bytes([128, 204, 230])])))
        doc["materials"] = [{"normalTexture": {"index": 0}}]
        (work / "normal.glb").write_bytes(encode_glb(doc, raw))
        normal = run("optimize", "normal.glb", *flags, "--fast")["selected"]
        doc, raw = chunks((work / normal["glb"]).read_bytes())
        (image,) = doc["images"]
        png_size = doc["bufferViews"][image["bufferView"]]["byteLength"]
        assert run("verify", normal["glb"])["glb_textures"] == {
            "channels": {"normal": dict(width=1, height=1, png_bytes=png_size, rgba_bytes=4)},
            "png_bytes": png_size,
            "rgba_bytes": 4,
        }
        # A second material cannot reinterpret the same image as another channel.
        doc["materials"].append({"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}})
        (work / "conflict.glb").write_bytes(encode_glb(doc, raw))
        run("verify", "conflict.glb", code=2)

        # Distinct sidedness keeps the two triangles in separate mesh pieces.
        pair = work / "pair.glb"
        fixture(pair)
        doc, raw = chunks(pair.read_bytes())
        doc["materials"] = [{"doubleSided": False}, {"doubleSided": True}]
        prim = doc["meshes"][0]["primitives"][0]
        doc["meshes"] = [{"primitives": [dict(prim, material=i)]} for i in range(2)]
        doc["nodes"].append({"mesh": 1, "translation": [2, 0, 0]})
        doc["scenes"][0]["nodes"].append(1)
        pair.write_bytes(encode_glb(doc, raw))
        result = run("optimize", pair.name, *flags, "--fast")["selected"]
        verified_pair = run("verify", result["glb"])
        assert verified_pair["mesh_parts"] == 2
        check_bounds(verified_pair, [0, 0, 0], [3, 1, 0], [3, 1, 0])
        assert verified_pair["glb_textures"] == dict(channels={}, png_bytes=0, rgba_bytes=0)
        doc, raw = chunks((work / result["glb"]).read_bytes())
        extra = dict(doc, accessors=[*doc["accessors"], doc["accessors"][0]])
        (work / "unused.glb").write_bytes(encode_glb(extra, raw))
        run("verify", "unused.glb", code=2)
        first, second = [m["primitives"][0] for m in doc["meshes"]]
        second.update(attributes=first["attributes"], indices=first["indices"])
        (work / "redirect.glb").write_bytes(encode_glb(doc, raw))
        run("verify", "redirect.glb", code=2)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for GLB export checks")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as scratch:
        check(Path(sys.argv[1]).resolve(), Path(scratch))
    print("static GLB export checks passed")
