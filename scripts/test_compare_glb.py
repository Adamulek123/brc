"""Native offline GLB comparison. Original, in-memory controls and real optimize output."""

import base64
import hashlib
import json
import re
import struct
import sys
import tempfile
from pathlib import Path

from test_automation import png as reference
from test_kit import fixture, runner
from test_source import digest, encode_glb, png, rgb_png, triangle


def modify(data, change):
    end = 20 + struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20:end])
    change(doc)
    return encode_glb(doc, data[end + 8:])


def marking(ink):
    # A small T on a white field. Keep another mark so both maps vary.
    def pixel(x, y):
        if (x == 8 and 8 <= y <= 10) or (y == 8 and 7 <= x <= 9):
            return ink
        return 0 if x == y == 2 else 255

    rows = [bytes(pixel(x, y) for x in range(32) for _ in range(3)) for y in range(32)]
    return triangle(rgb_png(32, 32, rows))


def colored_grid():
    # More than a million indexed corners, well below the vertex and triangle caps.
    n = 410
    side = n + 1
    count = side * side
    vertices = b"".join(struct.pack("<6f4B", x / n, y / n, 0, 0, 0, 1, x % 256, y % 256, 0, 255)
                        for y in range(side) for x in range(side))
    indices = b"".join(struct.pack("<6I", i, i + 1, i + side, i + side, i + 1, i + side + 1)
                       for y in range(n) for i in range(y * side, y * side + n))
    binary = vertices + indices
    return encode_glb({
        "asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2}, "indices": 3}]}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            dict(buffer=0, byteLength=len(vertices), byteStride=28),
            dict(buffer=0, byteOffset=len(vertices), byteLength=len(indices)),
        ],
        "accessors": [
            dict(bufferView=0, componentType=5126, count=count, type="VEC3", min=[0, 0, 0], max=[1, 1, 0]),
            dict(bufferView=0, byteOffset=12, componentType=5126, count=count, type="VEC3"),
            dict(bufferView=0, byteOffset=24, componentType=5121, count=count, type="VEC4", normalized=True),
            dict(bufferView=1, componentType=5125, count=6 * n * n, type="SCALAR"),
        ],
    }, binary)


def page(work, result):
    assert json.loads((work / result["report"]).read_bytes()) == result
    text = (work / result["html"]).read_text(encoding="utf-8")
    payload, script = re.findall(r"<script[^>]*>(.*?)</script>", text, re.S)
    assert "<" not in payload and "Heatmap" in script
    key = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert "script-src 'sha256-" + key + "'" in text
    data = json.loads(payload)
    assert data["result"] == result and len(data["images"]) == 5
    for triple in data["images"]:
        assert len(triple) == 3
        for encoded in triple:
            image = base64.b64decode(encoded, validate=True)
            assert image.startswith(b"\x89PNG") and struct.unpack_from(">II", image, 16) == (512, 512)
    return data["images"]


