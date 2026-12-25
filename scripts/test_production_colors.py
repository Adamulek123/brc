"""Independent positive and negative color controls using synthetic glTF and packet data."""

import base64
import hashlib
import json
import math
import os
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POSITIONS = [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]
UV = [(0, 1), (1, 1), (1, 0), (0, 0)]
FACES = [0, 1, 2, 2, 3, 0]
TINT = [0.75, 0.5, 0.25]
PALETTE = [(250, 16, 30), (10, 240, 40), (20, 30, 200), (210, 205, 225)]


def png(rgba=False):
    def chunk(name, data):
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data))
        )

    texels = b"".join(
        bytes(t) + (bytes([64 * i + 32]) if rgba else b"")
        for i, t in enumerate(PALETTE)
    )
    stride = len(texels) // 2
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 6 if rgba else 2, 0, 0, 0))
        + chunk(
            b"IDAT", zlib.compress(b"\0" + texels[:stride] + b"\0" + texels[stride:])
        )
        + chunk(b"IEND", b"")
    )


def glb(mode=""):
    buffers = [
        b"".join(struct.pack("<3f", *p) for p in POSITIONS),
        b"".join(struct.pack("<2f", *p) for p in UV),
        struct.pack("<6H", *FACES),
        png(rgba=mode == "rgba"),
    ]
    data = b"".join(buffers)
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                        "indices": 2,
                        "material": 0,
                    }
                ]
            }
        ],
        "materials": [
            {
                "pbrMetallicRoughness": {
                    "baseColorFactor": [*TINT, 1],
                    "baseColorTexture": {
                        "index": 0,
                        "extensions": {
                            "KHR_texture_transform": {
                                "scale": [-1, 1],
                                "offset": [1, 0],
                            }
                        },
                    },
                }
            }
        ],
        "extensionsUsed": ["KHR_texture_transform"],
        "textures": [{"source": 0}],
        "images": [{"bufferView": 3, "mimeType": "image/png"}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 4,
                "type": "VEC3",
                "min": [-1, -1, 0],
                "max": [1, 1, 0],
            },
            {"bufferView": 1, "componentType": 5126, "count": 4, "type": "VEC2"},
            {"bufferView": 2, "componentType": 5123, "count": 6, "type": "SCALAR"},
        ],
        "bufferViews": [
            {
                "buffer": 0,
                "byteOffset": len(b"".join(buffers[:i])),
                "byteLength": len(chunk),
            }
            for i, chunk in enumerate(buffers)
        ],
        "buffers": [{"byteLength": len(data)}],
    }
    if mode == "external":
        doc["images"] = [{"uri": "external.png"}]
    if mode == "glass":
        doc["materials"][0].update(
            alphaMode="BLEND",
            extensions={"KHR_materials_transmission": {"transmissionFactor": 0.5}},
        )
        doc["extensionsUsed"].append("KHR_materials_transmission")
    text = json.dumps(doc).encode()
    text += b" " * (-len(text) % 4)
    data += b"\0" * (-len(data) % 4)
    return (
        struct.pack(
            "<4sIII4s", b"glTF", 2, 28 + len(text) + len(data), len(text), b"JSON"
        )
        + text
        + struct.pack("<I4s", len(data), b"BIN\0")
        + data
    )


