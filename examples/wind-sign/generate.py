"""Generate two original, independent static GLBs. Python 3.11+, no packages."""

import argparse
import json
import math
import struct
from pathlib import Path


def chunk(kind, data):
    data += b" " * (-len(data) % 4)
    return struct.pack("<I4s", len(data), kind) + data


def prism(profile, depth, color):
    """Extrude a convex, counterclockwise XY outline, with a flat normal per face."""
    vertices, indices = [], []

    def face(points, normal):
        start = len(vertices)
        vertices.extend((*p, *normal) for p in points)
        for i in range(1, len(points) - 1):
            indices.extend((start, start + i, start + i + 1))

    z = depth / 2
    face([(x, y, z) for x, y in profile], (0, 0, 1))
    face([(x, y, -z) for x, y in reversed(profile)], (0, 0, -1))
    for (a, b), (x, y) in zip(profile, profile[1:] + profile[:1]):
        length = math.hypot(x - a, y - b)
        face(
            [(a, b, -z), (x, y, -z), (x, y, z), (a, b, z)],
            ((y - b) / length, (a - x) / length, 0),
        )

    data = b"".join(struct.pack("<6f", *v) for v in vertices)
    offset = len(data)
    data += struct.pack(f"<{len(indices)}H", *indices)
    positions = list(zip(*struct.iter_unpack("<6f", data[:offset])))[:3]
    vector = {
        "bufferView": 0,
        "componentType": 5126,
        "type": "VEC3",
        "count": len(vertices),
    }
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1},
                        "indices": 2,
                        "material": 0,
                    }
                ]
            }
        ],
        "materials": [
            {
                "pbrMetallicRoughness": {
                    "baseColorFactor": [*color, 1],
                    "metallicFactor": 0,
                    "roughnessFactor": 0.65,
                }
            }
        ],
        "buffers": [{"byteLength": len(data)}],
        "bufferViews": [
            {"buffer": 0, "byteLength": offset, "byteStride": 24, "target": 34962},
            {
                "buffer": 0,
                "byteLength": len(data) - offset,
                "byteOffset": offset,
                "target": 34963,
            },
        ],
        "accessors": [
            {
                **vector,
                "min": list(map(min, positions)),
                "max": list(map(max, positions)),
            },
            {**vector, "byteOffset": 12},
            {
                "bufferView": 1,
                "componentType": 5123,
                "type": "SCALAR",
                "count": len(indices),
            },
        ],
    }
    body = chunk(b"JSON", json.dumps(document).encode()) + chunk(b"BIN\0", data)
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, help="New directory for Rail.glb and Panel.glb"
    )
    folder = parser.parse_args().output
    folder.mkdir(parents=True)
    # Both files share the origin at the hinge. Meters, Y up, face toward -Z.
    rail = [
        (-1.2, 0),
        (-1.12, -0.07),
        (1.12, -0.07),
        (1.2, 0),
        (1.12, 0.07),
        (-1.12, 0.07),
    ]
    panel = [(-1, 0), (-1, -0.9), (0, -1.3), (1, -0.9), (1, 0)]
    (folder / "Rail.glb").write_bytes(prism(rail, 0.18, (0.86, 0.43, 0.08)))
    (folder / "Panel.glb").write_bytes(prism(panel, 0.05, (0.025, 0.31, 0.36)))
