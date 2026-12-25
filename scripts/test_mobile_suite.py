"""Audit mobile reports and exercise negative controls without a compiler or downloads."""

import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mobile_suite as suite


class MobileTests(unittest.TestCase):
    def test_limit_verifies_selected_assets_and_rejects_changes(self):
        manifest = suite.MANIFEST.read_bytes()
        first = json.loads(manifest)["models"][0]
        with tempfile.TemporaryDirectory(dir=suite.ROOT) as folder:
            root = Path(folder)
            catalog = root / "sources.json"
            catalog.write_bytes(manifest)
            output = root / "report.json"
            argv = [
                "mobile_suite",
                __file__,
                str(output),
                "--compile-only",
                "--limit",
                "1",
            ]

            def change_manifest(args, models, workspace):
                self.assertEqual(models, [first])
                catalog.write_bytes(manifest + b" ")
                return {tier: {} for tier in suite.POLICIES}

            with (
                patch.object(suite, "MANIFEST", catalog),
                patch.object(suite, "SCRATCH", root),
                patch.object(suite.sys, "argv", argv),
                patch.object(suite.mobile_assets, "verify_family") as verify,
                patch.object(suite, "run", change_manifest),
                self.assertRaisesRegex(ValueError, "manifest changed"),
            ):
                suite.main()
            self.assertFalse(output.exists())
            self.assertEqual(verify.call_count, 2)
            for family, source, rows, fetch in (c.args for c in verify.call_args_list):
                self.assertEqual(family, first["family"])
                self.assertEqual(rows, [first])
                self.assertTrue(source["files"])
                self.assertFalse(fetch)

    def test_filtered_catalog_still_rejects_duplicate_ids(self):
        manifest = json.loads(suite.MANIFEST.read_bytes())
        manifest["models"][-1]["id"] = manifest["models"][-2]["id"]
        with self.assertRaisesRegex(ValueError, "Duplicate model id"):
            suite.mobile_assets.catalog(manifest)

    def test_filtered_catalog_checks_unselected_kit_metadata(self):
        manifest = json.loads(suite.MANIFEST.read_bytes())
        model = manifest["models"][-1]
        source = manifest["sources"][model["family"]]
        for row, key, value, error in (
            (source, "url", "invalid", "Invalid source"),
            (source, "files", source["files"][1:], "supporting files"),
            (model, "path", "misplaced.glb", "Unexpected asset path"),
            (model, "sha256", "incomplete", "Invalid SHA-256"),
        ):
            with (
                self.subTest(key=key),
                patch.dict(row, {key: value}),
                self.assertRaisesRegex(ValueError, error),
            ):
                suite.mobile_assets.catalog(manifest)

    def test_ready_worker_transport(self):
        # A measured refusal has process exit 0 and request exit 1.
        child = """
import json
assert json.loads(input()) == {"capabilities": True}
print('{"exit":0}', flush=True)
request = json.loads(input())
print(json.dumps({"exit": 1, "result": request}), flush=True)
"""
        launch = subprocess.Popen

        def measure(extra=""):
            def worker(cmd, **kwargs):
                self.assertEqual(cmd, ["brc", "--worker"])
                return launch([sys.executable, "-c", child + extra], **kwargs)

            with patch("subprocess.Popen", worker):
                return suite.invoke_ready(
                    "brc", suite.ROOT, {"fit": {"input": "a.glb"}}
                )

        code, result, sample = measure()
        self.assertEqual(code, 1)
        self.assertEqual(result["fit"]["input"], "a.glb")
        self.assertGreater(sample["reply_bytes"], 0)
        self.assertGreater(sample["peak_bytes"], 0)
        self.assertGreaterEqual(sample["wall_ms"], 0)
        with self.assertRaisesRegex(ValueError, "unexpected worker output"):
            measure("print('duplicate')")
        with self.assertRaises(ValueError):
            measure("raise SystemExit(2)")

    def test_packet_accounting(self):
        with tempfile.TemporaryDirectory(dir=suite.ROOT) as folder:
            module = Path(folder) / "Scene.rbxmx"
            packet = {
                "parts": [{"levels": [[0, 1, 2] * n]} for n in (1, 16000, 16001)],
                "maps": {
                    "ColorMap": {"size": 1, "rgba": base64.b64encode(bytes(4)).decode()}
                },
            }

            def write():
                raw = json.dumps(packet)
                chunks = [raw[:918], raw[918:]]
                module.write_text(
                    "<root>"
                    + "".join(
                        f'<string name="Value">{chunk}</string>' for chunk in chunks
                    )
                    + "</root>",
                    encoding="utf-8",
                )
                return raw.encode()

            raw = write()
            costs, key = suite.packet_cost(module)
            self.assertEqual(
                costs,
                {
                    "triangles": 32002,
                    "mesh_parts": 4,
                    "packet_bytes": len(raw),
                    "texture_rgba_bytes": 4,
                },
            )
            self.assertEqual(key, hashlib.sha256(raw).hexdigest())
            packet["maps"]["ColorMap"]["size"] = 2
            write()
            with self.assertRaisesRegex(ValueError, "bad map size"):
                suite.packet_cost(module)

    def test_missing_and_failed_views(self):
        rows = {"sample": {}}
        score = {
            "id": "sample",
            "ious": [1] * 4,
            "directions": [[1, 0, 0]] * 5,
            "passed": True,
        }
        with self.assertRaisesRegex(ValueError, "invalid silhouette"):
            suite.apply_views(rows, [score])
        score["ious"].append(0.94999)
        with self.assertRaisesRegex(ValueError, "gate mismatch"):
            suite.apply_views(rows, [score])
        score["passed"] = False
        suite.apply_views(rows, [score])
        self.assertEqual(rows["sample"]["status"], "silhouette")
        score.update(error="packet digest mismatch", ious=[])
        suite.apply_views(rows, [score])
        self.assertEqual(rows["sample"]["status"], "invalid")

    def test_recorded_matrix(self):
        self.check_matrix("mobile-matrix-windows")
        self.check_matrix("mobile-v3-windows")

    def check_matrix(self, name):
        report = json.loads(
            (suite.ROOT / f"docs/measurements/{name}.json").read_bytes()
        )
        models = json.loads(suite.MANIFEST.read_bytes())["models"]
        self.assertEqual(report["manifest_sha256"], suite.sha(suite.MANIFEST))
        self.assertEqual(
            report["views_sha256"], suite.sha(suite.ROOT / "scripts/mobile_views.py")
        )
        self.assertEqual(report["policies"], suite.POLICIES)
        self.assertEqual(report["coverage"], "compiler-and-blender-geometry")
        self.assertEqual(report["models"], len(models))
        self.assertGreaterEqual(len({m["sha256"] for m in models}), 200)
        rows = report["rows"]
        self.assertEqual(
            set(rows), {f"{m['id']}/{tier}" for m in models for tier in suite.POLICIES}
        )
        self.assertEqual(report["summary"], suite.summarize(rows))
        if name == "mobile-v3-windows":
            packs = report["packs"]
            self.assertEqual(report["trials"], 1)
            self.assertCountEqual([k for p in packs for k in p["keys"]], rows.keys())
            self.assertTrue(
                all(0 < len(p["keys"]) <= report["pack_size"] for p in packs)
            )
            self.assertEqual(
                report["pack_totals"],
                {
                    "wall_ms": sum(p["wall_ms"] for p in packs),
                    "peak_bytes": max(p["peak_bytes"] for p in packs),
                },
            )
        for key, row in rows.items():
            with self.subTest(case=key):
                self.assertEqual(row["status"], "passed")
                if name == "mobile-matrix-windows":
                    self.assertEqual(len(row["samples"]), report["trials"])
                else:
                    self.assertTrue(0 <= row["coverage"]["iou"] <= 1)
                    self.assertTrue(0 <= row["coverage"]["color"] <= 1)
                self.assertTrue(0.95 <= row["iou"] <= 1 and 0 <= row["color"] <= 0.06)
                self.assertEqual(len(row["views"]), 5)
                self.assertEqual(len({tuple(d) for d in row["directions"]}), 5)
                self.assertTrue(all(0.95 <= v <= 1 for v in row["views"]))
                limits = suite.POLICIES[key.rsplit("/", 1)[1]]
                actual = row["actual"]
                for metric, limit in (
                    ("mesh_parts", "parts"),
                    ("texture_rgba_bytes", "texture_bytes"),
                    ("triangles", "triangles"),
                    ("packet_bytes", "packet_bytes"),
                ):
                    self.assertTrue(0 < actual[metric] <= limits[limit])

    def test_pack_matrix(self):
        report = json.loads(
            (suite.ROOT / "docs/measurements/pack-windows.json").read_bytes()
        )
        families = report["families"]
        catalog = json.loads(suite.MANIFEST.read_bytes())
        self.assertEqual(set(catalog["sources"]), set(families))
        for key, value in report["total"].items():
            self.assertEqual(sum(f[key] for f in families.values()), value)
        for family, row in families.items():
            count = sum(m["family"] == family for m in catalog["models"])
            self.assertEqual(row["sources"], count)
            self.assertEqual(row["placements"], 3 * count)
            self.assertTrue(0 < row["far"] <= row["near"])
            self.assertTrue(0 < row["shared_rgba"] <= row["distinct_input_rgba"])
            self.assertRegex(row["packet_sha256"], r"^[0-9a-f]{64}$")
            for key, limit in (
                ("near", "triangles"),
                ("shared_rgba", "texture_bytes"),
                ("parts", "parts"),
                ("packet_bytes", "packet_bytes"),
            ):
                self.assertTrue(0 < row[key] <= report["budget"][limit])

    def test_recorded_comparison(self):
        report = json.loads(
            (
                suite.ROOT / "docs/measurements/mobile-comparison-windows.json"
            ).read_bytes()
        )
        self.assertEqual(
            report["views_sha256"], suite.sha(suite.ROOT / "scripts/mobile_views.py")
        )
        self.assertEqual(len(report["results"]), 12)
        for key, row in report["results"].items():
            self.assertEqual(row["status"], "ok")
            self.assertEqual(len(row["samples"]), report["trials"])
            self.assertTrue(row["geometry_passed"])
            evidence = row["evidence"]
            self.assertTrue(0 < evidence["module_triangles"] <= 3000)
            if not key.endswith("_brc"):
                self.assertEqual(
                    evidence["glb_triangles"], evidence["module_triangles"]
                )
            views = row["silhouettes"]
            self.assertEqual(views["id"], key)
            self.assertEqual(len(views["ious"]), 5)
            self.assertTrue(all(0.95 <= v <= 1 for v in views["ious"]))


if __name__ == "__main__":
    unittest.main()
