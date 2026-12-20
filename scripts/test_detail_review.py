"""Synthetic comparisons that detect defects hidden by a global score."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from detail_review import measure, review
from PIL import Image


class Details(unittest.TestCase):
    def test_pinned_region_requires_exact_source(self):
        with tempfile.TemporaryDirectory(dir=".") as name:
            root = Path(name)
            source = root / "case-source.png"
            Image.new("RGBA", (64, 64), "white").save(source)
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            Image.new("RGBA", (64, 64), "black").save(root / "fresh.png")
            spec = {"xywh": [0, 0, 8, 8], "min_iou": 0.95, "max_color": 0.06}
            policy = {"case": {"source_png": digest, "regions": {"plate": spec}}}
            case = {
                "id": "case",
                "pitch": 0,
                "yaw": 0,
                "source": {"sha256": "src", "image": "fresh.png"},
                "module": {"sha256": "module", "image": "case-source.png"},
            }
            (root / "data.json").write_text(json.dumps({"cases": [case], "render": {}}))
            with self.assertRaises(ValueError):
                review(root, policy)
            self.assertTrue(review(root, policy, root)["regions_passed"])
            source.write_bytes((root / "fresh.png").read_bytes())
            with self.assertRaises(ValueError):
                review(root, policy, root)
            with self.assertRaises(ValueError):
                review(root, None, root)

    def test_explicit_region_gate(self):
        src = np.ones((128, 128, 4))
        out = src.copy()
        out[:8, :8, :3] = 0
        policy = {"plate": {"xywh": [0, 0, 8, 8], "min_iou": 0.95, "max_color": 0.06}}
        self.assertFalse(measure(src, out, policy)["regions_passed"])
        self.assertTrue(measure(src, src, policy)["regions_passed"])
        for rect in ([1, 1, 128, 8], [0, 0, False, 4], [-1, 0, 1, 2], [0, 0, 0, 1]):
            with self.assertRaises(ValueError):
                measure(src, out, {"plate": dict(policy["plate"], xywh=rect)})
        src[:8, :8, 3] = 0
        with self.assertRaises(ValueError):
            measure(src, out, policy)

    def test_patch(self):
        src = np.ones((128, 128, 4))
        out = src.copy()
        out[-16:, -16:, :3] = 0
        row = measure(src, out)
        self.assertLess(row["frame"]["color"], 0.06)
        self.assertEqual(
            row["worst_color"],
            {"x": 112, "y": 112, "size": 16, "iou": 1.0, "color": 1.0},
        )
        out[-16:, -16:, 3] = 0
        self.assertEqual(measure(src, out)["worst_coverage"]["iou"], 0)

    def test_alpha(self):
        src = np.ones((96, 136, 4))
        src[32:, :, :] = 0
        out = src.copy()
        out[32:, :, :3] = 1
        self.assertEqual(measure(src, out)["frame"], {"iou": 1.0, "color": 0.0})
        with self.assertRaises(ValueError):
            measure(src, out[:-1])
        with self.assertRaises(ValueError):
            measure(np.zeros_like(src), out)


if __name__ == "__main__":
    unittest.main()
