"""Validate the static Play gate and the distinction from visual acceptance."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from edge_client import ROOT, score, sha


class Play(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name)
        data = ROOT / "docs/measurements"
        (self.dest / "report.json").write_bytes(
            (data / "edge-adaptive-windows.json").read_bytes()
        )
        self.run_data = json.loads((data / "edge-play-windows.json").read_bytes())
        place = self.dest / "ClientProbe.rbxlx"
        place.write_bytes(b"synthetic test place")
        self.run_data["probe"]["place_sha256"] = sha(place)
        (self.dest / "probe.json").write_text(json.dumps(self.run_data["probe"]))

    def result(self):
        for preset, rows in self.run_data["trials"].items():
            capture = dict(
                preset=preset, place_sha256=self.run_data["probe"]["place_sha256"], trials=rows
            )
            (self.dest / (preset + ".json")).write_text(json.dumps(capture))
        return score(self.dest, self.dest)

    def test_separate_visual_and_runtime_results(self):
        summary = self.result()
        self.assertTrue(summary["studio_runtime_passed"])
        self.assertEqual(summary["visual_misses"], ["khronos-stainedglasslamp"])
        row = self.run_data["trials"]["iphone_17_pro"][0]
        row.update(ok=False, result="allocation failed")
        self.assertFalse(self.result()["studio_runtime_passed"])

    def test_budget_and_evidence_checks(self):
        rows = self.run_data["trials"]["samsung_galaxy_a06"]
        metric = rows[0]["result"]
        metric["frameMs"].update(p95=40, max=40)
        with self.assertRaises(ValueError):
            self.result()
        metric["frameBudget30"] = False
        self.assertFalse(self.result()["studio_runtime_passed"])
        rows[-1] = rows[0]
        with self.assertRaises(ValueError):
            self.result()

    def test_capture_identity(self):
        self.result()
        path = self.dest / "iphone_17_pro.json"
        capture = json.loads(path.read_bytes())
        for change in (dict(preset="samsung_galaxy_a06"), dict(place_sha256="0" * 64)):
            path.write_text(json.dumps({**capture, **change}))
            with self.assertRaisesRegex(ValueError, "wrong preset or probe"):
                score(self.dest, self.dest)

    def test_invalid_measurements(self):
        metric = self.run_data["trials"]["iphone_17_pro"][0]["result"]
        width = metric["viewport"][0]
        metric["viewport"][0] = 0
        with self.assertRaisesRegex(ValueError, "viewport"):
            self.result()
        metric["viewport"][0] = width
        for key in ("frameMs", "stepMs"):
            original = metric[key]
            metric[key] = dict(p50=1, p95=3, max=2)
            with self.assertRaisesRegex(ValueError, "timing distribution"):
                self.result()
            metric[key] = original

    def test_changed_place(self):
        (self.dest / "ClientProbe.rbxlx").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.result()

    def test_mesh_count_types_and_storage(self):
        trial = next(
            t for t in self.run_data["trials"]["iphone_17_pro"] if t["result"]["meshes"] == 1
        )
        self.assertTrue(self.result()["studio_runtime_passed"])
        for bad in ({"meshes": True}, {"opaqueMeshes": True}, {"opaqueMeshes": 2}):
            with patch.dict(trial["result"], bad), self.assertRaisesRegex(ValueError, "mesh counts"):
                self.result()
        trial["result"]["opaqueMeshes"] = 0
        self.assertFalse(self.result()["studio_runtime_passed"])


if __name__ == "__main__":
    unittest.main()
