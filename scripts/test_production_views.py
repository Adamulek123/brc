"""Run in Blender with --background --factory-startup --disable-autoexec --python-exit-code 1."""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mobile_views as mobile
from production_views import silhouette

SIZE = mobile.SIZE


class Scanlines(unittest.TestCase):
    def mask(self, triangles):
        # Supply screen coordinates directly so exact integer edges stay exact.
        return silhouette(np.asarray(triangles) - (SIZE - 1) / 2, np.eye(2))

    def test_pinned_mobile_parity(self):
        rng = np.random.default_rng(42)
        centers = rng.uniform(-1.5, 1.5, (4200, 1, 3))
        triangles = centers + rng.uniform(-0.1, 0.1, (4200, 3, 3))
        for direction in mobile.DIRECTIONS:
            axes = mobile.projection(direction)
            np.testing.assert_array_equal(
                silhouette(triangles, axes), mobile.silhouette(triangles, axes)
            )

    def test_integer_edges_and_reversed_winding_across_blocks(self):
        left = [(2, 3), (6, 3), (2, 7)]
        right = [(6, 3), (2, 7), (6, 7)]
        expected = np.zeros((SIZE, SIZE), dtype=bool)
        expected[3:7, 2:6] = True
        np.testing.assert_array_equal(self.mask([left] * 4096 + [right]), expected)
        np.testing.assert_array_equal(self.mask([right, left[::-1], left]), expected)

    def test_horizontal_and_subpixel_edges(self):
        tiny = [(1, 4.1), (12, 4.3), (3, 4.9)]
        self.assertFalse(self.mask([tiny, [(2, 1), (3, 1), (4, 1)]]).any())
        triangle = [(2, 2.5), (5, 2.5), (2, 5.5)]
        expected = np.zeros((SIZE, SIZE), dtype=bool)
        expected[3, 2:5] = expected[4, 2:4] = expected[5, 2] = True
        for vertices in (triangle, triangle[::-1]):
            np.testing.assert_array_equal(self.mask([vertices]), expected)


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(
        unittest.defaultTestLoader.loadTestsFromTestCase(Scanlines)
    )
    if not result.wasSuccessful():
        raise RuntimeError("silhouette parity failed")
