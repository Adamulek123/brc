"""Original MIT-licensed double door for the offline and Studio lifecycle checks."""

from io import BytesIO
import struct

from PIL import Image

from test_glb_structure import chunks, close, encode_glb, local_faces, read


def source(rev: int) -> bytes:
    if rev not in (1, 2):
        raise ValueError(f"unknown door revision {rev}")
    depth = rev / 8
    grip = (1 + rev) / 16
    offset = (depth + grip) / 2
    boxes = [
        ("Leaf", (1, 2, depth), (.04, .27, .32) if rev == 1 else (.56, .12, .04)),
        ("Handle", (grip, 2 * grip, grip), (.91, .54, .08)),
        ("Lintel", (2.25, .25, .375), (.08, .045, .025)),
    ]
    doc = dict(
        asset=dict(version="2.0", copyright="BRC contributors, MIT License"),
        scene=0, scenes=[dict(nodes=[0])],
        nodes=[
            dict(name="Entry", translation=[0, 0, 0], children=[1, 2, 7]),
            dict(name="Left", translation=[-1, 0, 0], children=[3]),
            dict(name="Right", translation=[1, 0, 0], children=[4]),
            dict(name="Leaf", translation=[.5, 1, 0], mesh=0, children=[5]),
            dict(name="Leaf", translation=[-.5, 1, 0], mesh=0, children=[6]),
            dict(name="Handle", translation=[.375, 0, offset], mesh=1),
            dict(name="Handle", translation=[-.375, 0, offset], mesh=1),
            dict(name="Lintel", translation=[0, 2.125, 0], mesh=2),
        ],
        meshes=[], materials=[], accessors=[], bufferViews=[],
    )
    data = bytearray()

    def accessor(rows, fmt, **fields):
        index = len(doc["accessors"])
        start = len(data)
        for row in rows:
            data.extend(struct.pack("<" + fmt, *row))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=start, byteLength=len(data) - start))
        doc["accessors"].append(dict(bufferView=index, count=len(rows), **fields))
        return index

    # Split the corners at hard edges. All three boxes share normals and indices.
    faces = [
        ((0, 0, -1), (3, 2, 1, 0)), ((0, 0, 1), (4, 5, 6, 7)),
        ((-1, 0, 0), (0, 4, 7, 3)), ((1, 0, 0), (1, 2, 6, 5)),
        ((0, -1, 0), (0, 1, 5, 4)), ((0, 1, 0), (3, 7, 6, 2)),
    ]
    normals = accessor([n for n, face in faces for _ in face], "3f", type="VEC3", componentType=5126)
    indices = accessor([(i + j,) for i in range(0, 24, 4) for j in (0, 1, 2, 0, 2, 3)],
                       "H", type="SCALAR", componentType=5123)
    for i, (name, size, rgb) in enumerate(boxes):
        x, y, z = (s / 2 for s in size)
        corners = [(a, b, c) for c in (-z, z) for a, b in ((-x, -y), (x, -y), (x, y), (-x, y))]
        pos = accessor([corners[j] for _, face in faces for j in face], "3f",
                       type="VEC3", componentType=5126, min=[-x, -y, -z], max=[x, y, z])
        prim = dict(attributes=dict(POSITION=pos, NORMAL=normals), indices=indices, material=i)
        doc["meshes"].append(dict(name=name, primitives=[prim]))
        pbr = dict(baseColorFactor=[*rgb, 1], metallicFactor=0)
        doc["materials"].append(dict(pbrMetallicRoughness=pbr))
    doc["buffers"] = [dict(byteLength=len(data))]
    return encode_glb(doc, data)


def color_atlas(doc, data):
    material, = doc["materials"]
    assert material.get("alphaMode", "OPAQUE") == "OPAQUE"
    pbr = material["pbrMetallicRoughness"]
    assert pbr.get("baseColorFactor", [1] * 4) == [1] * 4
    info = pbr["baseColorTexture"]
    assert info.get("texCoord", 0) == 0
    image = doc["images"][doc["textures"][info["index"]]["source"]]
    view = doc["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    with Image.open(BytesIO(data[start:start + view["byteLength"]])) as atlas:
        assert atlas.format == "PNG" and atlas.mode == "RGB"
        return atlas.copy()


def decode_delivery(rev: int, payload: bytes, verified: dict) -> dict:
    original, raw = chunks(source(rev))
    doc, data = chunks(payload)
    assert doc["scene"] == 0 and doc["scenes"] == original["scenes"]
    assert doc["nodes"] == original["nodes"]  # Includes both shared mesh references and pivots.
    nodes = [dict(name=n["name"], position=n["translation"], mesh=n.get("mesh", -1) + 1,
                  children=[i + 1 for i in n.get("children", [])]) for n in doc["nodes"]]
    atlas = color_atlas(doc, data)
    meshes = []
    for src, dst in zip(original["meshes"], doc["meshes"], strict=True):
        assert src["name"] == dst["name"]
        expected, = src["primitives"]
        prim, = dst["primitives"]
        assert prim.get("mode", 4) == 4
        assert local_faces(doc, data, prim) == local_faces(original, raw, expected)
        vertices = [list(v) for v in read(doc, data, prim["attributes"]["POSITION"])]
        indices = [i + 1 for i, in read(doc, data, prim["indices"])]
        triangles = [indices[i:i + 3] for i in range(0, len(indices), 3)]
        assert len(triangles) == 12
        size = []
        for axis in zip(*vertices):
            assert min(axis) == -max(axis) < 0
            size.append(max(axis) - min(axis))
        # BRC packs each solid color at a single UV in the sRGB atlas.
        assert prim["material"] == 0
        (u, v), = set(read(doc, data, prim["attributes"]["TEXCOORD_0"]))
        assert 0 <= u < 1 and 0 <= v < 1
        pixel = atlas.getpixel((int(u * atlas.width), int(v * atlas.height)))
        base = original["materials"][expected["material"]]["pbrMetallicRoughness"]["baseColorFactor"]
        # All fixture channels are above the linear segment of the sRGB curve.
        assert pixel == tuple(round(255 * (1.055 * c ** (1 / 2.4) - .055)) for c in base[:3])
        color = [c / 255 for c in pixel]
        meshes.append(dict(vertices=vertices, triangles=triangles, color=color, size=size))

    points = []

    def walk(index, parent):
        node = nodes[index - 1]
        origin = [a + b for a, b in zip(parent, node["position"])]
        if node["mesh"]:
            for v in meshes[node["mesh"] - 1]["vertices"]:
                points.append([a + b for a, b in zip(origin, v)])
        for child in node["children"]:
            walk(child, origin)

    root, = doc["scenes"][0]["nodes"]
    walk(root + 1, [0, 0, 0])
    assert verified["gate_passed"] and verified["triangles"] == 60 and verified["mesh_parts"] == 5
    assert verified["structure"] == dict(nodes=8, meshes=3, mesh_instances=5,
                                         stored_primitives=3, stored_triangles=36)
    bounds = verified["bounds"]
    assert bounds["space"] == "glb"
    close(bounds["min"], [min(axis) for axis in zip(*points)])
    close(bounds["max"], [max(axis) for axis in zip(*points)])
    close(bounds["dimensions"], [max(axis) - min(axis) for axis in zip(*points)])
    return dict(root=root + 1, nodes=nodes, meshes=meshes)
