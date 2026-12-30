"""Fixture tests only. Use run.py for real BRC and Blender measurements."""

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from cases import CASES, HOLDOUTS, fixture, vessel
from metrics import compare, validate
from run import CONFIG, DENIAL, FORMATS, inspect_fit, optimize, protocol
from score import check_matrix, compact, evaluate


class Fixtures(unittest.TestCase):
    def test_original_inputs_unchanged(self):
        routes = json.loads(Path(__file__).with_name("corrected.json").read_bytes())["routes"]
        self.assertEqual(set(CASES), {key.split("/")[0] for key in routes})
        for case in CASES:
            self.assertEqual(
                hashlib.sha256(fixture(case)).hexdigest(), routes[case + "/module"]["source_sha256"]
            )

    def test_self_contained_glbs(self):
        for case, (shape, _, _) in (CASES | HOLDOUTS).items():
            data = fixture(case)
            self.assertEqual(data, fixture(case))
            magic, version, length, size, kind = struct.unpack_from("<4sIII4s", data)
            self.assertEqual((magic, version, length, kind), (b"glTF", 2, len(data), b"JSON"))
            doc = json.loads(data[20 : 20 + size])
            self.assertNotIn("uri", doc["buffers"][0])
            self.assertEqual(doc["accessors"][0]["count"], 6 if shape == "card" else 2016)
            self.assertEqual(doc["materials"][0]["name"], case)

    def test_closed_vessel(self):
        edges = set()
        for a, b, c in vessel():
            for edge in ((a, b), (b, c), (c, a)):
                self.assertNotIn(edge, edges)
                edges.add(edge)
        self.assertEqual(edges, {(b, a) for a, b in edges})

    def test_missing_or_duplicate_route(self):
        spec = dict(CONFIG, repeats=2)
        rows = [
            {"repeat": i, "case": c, "request": f} for i in [1, 2] for c in CASES for f in FORMATS
        ]
        check_matrix(rows, spec)
        extended = dict(protocol(True)[1], repeats=2)
        with self.assertRaises(ValueError):
            check_matrix(rows, extended)
        check_matrix(rows + [
            {"repeat": i, "case": c, "request": f} for i in [1, 2] for c in HOLDOUTS for f in FORMATS
        ], extended)
        for incomplete in (rows[1:], rows[:-1] + [rows[0]]):
            with self.assertRaises(ValueError):
                check_matrix(incomplete, spec)

    def test_unrelated_errors_are_failures(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            path = Path(temp)
            with patch("run.invoke") as call:
                for code, error, status in [
                    (1, DENIAL, "failed"),
                    (2, "bad options", "failed"),
                    (2, DENIAL, "unsupported"),
                ]:
                    call.return_value = {"exit": code, "error": error}
                    self.assertEqual(optimize(None, path, path, "glb")["status"], status)
                self.assertEqual(optimize(None, path, path, "auto")["status"], "failed")
                (path / "Scene.glb").touch()
                self.assertEqual(optimize(None, path, path, "glb")["status"], "failed")

    def test_corrupt_verified_glb(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            path = Path(temp)
            (path / "Scene.glb").write_bytes(b"corrupt")
            fit = {
                "gate_passed": True,
                "resource_passed": True,
                "limits": {"triangles": 2},
                "selected": {
                    "glb": "Scene.glb",
                    "glb_sha256": "0" * 64,
                    "actual": {"triangles": 2},
                    "visual_passed": True,
                },
            }
            with (
                patch(
                    "run.invoke",
                    side_effect=[
                        {"exit": 0, "result": fit},
                        {"exit": 0, "result": {"gate_passed": True, "glb_sha256": "0" * 64}},
                    ],
                ),
                self.assertRaisesRegex(ValueError, "Verification"),
            ):
                optimize(None, path, path, "glb")

    def test_replay_requires_original_gates(self):
        fit = {
            "gate_passed": True,
            "resource_passed": True,
            "limits": {"triangles": 2},
            "selected": {"actual": {"triangles": 3}, "visual_passed": True},
        }
        reply = {"exit": 0, "result": fit}
        with self.assertRaisesRegex(ValueError, "exceeds budget"):
            inspect_fit(reply, Path.cwd(), "module", None)
        fit["selected"]["visual_passed"] = False
        with self.assertRaisesRegex(ValueError, "passing BRC gate"):
            inspect_fit(reply, Path.cwd(), "module", None)

    def test_missing_manifest_cannot_reseal_captures(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            root = Path(temp)
            spec = {"jobs": [], "brc_sha256": "fixture", "repeats": 2}
            for name, value in [("render", {"exit": 0}), ("records", []), ("spec", spec)]:
                (root / (name + ".json")).write_text(json.dumps(value))
            (root / "scores.json").write_text("original")
            with patch("score.check_matrix"), self.assertRaisesRegex(ValueError, "Missing capture"):
                evaluate(root)
            self.assertFalse((root / "captures.sha256.json").exists())
            self.assertEqual((root / "scores.json").read_text(), "original")

    def test_changed_render_digest(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            root = Path(temp)
            for name, value in [
                ("render", {"exit": 0}),
                ("records", []),
                ("spec", {"jobs": []}),
                ("captures.sha256", {"lost.exr": "bad"}),
            ]:
                (root / (name + ".json")).write_text(json.dumps(value))
            with patch("score.check_matrix"), self.assertRaisesRegex(ValueError, "hashes changed"):
                evaluate(root)


class Metrics(unittest.TestCase):
    def setUp(self):
        self.mask = np.zeros((160, 160), bool)
        self.mask[40:120, 40:120] = True
        self.bg = CONFIG["backgrounds"]
        self.pair = {key: np.full((160, 160, 3), v) for key, v in self.bg.items() if key != "unlit"}
        for pixels in self.pair.values():
            pixels[self.mask] = 0.1 + 0.65 * pixels[self.mask]

    def test_response(self):
        validate("alpha", self.mask, self.pair, CONFIG, source=True)
        same = compare(self.mask, self.pair, self.mask, self.pair, self.bg)
        self.assertFalse(same["failed"])
        opaque = {k: v.copy() for k, v in self.pair.items()}
        opaque["light"][self.mask] = opaque["dark"][self.mask]
        lost = compare(self.mask, self.pair, self.mask, opaque, self.bg)
        self.assertAlmostEqual(lost["response_mae"], 0.65)
        self.assertEqual(lost["failed"], ["light", "response"])

    def test_emission_and_geometry(self):
        src = dict(self.pair, unlit=np.ones((160, 160, 3)))
        out = dict(self.pair, unlit=np.zeros((160, 160, 3)))
        result = compare(self.mask, src, np.roll(self.mask, 20, axis=1), out, self.bg)
        self.assertEqual(result["failed"], ["iou", "unlit"])

    def test_best_scalar_still_loses_chromatic_transmission(self):
        source = {k: v.copy() for k, v in self.pair.items()}
        source["light"][self.mask] = source["dark"][self.mask] + 0.8 * np.array([0.3, 0.65, 0.9])
        result = compare(self.mask, source, self.mask, self.pair, self.bg)
        self.assertAlmostEqual(result["scalar_response_floor"], 0.2)
        self.assertAlmostEqual(result["scalar_response_floor_at_min_iou"], 0.19)
        self.assertAlmostEqual(result["output_response_chroma"], 0)
        self.assertAlmostEqual(result["response_mae"], result["scalar_response_floor"])
        self.assertIn("response", result["failed"])
        larger = self.mask.copy()
        larger[38:40, 40:120] = True
        diluted = compare(self.mask, source, larger, self.pair, self.bg)
        self.assertGreater(diluted["iou"], 0.95)
        self.assertLess(diluted["scalar_response_floor"], 0.2)
        self.assertAlmostEqual(diluted["scalar_response_floor_at_min_iou"], 0.19)

    def test_extrema_across_repeats(self):
        same = compare(self.mask, self.pair, self.mask, self.pair, self.bg)
        changed = dict(same, iou=0.8, failed=["iou"])
        summary = {
            "backend": "fixture",
            "passed": False,
            "brc_sha256": None,
            "trials": [
                {
                    "id": f"{i}/alpha/module",
                    "source_sha256": None,
                    "sha256": None,
                    "status": "module",
                    "views": {"front": m, "rear": same},
                }
                for i, m in enumerate((same, changed), 1)
            ],
        }
        row = compact(summary, 2)["routes"]["alpha/module"]
        self.assertAlmostEqual(row["max_repeat_spread"], 0.2)
        self.assertEqual(row["worst"]["iou"], 0.8)
        self.assertEqual(row["failed_views"], ["front"])

    def test_invalid_images(self):
        blank = {k: np.full_like(v, self.bg[k]) for k, v in self.pair.items()}
        for bad in [
            blank,
            {},
            dict(self.pair, light=self.pair["dark"]),
            dict(self.pair, dark=self.pair["dark"][:-1]),
            dict(self.pair, dark=self.pair["dark"] * np.nan),
        ]:
            with self.assertRaises(ValueError):
                validate("alpha", self.mask, bad, CONFIG, source=True)


if __name__ == "__main__":
    unittest.main()
