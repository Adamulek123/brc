"""Original static glTF 2.0 fixtures. No downloaded meshes, images or converters."""

import itertools
import json
import math
import struct

# The labels and expected routes belong only to the evaluator.
CASES = {
    "opaque": ("card", [0.12, 0.43, 0.67, 1], {}),
    "alpha": ("card", [0.12, 0.43, 0.67, 0.35], {"alphaMode": "BLEND"}),
    "glow": ("card", [0.07, 0.11, 0.16, 1], {"emissiveFactor": [0.85, 0.2, 0.03]}),
    "pane": (
        "card",
        [0.82, 0.94, 1, 1],
        {"extensions": {"KHR_materials_transmission": {"transmissionFactor": 1}}},
    ),
    "tumbler": (
        "vessel",
        [0.87, 0.98, 1, 1],
        {
            "extensions": {
                "KHR_materials_transmission": {"transmissionFactor": 1},
                "KHR_materials_volume": {
                    "thicknessFactor": 0.12,
                    "attenuationDistance": 0.5,
                    "attenuationColor": [0.13, 0.68, 0.78],
                },
            }
        },
    ),
}


# Additional controls stay separate so the original five-case evidence replays.
HOLDOUTS = {
    "cyan": ("card", [0.18, 0.06, 0.09, 1], {"emissiveFactor": [0.04, 0.52, 0.78]}),
    "amber": (
        "narrow",
        [1, 0.97, 0.90, 1],
        {
            "extensions": {
                "KHR_materials_transmission": {"transmissionFactor": 1},
                "KHR_materials_volume": {
                    "thicknessFactor": 0.2,
                    "attenuationDistance": 1.0,
                    "attenuationColor": [0.8, 0.51, 0.4],
                },
            }
        },
    ),
    "violet": ("card", [0.06, 0.12, 0.035, 1], {"emissiveFactor": [0.23, 0.025, 0.91]}),
    "jade": (
        "vessel",
        [0.91, 1, 0.95, 1],
        {
            "extensions": {
                "KHR_materials_transmission": {"transmissionFactor": 1},
                "KHR_materials_volume": {
                    "thicknessFactor": 0.15,
                    "attenuationDistance": 0.7,
                    "attenuationColor": [0.48, 0.93, 0.35],
                },
            }
        },
    ),
}


def vessel():
    # Closed, outward-wound profile. The inner floor sits above the base.
    profile = [
        (0, -1),
        (0.62, -1),
        (0.68, -0.94),
        (0.82, 0.96),
        (0.8, 1),
        (0.74, 1),
        (0.72, 0.96),
        (0.59, -0.8),
        (0, -0.8),
    ]
    segments = 48

    def point(radius, y, i):
        angle = math.tau * (i % segments) / segments
        return radius * math.cos(angle), y, radius * math.sin(angle)

    for p, q in itertools.pairwise(profile):
        for i in range(segments):
            a, b = point(*p, i), point(*p, i + 1)
            c, d = point(*q, i), point(*q, i + 1)
            if p[0]:
                yield a, c, b
            if q[0]:
                yield b, c, d


def card():
    # A thin, double-sided translucent sheet has one interface per camera ray.
    a, b, c, d = (-1, -0.8, 0), (1, -0.8, 0), (1, 0.8, 0), (-1, 0.8, 0)
    return [(a, b, c), (a, c, d)]


def fixture(name):
    shape, tint, options = CASES[name] if name in CASES else HOLDOUTS[name]
    material = {
        "name": name,
        "doubleSided": shape == "card",
        "pbrMetallicRoughness": {
            "baseColorFactor": tint,
            "metallicFactor": 0,
            "roughnessFactor": 0.08 if "extensions" in options else 0.55,
        },
        **options,
    }
    triangles = list(card() if shape == "card" else vessel())
    if shape == "narrow":
        triangles = [[(0.85 * x, y, 0.85 * z) for x, y, z in tri] for tri in triangles]
    # Duplicate corners at hard edges. Normals and UVs are explicit even on
    # constant materials to avoid conflating import defaults with shading.
    positions, normals, coords = [], [], []
    for a, b, c in triangles:
        u, v = ([x - y for x, y in zip(p, a)] for p in (b, c))
        normal = [u[i - 2] * v[i - 1] - u[i - 1] * v[i - 2] for i in range(3)]
        normal = [x / math.hypot(*normal) for x in normal]
        positions.extend((a, b, c))
        normals.extend([normal] * 3)
        coords.extend([(0, 0), (1, 0), (0, 1)])

    data = bytearray()
    accessors, views = [], []
    for rows, fmt, typ, component in [
        (positions, "3f", "VEC3", 5126),
        (normals, "3f", "VEC3", 5126),
        (coords, "2f", "VEC2", 5126),
        ([(i,) for i in range(len(positions))], "H", "SCALAR", 5123),
    ]:
        blob = b"".join(struct.pack("<" + fmt, *row) for row in rows)
        accessors.append(
            {"bufferView": len(views), "componentType": component, "count": len(rows), "type": typ}
        )
        views.append({"buffer": 0, "byteLength": len(blob), "byteOffset": len(data)})
        data.extend(blob)
    packed = list(struct.iter_unpack("<3f", data[: views[0]["byteLength"]]))
    accessors[0].update(min=list(map(min, zip(*packed))), max=list(map(max, zip(*packed))))
    doc = {
        "asset": {"version": "2.0", "generator": "BRC material fidelity"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {
                        "material": 0,
                        "indices": 3,
                        "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                    }
                ]
            }
        ],
        "materials": [material],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(data)}],
    }
    if "extensions" in options:
        doc["extensionsUsed"] = list(options["extensions"])
    header = json.dumps(doc, separators=(",", ":"), sort_keys=True).encode()
    header += b" " * (-len(header) % 4)
    data.extend(bytes(-len(data) % 4))
    return (
        struct.pack("<4sIII4s", b"glTF", 2, 28 + len(header) + len(data), len(header), b"JSON")
        + header
        + struct.pack("<I4s", len(data), b"BIN\0")
        + data
    )
