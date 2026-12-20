"""Synthetic comparisons that detect defects hidden by a global score."""

import unittest

import numpy as np
from detail_review import measure


class Details(unittest.TestCase):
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
