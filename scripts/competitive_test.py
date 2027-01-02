"""Offline checks for independent measurements and failure accounting."""

import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from competitive import LIMITS, PINS, ROOT, measure, read_glb, resize, view_bytes
from competitive_report import ORDER, check_camera, matches_manifest, read_image, score, summarize
from test_source import encode_glb


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / ".local"
        scratch.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def test_manifest_line_endings(self):
        manifest = self.work / "pins.json"
        lf = b'{"a":1}\n'
        crlf = b'{"a":1}\r\n'
        for data in (lf, crlf):
            manifest.write_bytes(data)
            for other in (lf, crlf):
                self.assertTrue(matches_manifest(manifest, hashlib.sha256(other).hexdigest()))
            self.assertFalse(matches_manifest(manifest, hashlib.sha256(b'{"a":2}\n').hexdigest()))

    def test_texture_allocation_and_instances(self):
        # Image first so the geometry view must move when pixels are resized.
        data = io.BytesIO()
        Image.new("RGB", (1024, 1024), "red").save(data, format="PNG")
        png = data.getvalue()
        offset = (len(png) + 3) & ~3
        binary = png.ljust(offset, b"\0") + bytes(range(36))
        doc = {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(binary)}],
            "bufferViews": [
                {"buffer": 0, "byteLength": len(png)},
                {"buffer": 0, "byteLength": 36, "byteOffset": offset},
            ],
            "images": [{"bufferView": 0, "mimeType": "image/png"}],
            "accessors": [{"bufferView": 1, "type": "VEC3", "componentType": 5126, "count": 3}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "nodes": [{"mesh": 0}, {"mesh": 0}],
            "scenes": [{"nodes": [0, 1]}],
        }
        original = self.work / "source.glb"
        original.write_bytes(encode_glb(doc, binary))
        out = self.work / "compact.glb"
        resize(original, out)
        info = measure(out)
        self.assertEqual((info["triangles"], info["primitives"]), (2, 2))
        self.assertGreater(measure(original)["rgba_bytes"], LIMITS["rgba_bytes"])
        self.assertLessEqual(info["rgba_bytes"], LIMITS["rgba_bytes"])
        meta, buf = read_glb(out)
        self.assertEqual(view_bytes(meta["bufferViews"][1], buf), bytes(range(36)))

    def test_union_and_empty_frame(self):
        mask = np.array([[True, True]])
        rgb = np.ones((1, 2, 3))
        frame = mask, rgb
        self.assertTrue(score(frame, frame)["passed"])
        mask2 = np.array([[False, True]])
        result = score(frame, (mask2, rgb * mask2[:, :, None]))
        self.assertEqual(result, dict(iou=0.5, mae=0.5, passed=False))
        blank = self.work / "blank.png"
        Image.new("RGBA", (256, 256)).save(blank)
        with self.assertRaisesRegex(ValueError, "empty frame"):
            read_image(blank)
        Image.new("RGBA", (256, 256), (0, 0, 0, 255)).save(blank)
        with self.assertRaisesRegex(ValueError, "no background"):
            read_image(blank)

    def test_frozen_cameras(self):
        directions = [[1, -2, 1], [-2, 1, 1], [1, 2, -1]]
        camera = dict(directions=directions, center=[-1.0, 0, 1], diameter=2.5)
        check_camera(camera)
        for bad in ([directions[0]] * 3, directions[::-1], directions[:2],
                    [[True, -2, 1], *directions[1:]]):
            with self.assertRaisesRegex(ValueError, "directions"):
                check_camera(dict(camera, directions=bad))
        for center in (None, [0, 1], [0, 0, float("nan")], [0, 1, False]):
            with self.assertRaisesRegex(ValueError, "framing"):
                check_camera(dict(camera, center=center))
        for diameter in (None, 0, -1, float("inf"), float("nan"), True):
            with self.assertRaisesRegex(ValueError, "framing"):
                check_camera(dict(camera, diameter=diameter))

    def test_refusal_counts_as_attempt(self):
        rows = {k: dict(status="refused", ms=10, passed=False) for k in ORDER}
        for result in summarize([dict(rows=rows)]).values():
            self.assertEqual(result["median_ms"], 10)
            self.assertEqual(result["refused"], 1)
            self.assertEqual(result["both"], 0)
            self.assertIsNone(result["median_max_mae"])

    def test_recorded_comparison(self):
        pins = PINS.read_text(encoding="utf8")
        report = json.loads(PINS.with_name("measurements.json").read_bytes())
        self.assertEqual(report["pins_lf_sha256"], hashlib.sha256(pins.encode()).hexdigest())
        self.assertEqual(report["invalid"], [])
        self.assertEqual(report["limits"], LIMITS)
        self.assertEqual(len(report["models"]), 30)
        for model, pin in zip(report["models"], json.loads(pins)["models"], strict=True):
            self.assertEqual(model["asset"], pin["asset"])
            self.assertEqual(model["rows"]["original"]["costs"]["sha256"], pin["sha256"])
            self.assertEqual(set(model["rows"]), set(ORDER))
            for row in model["rows"].values():
                if row["status"] != "built":
                    self.assertFalse(row["passed"])
                    continue
                self.assertEqual(len(row["views"]), 3)
                self.assertEqual(row["min_iou"], min(v["iou"] for v in row["views"]))
                self.assertEqual(row["max_mae"], max(v["mae"] for v in row["views"]))
                visual = row["min_iou"] >= report["min_iou"] and row["max_mae"] <= report["max_mae"]
                over = [k for k, cap in LIMITS.items() if row["costs"][k] > cap]
                self.assertEqual(row["over"], over)
                self.assertEqual(row["passed"], visual and not over)
        self.assertEqual(report["summary"], summarize(report["models"]))


if __name__ == "__main__":
    unittest.main()
