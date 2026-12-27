"""Synthetic comparisons that detect defects hidden by a global score."""

import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import showcase_render
from detail_review import edge_metrics, main, measure, review
from PIL import Image


class Details(unittest.TestCase):
    def test_blurred_lettering_fails_only_the_opt_in_gate(self):
        source = np.full((64, 64, 4), 0.5)
        source[:, :, 3] = 1
        out = source.copy()
        source[24:30, 25:32:2, :3] -= 0.08
        spec = {"xywh": [24, 24, 8, 8], "min_iou": 0.95, "max_color": 0.06}
        regions = {"label": spec}
        self.assertTrue(measure(source, out, regions)["regions_passed"])
        spec["min_edge_f1"] = 0.5
        actual = measure(source, out, regions, edges=True)
        self.assertFalse(actual["regions_passed"])
        self.assertEqual(actual["regions"]["label"]["edge_f1"], 0)
        self.assertEqual(actual["worst_detail"]["edge_recall"], 0)
        spec["min_edge_f1"] = 1
        self.assertTrue(measure(source, source, regions)["regions_passed"])
        # A featureless reference cannot prove detail retention.
        with self.assertRaisesRegex(ValueError, "no measurable source edges"):
            measure(out, out, regions)
        for invalid in [True, -0.5, 1.1, None, float("nan")]:
            spec["min_edge_f1"] = invalid
            with self.assertRaises(ValueError):
                measure(source, source, regions)

    def test_edge_polarity_transparency_and_added_detail(self):
        a = np.ones((16, 16, 4))
        a[:, :8, :3] = 0
        self.assertEqual(edge_metrics(a, a[:, ::-1])["edge_f1"], 0)
        b = a.copy()
        b[:, 2:4, :3] = 1
        self.assertEqual(edge_metrics(a, b)["edge_recall"], 1)
        self.assertAlmostEqual(edge_metrics(a, b)["edge_precision"], 1 / 3)
        self.assertAlmostEqual(edge_metrics(b, a)["edge_recall"], 1 / 3)
        for color in (0, 1):
            wire = np.zeros_like(a)
            wire[:, :, :3] = color
            wire[:, 6, 3] = 1
            self.assertEqual(edge_metrics(wire, np.zeros_like(a))["edge_f1"], 0)
            hidden = wire.copy()
            hidden[:, :6, :3] = 1 - color
            self.assertEqual(edge_metrics(wire, hidden)["edge_f1"], 1)

    def test_detail_evidence_and_json_failures(self):
        docs = Path(__file__).resolve().parents[1] / "docs" / "edge"

        def invoke(*args):
            with redirect_stdout(io.StringIO()) as stdout:
                status = main([str(a) for a in args] + ["--json"])
            reply = json.loads(stdout.getvalue())
            self.assertEqual(status, reply["exit"])
            return reply

        with tempfile.TemporaryDirectory(dir=".") as name:
            path = Path(name)
            report = path / "report.json"
            args = [docs, report, "--regions", docs / "detail-regions.json"]
            reply = invoke(*args)
            self.assertEqual(reply["exit"], 1)
            self.assertEqual(reply["result"], json.loads(report.read_bytes()))
            cases = reply["result"]["cases"]
            drill = cases["ph-drill-press-01"]["regions"]
            self.assertLess(drill["side-label"]["color"], 0.06)
            self.assertFalse(drill["side-label"]["passed"])
            self.assertEqual(drill["side-label"]["failed_checks"], ["edge_f1"])
            self.assertTrue(drill["table-slots"]["passed"])
            lamp = cases["khronos-stainedglasslamp"]["regions"]
            self.assertLess(lamp["foot-engraving"]["edge_recall"], 0.2)
            self.assertEqual(invoke(*args)["exit"], 2)
            self.assertEqual(reply["result"], json.loads(report.read_bytes()))

            policy_path = path / "bad.json"
            policy_path.write_text('{"label":1,"label":2}')
            self.assertIn("Duplicate", invoke(docs, "--regions", policy_path)["error"])
            policy = json.loads((docs / "detail-regions.json").read_bytes())
            policy["ph-drill-press-01"]["view"]["yaw"] += 1
            policy_path.write_text(json.dumps(policy))
            self.assertIn(
                "view mismatch", invoke(docs, "--regions", policy_path)["error"]
            )

            data = json.loads((docs / "data.json").read_bytes())
            data["cases"][0]["source"].update(
                image=str(docs / "ph-drill-press-01-module.png")
            )
            (path / "data.json").write_text(json.dumps(data))
            self.assertIn("Stale", invoke(path)["error"])

    def test_render_binds_both_pngs_before_review(self):
        with tempfile.TemporaryDirectory(dir=".") as name:
            root = Path(name).resolve()
            source = root / "case.glb"
            source.write_bytes(b"source")
            module = root / "case/selected.rbxmx"
            module.parent.mkdir()
            module.write_bytes(b"module")
            case = {"id": "case", "pitch": 0, "yaw": 0}
            for label, file in (("source", source), ("module", module)):
                case[label] = {
                    "path": str(file),
                    "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
                    "image": f"images/{label}.png",
                }
            (root / "data.json").write_text(json.dumps({"cases": [case]}))
            bpy, scene = MagicMock(), MagicMock()
            bpy.app.version_string = "test"
            scene.cycles.device = "test"

            def capture(write_still):
                path = Path(scene.render.filepath)
                color = "white" if path.stem == "source" else "black"
                Image.new("RGBA", (64, 64), color).save(path)
                return {"FINISHED"}

            bpy.ops.render.render.side_effect = capture
            with (
                patch.dict(sys.modules, bpy=bpy, verify_lighting=MagicMock()),
                patch.object(sys, "path", sys.path.copy()),
                patch.object(showcase_render, "studio", return_value=scene),
                patch.object(showcase_render, "framing", return_value=((0, 0), 1)),
            ):
                showcase_render.render(root, side=64)
            images = root / "images"
            (images / "module.png").write_bytes((images / "source.png").read_bytes())
            with self.assertRaisesRegex(ValueError, "Stale module"):
                review(root)

    def test_pinned_region_requires_exact_source(self):
        with tempfile.TemporaryDirectory(dir=".") as name:
            root = Path(name)
            source = root / "case-source.png"
            Image.new("RGBA", (64, 64), "white").save(source)
            module = root / "case-module.png"
            module.write_bytes(source.read_bytes())
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            Image.new("RGBA", (64, 64), "black").save(root / "fresh.png")
            fresh = root / "fresh.png"
            spec = {"xywh": [0, 0, 8, 8], "min_iou": 0.95, "max_color": 0.06}
            policy = {"case": {"source_png": digest, "regions": {"plate": spec}}}
            case = {
                "id": "case",
                "pitch": 0,
                "yaw": 0,
                "source": {
                    "sha256": "src", "image": fresh.name,
                    "png_sha256": hashlib.sha256(fresh.read_bytes()).hexdigest(),
                },
                "module": {"sha256": "module", "image": module.name, "png_sha256": digest},
            }
            (root / "data.json").write_text(json.dumps({"cases": [case], "render": {}}))
            with self.assertRaises(ValueError):
                review(root, policy)
            self.assertTrue(review(root, policy, root)["regions_passed"])
            changed = Image.new("RGBA", (64, 64), "white")
            changed.paste("black", (0, 0, 8, 8))
            changed.save(module)
            with self.assertRaisesRegex(ValueError, "Stale module"):
                review(root, policy, root)
            case["module"]["png_sha256"] = hashlib.sha256(module.read_bytes()).hexdigest()
            (root / "data.json").write_text(json.dumps({"cases": [case], "render": {}}))
            mismatch = review(root, policy, root)
            self.assertFalse(mismatch["regions_passed"])
            plate = mismatch["cases"]["case"]["regions"]["plate"]
            self.assertFalse(plate["passed"])
            self.assertEqual(plate["failed_checks"], ["color"])
            fresh.write_bytes(source.read_bytes())
            with self.assertRaisesRegex(ValueError, "Stale source"):
                review(root, policy, root)
            Image.new("RGBA", (64, 64), "black").save(fresh)
            source.write_bytes((root / "fresh.png").read_bytes())
            with self.assertRaises(ValueError):
                review(root, policy, root)
            with self.assertRaises(ValueError):
                review(root, None, root)

    def test_pin_cannot_hide_a_bad_source_render(self):
        with tempfile.TemporaryDirectory(dir=".") as name:
            root = Path(name)
            pin = root / "case-source.png"
            Image.new("RGBA", (64, 64), "white").save(pin)
            case = {
                "id": "case", "pitch": 0, "yaw": 0,
                "source": {"image": "fresh.png", "sha256": "src"},
                "module": {"image": pin.name, "sha256": "module"},
            }
            spec = {"xywh": [0, 0, 8, 8], "min_iou": 0.95, "max_color": 0.06}
            policy = {
                "case": {
                    "source_png": hashlib.sha256(pin.read_bytes()).hexdigest(),
                    "regions": {"plate": spec},
                }
            }
            fresh = root / "fresh.png"
            fresh.write_bytes(pin.read_bytes())
            digest = policy["case"]["source_png"]
            case["module"]["png_sha256"] = digest
            case["source"]["png_sha256"] = digest

            def save_manifest():
                (root / "data.json").write_text(json.dumps({"cases": [case], "render": {}}))

            for label in ("source", "module"):
                del case[label]["png_sha256"]
                save_manifest()
                with self.assertRaisesRegex(ValueError, f"Missing {label} PNG"):
                    review(root, policy, root)
                case[label]["png_sha256"] = digest
            save_manifest()
            self.assertTrue(review(root, policy, root)["regions_passed"])
            for reason, frame in (
                ("Invalid source PNG", None),
                ("Empty source render", Image.new("RGBA", (64, 64))),
                ("Source render size mismatch", Image.new("RGBA", (64, 65), "white")),
            ):
                with self.subTest(reason=reason):
                    if frame is None:
                        fresh.write_bytes(b"invalid")
                    else:
                        frame.save(fresh)
                    case["source"]["png_sha256"] = hashlib.sha256(fresh.read_bytes()).hexdigest()
                    save_manifest()
                    with self.assertRaisesRegex(ValueError, reason):
                        review(root, policy, root)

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