def module(path, mode):
    a, b = math.radians(-72), math.radians(-28)
    xyz = [
        (
            x * math.cos(b),
            x * math.sin(b) * math.cos(a) - y * math.sin(a),
            x * math.sin(b) * math.sin(a) + y * math.cos(a),
        )
        for x, y, _ in POSITIONS
    ]
    scale = 16383 * 1.825 / max(abs(v) for p in xyz for v in p)
    packed = b"".join(
        struct.pack("<6h", *[round(v * scale) for v in p], 0, 0, 32767) for p in xyz
    )

    def channel(byte, factor):
        x = byte / 255
        linear = (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4) * factor
        return round(
            255
            * (
                linear * 12.92
                if linear <= 0.0031308
                else 1.055 * linear ** (1 / 2.4) - 0.055
            )
        )

    atlas = bytearray()
    for y in range(4):
        for x in range(4):
            color = PALETTE[((y + 1) % 2) * 2 + (x + 1) % 2]
            atlas.extend(channel(v, f) for v, f in zip(color, TINT, strict=True))
            atlas.append(255)
    if mode == "wrong_color":
        atlas[:] = bytes([255, 0, 255, 255]) * 16
    uv = [
        (
            0.25 + 0.5 * (u if mode == "wrong_transform" else 1 - u),
            0.25 + 0.5 * (1 - v if mode == "wrong_v" else v),
        )
        for u, v in UV
    ]
    packet = {
        "version": 1,
        "times": [0],
        "maps": {"ColorMap": {"size": 4, "rgba": base64.b64encode(atlas).decode()}},
        "parts": [
            {
                "keys": [1],
                "poses": [base64.b64encode(packed).decode()],
                "uv": uv,
                "levels": [FACES[:3] if mode == "missing_face" else FACES],
            }
        ],
    }
    data = json.dumps(packet)
    digest = hashlib.sha256(data.encode()).hexdigest()
    key = digest if mode != "bad_digest" else "0" * 64
    path.write_text(
        f'<roblox><Item class="ModuleScript"><Item class="StringValue"><Properties><string name="Name">model/1-{key}</string><string name="Value">{data}</string></Properties></Item></Item></roblox>',
        encoding="utf-8",
    )
    return digest


class Controls(unittest.TestCase):
    def test_comparison(self):
        cache = ROOT / ".local/production/colors27"
        cache.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            work = Path(tmp)
            source = work / "original.glb"
            source.write_bytes(glb())
            jobs = []
            for mode in (
                "original",
                "wrong_color",
                "wrong_transform",
                "wrong_v",
                "missing_face",
                "bad_digest",
            ):
                path = work / (mode + ".rbxmx")
                expected = module(path, mode)
                jobs.append(
                    {
                        "id": mode,
                        "source": str(source),
                        "module": str(path),
                        "packet_sha256": expected,
                    }
                )
            for key in ("source_sha256", "module_sha256", "packet_sha256"):
                jobs.append({**jobs[0], "id": key, key: "0" * 64})
            for mode in ("external", "glass", "rgba"):
                path = work / (mode + ".glb")
                path.write_bytes(glb(mode))
                jobs.append({**jobs[0], "id": mode, "source": str(path)})
            jobs.append({**jobs[0], "id": "repeat"})
            (work / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")
            cmd = [
                os.getenv("BLENDER") or "blender",
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                str(ROOT / "scripts/production_colors.py"),
                "--",
                "jobs.json",
                "results.json",
                "--images",
                "review",
            ]
            subprocess.run(cmd, cwd=work, timeout=120, check=True)
            data = json.loads((work / "results.json").read_bytes())
            self.assertEqual([r["id"] for r in data], [j["id"] for j in jobs])
            good = data[0]
            self.assertTrue(good["passed"], good)
            self.assertEqual(len(good["colors"]), 5)
            self.assertLess(max(good["colors"]), 0.004)
            self.assertGreater(min(good["ious"]), 0.998)
            self.assertEqual(len(list((work / "review/0").glob("*.png"))), 5)
            for bad in data[1:4]:
                self.assertFalse(bad["passed"], bad)
                self.assertEqual(good["ious"], bad["ious"])
                self.assertGreater(min(bad["colors"]), 0.06)
            self.assertFalse(data[4]["passed"])
            self.assertLess(max(data[4]["ious"]), 0.51)
            for r in data[5:-4]:
                self.assertFalse(r["passed"])
                self.assertIn("mismatch", r["error"])
            external, glass, rgba, repeat = data[-4:]
            self.assertFalse(external["passed"])
            self.assertIn("self-contained", external["error"])
            self.assertEqual(glass["scope"], "opaque_base_color")
            self.assertEqual(glass["flags"], ["KHR_materials_transmission", "alpha"])
            self.assertTrue(glass["passed"], glass)
            # The opaque comparison must ignore the source's fourth channel.
            self.assertEqual(rgba["colors"], good["colors"])
            self.assertEqual(rgba["ious"], good["ious"])
            self.assertEqual({**good, "id": "repeat"}, repeat)


if __name__ == "__main__":
    unittest.main()
