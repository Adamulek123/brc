"""Synthetic controls for local changes hidden by whole-view color averages."""

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np
from local_detail import analyze_triptych, main
from PIL import Image


def panels(a, b):
    delta = np.minimum(255, 4 * np.abs(a.astype(np.int16) - b)).astype(np.uint8)
    return Image.fromarray(np.concatenate([a, b, delta], axis=1))


def near(regions, kind, u, v):
    for row in regions:
        x, y, w, h = row["xywh"]
        if row["kind"] == kind and x <= u < x + w and y <= v < y + h:
            return row
    return None


class LocalDetail(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "1.png"
        self.base = np.zeros((512, 512, 3), np.uint8)
        self.base[64:448, 64:448] = 165

    def scan(self, src, dst):
        panels(src, dst).save(self.path)
        report = analyze_triptych(self.path)
        self.assertEqual(
            report["sha256"], hashlib.sha256(self.path.read_bytes()).hexdigest()
        )
        return report["regions"]

    def test_plaque_and_linework(self):
        src = self.base.copy()
        dst = self.base.copy()
        src[357:369, 86:119] = [218, 194, 88]
        dst[357:369, 86:119] = [22, 16, 8]
        # Label strokes and a subtle engraving on a different surface.
        src[128:143, 240:256:3] = 0
        src[272:287, 320:336:3] = 125
        self.assertLess(np.abs(src.astype(np.int16) - dst).mean() / 255, 0.002)
        regions = self.scan(src, dst)
        self.assertIsNotNone(near(regions, "surface_color", 102, 363))
        for x, y in [(248, 136), (328, 280)]:
            hit = near(regions, "lost_detail", x, y)
            self.assertIsNotNone(hit)
            self.assertGreater(hit["source_contrast"], hit["module_contrast"])
        # Fixing the plaque must clear that warning even if the labels still differ.
        dst[357:369, 86:119] = src[357:369, 86:119]
        self.assertIsNone(near(self.scan(src, dst), "surface_color", 102, 363))

    def test_disjoint_color_channels(self):
        src = self.base.copy()
        dst = self.base.copy()
        src[320:336, 160:176:2] = [255, 0, 0]
        src[320:336, 161:176:2] = [0, 255, 0]
        dst[320:336, 160:176] = [0, 0, 255]
        self.assertIsNotNone(near(self.scan(src, dst), "surface_color", 168, 328))

    def test_wires_last_partial_extent_and_shift(self):
        src = self.base.copy()
        dst = self.base.copy()
        src[448:512, 310] = 200
        dst[204, 0:64] = 180
        regions = self.scan(src, dst)
        self.assertIsNotNone(near(regions, "missing", 310, 460))
        self.assertIsNotNone(near(regions, "added", 0, 204))
        self.assertTrue(
            all(
                x + w <= 512 and y + h <= 512
                for x, y, w, h in [v["xywh"] for v in regions]
            )
        )
        self.assertFalse(self.scan(src, src))
        # One-pixel displacement plus small noise should not trigger a warning.
        shifted = np.roll(src, 1, axis=1)
        shifted[shifted > 0] += 3
        self.assertFalse(self.scan(src, shifted))

    def test_cli_and_evidence(self):
        def invoke(*args):
            with redirect_stdout(io.StringIO()) as out:
                code = main([str(self.root), *(str(s) for s in args), "--json"])
            reply = json.loads(out.getvalue())
            self.assertEqual(reply["exit"], code)
            return reply

        self.assertEqual(invoke()["exit"], 2)
        same = panels(self.base, self.base)
        for i in range(1, 6):
            same.save(self.root / f"{i}.png")
        self.assertEqual(invoke("--fail-on-warning")["exit"], 0)
        changed = self.base.copy()
        changed[64:80, 64:80] = 20
        panels(self.base, changed).save(self.root / "5.png")
        report = self.root / "report.json"
        advisory = invoke(report)
        self.assertEqual(advisory["exit"], 0)
        self.assertTrue(advisory["result"]["review_needed"])
        self.assertEqual(len(advisory["result"]["views"]), 5)
        self.assertEqual(invoke("--fail-on-warning")["exit"], 1)
        self.assertEqual(invoke(report)["exit"], 2)
        self.assertEqual(json.loads(report.read_bytes()), advisory["result"])

    def test_invalid_images(self):
        same = panels(self.base, self.base)
        self.path.write_bytes(b"corrupt")
        with self.assertRaises(OSError):
            analyze_triptych(self.path)
        stale = same.copy()
        stale.putpixel((1024, 0), (255, 255, 255))
        black = np.zeros_like(self.base)
        for image in [
            same.resize((768, 256)),
            same.convert("RGBA"),
            stale,
            panels(black, self.base),
            panels(self.base, black),
        ]:
            image.save(self.path)
            with self.assertRaises(ValueError):
                analyze_triptych(self.path)
        same.save(self.path, transparency=(0, 0, 0))
        with self.assertRaises(ValueError):
            analyze_triptych(self.path)

    def test_invalid_end_chunk(self):
        panels(self.base, self.base).save(self.path)
        raw = self.path.read_bytes()
        end = raw[-12:]
        for invalid in (raw[:-4], raw + end, raw[:-4] + bytes(4) + end):
            self.path.write_bytes(invalid)
            with self.assertRaisesRegex(ValueError, "invalid PNG end chunk"):
                analyze_triptych(self.path)

    def test_independent_panel_rounding(self):
        # production_colors.evidence amplifies the difference before rounding.
        # Two values that both round to 165 can differ by nearly one level.
        same = panels(self.base, self.base)
        same.putpixel((1024 + 128, 128), (4, 0, 0))
        same.save(self.path)
        self.assertEqual(analyze_triptych(self.path)["regions"], [])
        same.putpixel((1024 + 128, 128), (5, 0, 0))
        same.save(self.path)
        with self.assertRaisesRegex(ValueError, "difference panel"):
            analyze_triptych(self.path)


if __name__ == "__main__":
    unittest.main()
