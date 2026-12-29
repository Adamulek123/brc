"""Decode only the benchmark's pinned, single-primitive GLBs. No importer or asset IDs."""

import base64
import io
import json
import struct
import xml.etree.ElementTree as ET

from PIL import Image


def unpack_glb(raw, triangles):
    magic, version, size, length, kind = struct.unpack_from("<4sIIII", raw)
    if (magic, version, size, kind) != (b"glTF", 2, len(raw), 0x4E4F534A):
        raise ValueError("Invalid GLB")
    doc = json.loads(raw[20 : 20 + length])
    data = raw[28 + length :]
    (node,) = doc["nodes"]
    (mesh,) = doc["meshes"]
    (primitive,) = mesh["primitives"]
    (mat,) = doc["materials"]
    if (
        node.get("mesh") != 0
        or node.keys() - {"mesh", "name"}
        or primitive.get("mode", 4) != 4
        or primitive["material"] != 0
        or not mat["doubleSided"]
        or mat.get("alphaMode", "OPAQUE") != "OPAQUE"
    ):
        raise ValueError("Unexpected scene or material")

    def view(index):
        v = doc["bufferViews"][index]
        start = v.get("byteOffset", 0)
        return data[start : start + v["byteLength"]], v.get("byteStride")

    def values(index, kind, component, width):
        a = doc["accessors"][index]
        if (a["type"], a["componentType"]) != (kind, component) or "sparse" in a:
            raise ValueError("Unexpected accessor")
        block, stride = view(a["bufferView"])
        offset = a.get("byteOffset", 0)
        for i in range(a["count"]):
            start = offset + i * (stride or width)
            value = block[start : start + width]
            if len(value) != width:
                raise ValueError("Truncated attribute")
            yield value

    attrs = primitive["attributes"]
    vertices = b"".join(
        b"".join(row)
        for row in zip(
            values(attrs["POSITION"], "VEC3", 5126, 12),
            values(attrs["NORMAL"], "VEC3", 5126, 12),
            values(attrs["TEXCOORD_0"], "VEC2", 5126, 8),
            strict=True,
        )
    )
    indices = b"".join(values(primitive["indices"], "SCALAR", 5123, 2))
    if (
        len(indices) != 6 * triangles
        or max(struct.unpack(f"<{3 * triangles}H", indices)) >= len(vertices) // 32
    ):
        raise ValueError("Invalid triangles")

    def image(ref):
        tex = doc["textures"][ref["index"]]
        block, _ = view(doc["images"][tex["source"]]["bufferView"])
        im = Image.open(io.BytesIO(block))
        if max(im.size) > 1024:
            raise ValueError("Map too large")
        return im.convert("RGBA")

    pbr = mat["pbrMetallicRoughness"]
    packed = image(pbr["metallicRoughnessTexture"])
    maps = {
        "ColorMap": image(pbr["baseColorTexture"]),
        "NormalMap": image(mat["normalTexture"]),
        "RoughnessMap": packed.getchannel("G").convert("RGBA"),
        "MetalnessMap": packed.getchannel("B").convert("RGBA"),
    }
    header = struct.pack("<II", len(vertices) // 32, triangles)
    for im in maps.values():
        header += struct.pack("<II", *im.size)
    return header + vertices + indices + b"".join(im.tobytes() for im in maps.values())


def embed(parent, name, raw, triangles):
    payload = base64.b64encode(unpack_glb(raw, triangles)).decode()
    folder = ET.SubElement(parent, "Item", {"class": "Folder", "referent": name})
    ET.SubElement(
        ET.SubElement(folder, "Properties"), "string", name="Name"
    ).text = name
    for i, start in enumerate(range(0, len(payload), 120000)):
        item = ET.SubElement(
            folder, "Item", {"class": "StringValue", "referent": name + str(i)}
        )
        props = ET.SubElement(item, "Properties")
        ET.SubElement(props, "string", name="Name").text = str(i + 1)
        ET.SubElement(props, "string", name="Value").text = payload[
            start : start + 120000
        ]
