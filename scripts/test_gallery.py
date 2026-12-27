"""Exercise gallery evidence checks in memory, without Blender or a compiler."""

import json
import unittest
from copy import deepcopy
from unittest.mock import MagicMock, patch

import gallery
from gallery_check import verify_row


class GalleryTests(unittest.TestCase):
    def setUp(self):
        root = gallery.ROOT
        pins = json.loads((root / "assets/library/sources.json").read_bytes())
        self.model = pins["models"]["lib_boombox"]
        self.report = json.loads((root / "docs/gallery/measurements.json").read_bytes())
        self.direct = self.report["results"]["BoomBox_brc"]
        self.reduced = self.report["results"]["BoomBox_blender"]

    def test_view_evidence(self):
        for field, change in (
            ("silhouettes", {"id": "BoomBox_blender"}),
            ("silhouettes", {"passed": False}),
            ("color", {"scope": "other"}),
            ("color", {"packet_sha256": "0" * 64}),
            ("color", {"ious": [True] * 5}),
            ("color", {"colors": [True] * 5}),
            ("silhouettes", {"ious": [True] * 5}),
        ):
            row = deepcopy(self.direct)
            row[field].update(change)
            with self.subTest(field=field, change=change), self.assertRaises(ValueError):
                verify_row(row, "brc", self.model)
        for directions in ([], [[1, 0, 0]] * 5):
            row = deepcopy(self.direct)
            row["color"]["directions"] = row["silhouettes"]["directions"] = directions
            with self.assertRaises(ValueError):
                verify_row(row, "brc", self.model)

    def test_packet_identity_from_trial_or_archive(self):
        info = self.direct["evidence"]
        packet = self.direct["color"]["packet_sha256"]
        with (
            patch.dict(info, packet_sha256="b" * 64),
            patch.dict(self.direct["color"], packet_sha256="b" * 64),
            self.assertRaisesRegex(ValueError, "packet identity"),
        ):
            verify_row(self.direct, "brc", self.model)
        info["module_sha256"] = self.direct["color"]["module_sha256"] = "a" * 64
        with self.assertRaisesRegex(ValueError, "packet identity"):
            verify_row(self.direct, "brc", self.model)
        info["packet_sha256"] = packet
        verify_row(self.direct, "brc", self.model)
        info["packet_sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "packet identity"):
            verify_row(self.direct, "brc", self.model)

    def test_counts_and_reduction_evidence(self):
        for field in ("source_triangles", "module_triangles"):
            for value in (0, -1, True, 1.0):
                row = deepcopy(self.direct)
                counts = row if field == "source_triangles" else row["evidence"]
                counts[field] = row["color"][field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    verify_row(row, "brc", self.model)
        for field in ("over_target", "glb_over_target", "residual_delta"):
            row = deepcopy(self.reduced)
            row["evidence"][field] = 1 if field == "residual_delta" else True
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify_row(row, "blender", self.model)

    def test_honest_miss_with_oblique_view(self):
        row = self.reduced
        row["color"]["directions"][0] = row["silhouettes"]["directions"][0] = [1, -2, 3]
        row["evidence"].update(glb_triangles=3001, glb_over_target=True, residual_delta=-1)
        row["geometry_passed"] = row["passed"] = False
        verify_row(row, "blender", self.model)
        row["evidence"].update(glb_triangles=0, glb_over_target=False, residual_delta=3000)
        with self.assertRaises(ValueError):
            verify_row(row, "blender", self.model)

    def test_raw_trials_and_stages(self):
        for field in ("wall_ms", "peak_bytes"):
            for value in (0, -1, True, float("inf")):
                row = deepcopy(self.direct)
                samples = [s["module"] for s in row["samples"]]
                select = max if value == float("inf") else min
                select(samples, key=lambda s: s[field])[field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    verify_row(row, "brc", self.model)
        self.direct["reduce"] = self.direct["module"]
        with self.assertRaises(ValueError):
            verify_row(self.direct, "brc", self.model)

    def test_builder_checks_completed_rows(self):
        folder, work = MagicMock(), MagicMock()
        scores = {
            "colors": {k: v.pop("color") for k, v in self.report["results"].items()},
            "blender": self.report["blender"],
            "source_rgba_bytes": self.report["source_rgba_bytes"],
        }
        (work / "scores.json").read_bytes.return_value = json.dumps(scores)
        blender = self.report["binary_sha256"]["blender"]
        with (
            patch.object(gallery, "sha", return_value=blender),
            patch.object(gallery, "jobs", return_value=[{"model": self.model}]),
            patch.object(gallery.subprocess, "run"),
        ):
            summary = (folder / "summary.json").read_bytes
            summary.return_value = json.dumps(self.report)
            gallery.evaluate(folder, blender, work)
            for field, reason in (
                ("geometry_passed", "inconsistent pass/fail verdict"),
                ("median_ms", "invalid module timing or memory summary"),
            ):
                report = deepcopy(self.report)
                row = report["results"]["BoomBox_brc"]
                if field == "geometry_passed":
                    row[field] = False
                else:
                    row["module"][field] += 1
                summary.return_value = json.dumps(report)
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, reason):
                    gallery.evaluate(folder, blender, work)


if __name__ == "__main__":
    unittest.main()
