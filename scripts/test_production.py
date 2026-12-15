"""Audit production evidence without compiler binaries, downloads or Blender."""

import json
import math
import struct
import unittest
from unittest.mock import Mock

from bench_mobile import accepted
from production_blend import distinct_faces
from production_suite import POLICIES, ROOT, SOURCES, refusal, rejection, sha, summarize


class Production(unittest.TestCase):
    def test_blender_duplicate_faces(self):
        # Two instances of a mesh with reversed duplicate indices. An
        # additional, unused mesh must not contribute to the active scene.
        mesh = {"primitives": [{"indices": 0}]}
        doc = {
            "accessors": [{"count": 9, "componentType": 5123, "bufferView": 0}],
            "bufferViews": [{"byteOffset": 4}],
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0, "children": [1]}, {"mesh": 0}, {"mesh": 1}],
            "meshes": [mesh, mesh],
        }
        body = json.dumps(doc).encode()
        body += b" " * (-len(body) % 4)
        source = Mock()
        source.read_bytes.return_value = (
            struct.pack("<4sIII4s", b"glTF", 2, 52 + len(body), len(body), b"JSON")
            + body
            + struct.pack("<I4sI9Hxx", 24, b"BIN\0", 0, 0, 1, 2, 2, 1, 0, 0, 2, 3)
        )
        self.assertEqual(distinct_faces(source), 4)

    def test_errors(self):
        batch = {"exit": 2, "result": {"fits": [{"exit": 2, "error": "broken"}]}}
        self.assertFalse(accepted(batch, False))
        self.assertTrue(accepted(batch, True))
        self.assertFalse(accepted({"exit": 2, "error": "broken"}, True))
        self.assertFalse(accepted({"exit": 2, "result": {"fits": []}}, True))
        with self.assertRaises(ValueError):
            rejection("broken")
        with self.assertRaises(ValueError):
            rejection(
                "static GLB import failed, try Blender evaluation with --input or save as .blend: bad file"
            )
        with self.assertRaises(ValueError):
            refusal(
                {
                    "misses": [
                        {"metrics": {"color": 0.06, "iou": 0.95}, "violations": []}
                    ]
                },
                {"resource_passed": True},
            )
        with self.assertRaises(ValueError):
            refusal(
                {"misses": [{"metrics": None, "violations": []}]},
                {"resource_passed": False},
            )

    def digest(self, value):
        self.assertRegex(value, r"^[a-f0-9]{64}$")

    def fit(self, row, policy, model, route):
        if row["status"] == "unsupported":
            self.assertEqual(route, "native")
            self.assertEqual(
                rejection(
                    "static GLB import failed, try Blender evaluation with --input or save as .blend: "
                    + row["reason"]
                ),
                row,
            )
            return
        removed = row.get("duplicate_faces_removed", 0)
        expected = (
            244
            if route == "saved-blend" and model["id"] == "khronos-abeautifulgame"
            else 0
        )
        self.assertEqual(removed, expected)
        self.assertEqual(row["source_triangles"] + removed, model["triangles"])
        self.digest(row["control_rgb"])
        if route == "saved-blend":
            self.digest(row["blend_sha256"])
            self.assertGreater(row["blend_bytes"], 0)
        limits = {
            "triangles": policy["triangles"],
            "mesh_parts": policy["parts"],
            "texture_rgba_bytes": policy["texture_bytes"],
            "packet_bytes": policy["packet_bytes"],
        }
        if row["status"] in ("visual", "budget"):
            self.assertNotIn("module_sha256", row)
            self.assertEqual(12, row["attempts"])
            self.assertEqual(
                [(a["budget"], a["atlas_size"]) for a in row["misses"]],
                [
                    (policy["triangles"] // d, n)
                    for d in (1, 2, 4)
                    for n in (256, 128, 64, 32)
                ],
            )
            for a in row["misses"]:
                actual = a["actual"]
                if actual is None:
                    self.assertEqual(a["violations"], ["atlas_too_small"])
                    self.assertIsNone(a["metrics"])
                    self.assertLess(
                        a["atlas_size"] // math.ceil(math.sqrt(model["materials"])), 8
                    )
                    continue
                self.assertEqual(set(actual), set(limits))
                errors = {
                    k for k, v in actual.items() if v is not None and v > limits[k]
                }
                self.assertEqual(set(a["violations"]), errors)
                self.assertEqual(bool(errors), a["metrics"] is None)
                if not errors:
                    self.assertTrue(all(v and v > 0 for v in actual.values()))
            check = dict(row)
            refusal(check, {"resource_passed": row["status"] == "visual"})
            self.assertEqual(row, check)
            return
        for k in ("packet_sha256", "module_sha256"):
            self.digest(row[k])
        self.assertEqual(set(limits), set(row["actual"]))
        self.assertTrue(all(0 < row["actual"][k] <= v for k, v in limits.items()))
        self.assertGreater(row["module_bytes"], row["actual"]["packet_bytes"])
        self.assertTrue(0.95 <= row["iou"] <= 1 and 0 <= row["color"] <= 0.06)
        self.assertEqual(len(row["views"]), 5)
        self.assertEqual(len({tuple(d) for d in row["directions"]}), 5)
        self.assertTrue(all(0 <= v <= 1 for v in row["views"]))
        self.assertEqual(
            row["status"], "passed" if min(row["views"]) >= 0.95 else "silhouette"
        )

    def test_reports(self):
        manifests = {n: ROOT / "assets/production" / (n + ".json") for n in SOURCES}
        sources = [
            m for f in manifests.values() for m in json.loads(f.read_bytes())["models"]
        ]
        self.assertEqual(24, len(sources))
        self.assertEqual(len(sources), len({m["sha256"] for m in sources}))
        expected = {m["id"]: m for m in sources}
        self.assertEqual(len(sources), len(expected))
        for route, file in (
            ("native", "production-windows"),
            ("saved-blend", "production-blend-windows"),
        ):
            r = json.loads((ROOT / "docs/measurements" / (file + ".json")).read_bytes())
            self.assertEqual(route, r["route"])
            self.assertEqual(r["manifests"], {n: sha(f) for n, f in manifests.items()})
            self.digest(r["binary_sha256"])
            self.digest(r["blender_sha256"])
            self.assertEqual(r["models"], list(expected))
            policies = (
                POLICIES if route == "native" else {"standard": POLICIES["standard"]}
            )
            self.assertEqual(r["policies"], policies)
            self.assertEqual(
                set(r["rows"]), {k + "/" + tier for k in expected for tier in policies}
            )
            for key, row in r["rows"].items():
                name, tier = key.split("/")
                with self.subTest(route=route, key=key):
                    self.fit(row, policies[tier], expected[name], route)
            self.assertEqual(
                set(r["samples"]), {"cold", "ready"} if route == "native" else {"cold"}
            )
            self.assertGreater(r["trials"], 0)
            for transport in r["samples"].values():
                self.assertEqual(set(transport), set(expected))
                for samples in transport.values():
                    self.assertEqual(len(samples), r["trials"])
                    for sample in samples:
                        for k in ("wall_ms", "peak_bytes", "reply_bytes"):
                            self.assertTrue(math.isfinite(sample[k]) and sample[k] > 0)
            self.assertEqual(r["summary"], summarize(r["rows"], r["samples"]))


if __name__ == "__main__":
    unittest.main()
