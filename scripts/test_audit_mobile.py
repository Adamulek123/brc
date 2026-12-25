"""Offline negative controls for mobile fit, view and benchmark evidence."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mobile_assets
import mobile_suite as suite


class MobileEvidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def test_duplicate_support_before_acquisition(self):
        files = [{"member": name} for name in ("License.txt", "Textures/colormap.png")]
        source = {
            "url": "https://kenney.nl/assets/kit",
            "prefix": "",
            "files": files * 2,
        }
        for fetch in (False, True):
            with self.assertRaisesRegex(ValueError, "supporting files"):
                mobile_assets.verify_family("kit", source, [], fetch)

    def test_ordered_packet_and_coverage_control(self):
        def chunk(name, value, children=""):
            return (
                f'<Item class="StringValue"><Properties><string name="Name">{name}</string>'
                f'<string name="Value">{value}</string></Properties>{children}</Item>'
            )

        module = self.work / "Scene.rbxmx"

        def write(size=1, number="1", prefix="model/1-"):
            raw = json.dumps(
                {
                    "parts": [{"levels": [[0, 1, 2]]}],
                    "maps": {"m": {"size": size, "rgba": "AAAAAA=="}},
                }
            )
            key = prefix + hashlib.sha256(raw.encode()).hexdigest()
            rest = chunk("2", raw[25:]) + chunk(number, raw[10:25])
            module.write_text(
                '<roblox><Item class="ModuleScript">'
                + chunk(key, raw[:10], rest)
                + "</Item></roblox>",
                encoding="utf-8",
            )

        for change in ({"size": True}, {"size": 1.0}, {"number": "2"}, {"prefix": ""}):
            write(**change)
            with self.assertRaises(ValueError):
                suite.packet_cost(module)
        write()
        actual, digest = suite.packet_cost(module)
        model = {"path": "sample.glb", "sha256": "test"}
        metrics = {"iou": 0.98, "color": 0.02}
        selected = {
            "module": module.name,
            "actual": actual,
            "metrics": metrics,
            "visual_passed": True,
            "violations": [],
            "atlas_size": 32,
            "issue_counts": {},
        }
        result = {
            "input": str(suite.ROOT / model["path"]),
            "limits": actual,
            "selected": selected,
            "control": {
                "source_triangles": 1,
                "texture_rgba_bytes": 4,
                "rgb_sha256": "test",
            },
            "candidates": [],
            "gate_passed": True,
            "resource_passed": True,
            "visual": "coverage_control",
        }
        limits = {
            "triangles": 1,
            "parts": 1,
            "texture_bytes": 4,
            "packet_bytes": actual["packet_bytes"],
        }

        def verify(coverage, prefix="model/1-"):
            selected["coverage"] = coverage
            manifest = {
                "studio_key": prefix + digest,
                "source_sha256": model["sha256"],
                "resources": {"actual": actual},
                "gate_passed": True,
                "comparison": {
                    "method": result["visual"],
                    "metrics": metrics,
                    "coverage": coverage,
                },
            }
            (self.work / "manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )
            return suite.verify_fit(
                model, "standard", self.work, module, 0, result, limits=limits
            )

        good = dict(metrics, union_samples=100)
        self.assertEqual(verify(good)["status"], "compiled")
        with self.assertRaisesRegex(ValueError, "packet hash"):
            verify(good, "")
        for coverage in (None, dict(good, iou=0.5), dict(good, color=0.5)):
            with self.assertRaisesRegex(ValueError, "coverage"):
                verify(coverage)
        result["visual"] = "compiler_control"
        self.assertEqual(verify(dict(good, color=0.5))["status"], "compiled")
        result.update(selected=None, gate_passed=False)
        with self.assertRaisesRegex(ValueError, "limits"):
            suite.verify_fit(model, "standard", self.work, module, 1, result)
        result.update(visual="coverage_control", candidates=[{"metrics": metrics}])
        with self.assertRaisesRegex(ValueError, "coverage"):
            suite.verify_fit(
                model, "standard", self.work, module, 1, result, limits=limits
            )

    def test_view_slots_and_scores(self):
        directions = [[1, -2, 3], [0, 1, 0], [0, 0, 1], [1, 1, 1], [-2, 1, 1]]
        score = {"directions": directions, "ious": [0.95] * 5, "passed": True}
        self.assertTrue(suite.silhouette_passed(score))
        for change in (
            {"directions": directions[:1] * 5},
            {"directions": directions[::-1]},
            {"ious": [True] * 5},
            {"ious": [1.01] * 5},
            {"passed": 1},
        ):
            with self.assertRaises(ValueError):
                suite.silhouette_passed(score | change)

    def test_changed_evidence_blocks_report(self):
        manifest = self.work / "sources.json"
        blender = self.work / "blender.exe"
        output = self.work / "report.json"
        argv = ["suite", sys.executable, str(output)]
        for target in (manifest, blender):
            manifest.write_bytes(b'{"models":[{}]}')
            blender.write_bytes(b"before")

            def run(*args, target=target):
                target.write_bytes(b'{"models":[{"id":"changed"}]}')
                return {tier: {} for tier in suite.POLICIES}

            with (
                patch.object(suite, "MANIFEST", manifest),
                patch.object(suite, "SCRATCH", self.work),
                patch.object(suite, "run", run),
                patch("subprocess.run"),
                patch("shutil.which", return_value=str(blender)),
                patch.object(sys, "argv", argv),
                self.assertRaisesRegex(ValueError, "changed"),
            ):
                suite.main()
            self.assertFalse(output.exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows comparison")
    def test_compare_inputs_and_blender_path(self):
        import mobile_compare as compare

        with (
            patch.dict(os.environ, BLENDER=""),
            patch("shutil.which", return_value=sys.executable),
        ):
            self.assertEqual(compare.resolve_blender(), Path(sys.executable).resolve())
        manifest = self.work / "assets/library/sources.json"
        manifest.parent.mkdir(parents=True)
        for names in ([], ["BoomBox"] * 4):
            models = {i: {"name": name} for i, name in enumerate(names)}
            manifest.write_text(json.dumps({"models": models}), encoding="utf-8")
            with (
                patch.object(compare, "ROOT", self.work),
                patch.object(compare, "OUT", self.work),
                patch.object(compare, "install_pack"),
                patch.object(sys, "argv", ["compare"]),
                self.assertRaisesRegex(ValueError, "four distinct"),
            ):
                compare.main()


if __name__ == "__main__":
    unittest.main()