def check(exe, work):
    run = runner(exe, work)
    source = work / "left.glb"
    other = work / "right.GLB"
    fixture(source, black=True)
    other.write_bytes(source.read_bytes())

    def compare(out, *args, code=0):
        result = run("compare", source.name, other.name, "--out", out, *args, code=code)
        if code != 2:
            assert result["gate_passed"] == (code == 0) and len(result["views"]) == 5
            assert result["source"]["sha256"] == digest(source)
            assert result["output"]["sha256"] == digest(other)
            assert all(v["passed"] == (not v["failed_checks"]) for v in result["views"])
        return result

    same = compare("same", "--max-color", "0", "--min-iou", "1", "--max-detail", "0")
    assert len({tuple(v["direction"]) for v in same["views"]}) == 5
    assert all(v["common_pixels"] and v["detail"] == 0 for v in same["views"])
    assert all(a == b for a, b, _ in page(work, same))
    compare("same", code=2)
    page(work, same)
    run("compare", source.name, other.name, code=2)
    (work / "old.png").write_bytes(reference(b"\xff\xff\xff"))
    assert run("compare", "old.png", "old.png")["gate_passed"]
    run("compare", "old.png", "old.png", "--min-iou", "0", code=2)
    run("compare", "old.png", other.name, "--out", "invalid", code=2)
    for args in [("--max-detail", "NaN"), ("--max-color", "1.1"),
                 ("--min-edge-f1", "0.5"), ("--region", "top:id:0,1,1,512"),
                 ("--region", "front:id:0,0,1,1"), ("--region", "no:id:1,1,1,1")]:
        compare("invalid", *args, code=2)
    assert not (work / "invalid").exists()

    black = source.read_bytes()
    for key, value in [("translation", [2, 0, 0]), ("scale", [.5, .5, .5])]:
        other.write_bytes(modify(black, lambda d: d["nodes"][0].update({key: value})))
        result = compare(key, code=1)
        assert result["views"][0]["iou"] < .4
    other.write_bytes(modify(black, lambda d: d["nodes"][0].update(rotation=[0, 1, 0, 0])))
    assert "no_overlap" in compare("flipped", "--min-iou", "0", "--max-color", "1",
                                   "--max-detail", "1", code=1)["views"][0]["failed_checks"]

    def add_part(doc):
        doc["nodes"].append(dict(mesh=0, translation=[.78, .78, 0], scale=[.05]*3))
        doc["scenes"][0]["nodes"].append(1)

    source.write_bytes(modify(black, add_part))
    other.write_bytes(black)
    front = compare("missing", code=1)["views"][0]
    assert front["iou"] > .99 and front["missing_pixels"] and front["failed_checks"] == ["detail"]
    source.write_bytes(black)
    other.write_bytes(modify(black, add_part))
    assert compare("extra", code=1)["views"][0]["added_pixels"]

    def distant(doc):
        add_part(doc)
        doc["nodes"][1]["translation"] = [20, 40, 60]

    other.write_bytes(modify(black, distant))
    assert compare("outside", code=1)["failed_checks"] == ["outside_source_bounds"]
    other.write_bytes(black)
    compare("invalid", "--region", "front:flat:155,300,48,48", "--min-edge-f1", ".5", code=2)
    source.write_bytes(triangle(png(0, 0, 0)))
    assert compare("constant")["missing_maps"] == ["base_color"]

    def unbind_part(doc):
        attributes = doc["meshes"][0]["primitives"][0]["attributes"]
        doc["meshes"].append({"primitives": [{"attributes": attributes}]})
        doc["nodes"][1]["mesh"] = 1

    source.write_bytes(modify(triangle(png(255, 255, 255)), add_part))
    other.write_bytes(modify(source.read_bytes(), unbind_part))
    partial = compare("partial")
    assert partial["source"]["textures"]["base_color"] == 2
    assert partial["output"]["textures"]["base_color"] == 1
    assert partial["missing_maps"] == []

    other.write_bytes(black)
    source.write_bytes(marking(0))
    assert "lost_base_texture" in compare("unbound", code=1)["failed_checks"]
    other.write_bytes(marking(255))
    result = compare("blur", code=1)
    view = result["views"][0]
    assert view["color"] < .01 and view["failed_checks"] == ["detail"]
    before, after, _ = page(work, result)[0]
    assert view["hotspots"] and before != after
    compare("relaxed", "--max-detail", "1")
    region = "front:</script>:155,300,48,48"
    result = compare("region", "--region", region, "--max-detail", "1",
                     "--max-color", "1", "--min-edge-f1", ".5", code=1)
    assert result["views"][0]["regions"][0]["failed_checks"] == ["edge_f1"]
    page(work, result)

    def shift_uv(doc):
        doc["extensionsUsed"] = ["KHR_texture_transform"]
        binding = doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]
        binding["extensions"] = {"KHR_texture_transform": {"offset": [.25, 0]}}

    other.write_bytes(modify(source.read_bytes(), shift_uv))
    assert compare("bad-uv", code=1)["views"][0]["detail"] > .15
    def broken_normal(doc):
        doc["materials"] = [{"normalTexture": {"index": 0}}]

    broken = modify(triangle(b"corrupt normal map"), broken_normal)
    for data, error in [
        (triangle(b"bad png"), "texture 0"), (triangle(), "embedded"),
        (broken, "texture 0"), (triangle(png(1, 2, 3)[:-12]), "texture 0"),
        (modify(source.read_bytes(), lambda d: d["accessors"][2].update(count=2)), "coordinates"),
        (black + b"bad", "suffix"),
        (modify(black, lambda d: d["materials"][0].update(alphaMode="BLEND")), "opaque"),
        (modify(black, lambda d: d["nodes"][0].update(children=[0])), "scene"),
        (modify(black, lambda d: d["meshes"][0].update(primitives=d["meshes"][0]["primitives"]*257)), "256"),
    ]:
        other.write_bytes(data)
        message = compare("bad", code=2)["error"]
        assert "output" in message and error in message, message
        assert not (work / "bad").exists()

    source.write_bytes(colored_grid())
    other.write_bytes(source.read_bytes())
    grid = compare("indexed-colors", "--min-iou", "1", "--max-detail", "0")
    assert grid["source"]["triangles"] == 336200
    fit = run("optimize", source.name, "--format", "glb", code=2)
    assert "COLOR_0 unwrap budget exceeded" in fit["error"]

    fixture(source)
    chosen = run("optimize", source.name, "--format", "glb")["selected"]
    run("verify", chosen["glb"], "--sha256", chosen["glb_sha256"])
    result = run("compare", source.name, chosen["glb"], "--out", "actual")
    assert result["gate_passed"] and result["output"]["sha256"] == chosen["glb_sha256"]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check(Path(sys.argv[1]).resolve(), Path(temp))
    print("offline GLB comparison checks passed")
