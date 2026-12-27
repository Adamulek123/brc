"""Audit mobile reports and exercise negative controls without a compiler or downloads."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bench_fit_batch
import mobile_assets
import mobile_suite as suite


def write_packet(module, counts=(1,), size=1, numbers=("2", "1"), prefix="model/1-", digest=None):
    def chunk(name, value, children=""):
        return (
            f'<Item class="StringValue"><Properties><string name="Name">{name}</string>'
            f'<string name="Value">{value}</string></Properties>{children}</Item>'
        )

    raw = json.dumps({
        "parts": [{"levels": [[0, 1, 2] * n]} for n in counts],
        "maps": {"ColorMap": {"size": size, "rgba": "AAAAAA=="}},
    })
    key = prefix + (digest or hashlib.sha256(raw.encode()).hexdigest())
    # Store chunks in reverse order to exercise reconstruction by number.
    rest = "".join(chunk(n, value) for n, value in zip(numbers, (raw[25:], raw[10:25])))
    module.write_text(
        '<roblox><Item class="ModuleScript">' + chunk(key, raw[:10], rest) + "</Item></roblox>",
        encoding="utf-8",
    )
    return raw.encode()


class MobileTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(dir=suite.ROOT)))

    def test_limit_verifies_selected_assets_and_rejects_changes(self):
        manifest = suite.MANIFEST.read_bytes()
        first = json.loads(manifest)["models"][0]
        root = self.work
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
if json.loads(input()) != {"capabilities": True}:
    raise SystemExit("Expected capabilities request")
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
        module = self.work / "Scene.rbxmx"
        raw = write_packet(module, counts=(1, 16000, 16001))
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
        for change, reason in (
            ({"numbers": ("2",)}, "missing or duplicate packet chunk"),
            ({"numbers": ("2", "2")}, "missing or duplicate packet chunk"),
            ({"digest": "0" * 64}, "packet digest mismatch"),
            ({"prefix": ""}, "packet digest mismatch"),
            ({"size": 2}, "bad map size"),
            ({"size": True}, "bad map dimensions"),
            ({"size": 1.0}, "bad map dimensions"),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, reason):
                write_packet(module, **change)
                suite.packet_cost(module)

    def test_missing_and_failed_views(self):
        rows = {"sample": {}}
        score = {
            "id": "sample",
            "ious": [1] * 4,
            "directions": [[1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 1], [-2, 1, 1]],
            "passed": True,
        }
        with self.assertRaisesRegex(ValueError, "invalid silhouette"):
            suite.apply_views(rows, [score])
        score["ious"].append(0.94999)
        with self.assertRaisesRegex(ValueError, "invalid silhouette"):
            suite.apply_views(rows, [dict(score, directions=[[1, 0, 0]] * 5)])
        with self.assertRaisesRegex(ValueError, "gate mismatch"):
            suite.apply_views(rows, [score])
        score["passed"] = False
        suite.apply_views(rows, [score])
        self.assertEqual(rows["sample"]["status"], "silhouette")
        score.update(error="packet digest mismatch", ious=[])
        suite.apply_views(rows, [score])
        self.assertEqual(rows["sample"]["status"], "invalid")

    def check_views(self, values, directions):
        self.assertEqual(len(values), 5)
        self.assertEqual(len(directions), len(values))
        self.assertEqual(len({tuple(d) for d in directions}), 5)
        for value, direction, slot in zip(values, directions, suite.VIEW_SLOTS, strict=True):
            self.assertTrue(all(type(x) is int for x in direction))
            self.assertIn(tuple(direction), slot)
            self.assertIn(type(value), (float, int))
            self.assertTrue(0.95 <= value <= 1)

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
        self.assertGreater(report["trials"], 0)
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
                    samples = row["coverage"]["union_samples"]
                    self.assertIs(type(samples), int)
                    self.assertTrue(0 < samples <= 4 * 256**2)
                    for metric in ("iou", "color"):
                        self.assertIn(type(row["coverage"][metric]), (float, int))
                        self.assertTrue(0 <= row["coverage"][metric] <= 1)
                self.assertIn(type(row["iou"]), (float, int))
                self.assertIn(type(row["color"]), (float, int))
                self.assertTrue(0.95 <= row["iou"] <= 1 and 0 <= row["color"] <= 0.06)
                self.check_views(row["views"], row["directions"])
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
        self.assertEqual(
            report["budget"],
            {
                "triangles": 150_000,
                "texture_bytes": 4 * 1024 * 1024,
                "packet_bytes": 16 * 1024 * 1024,
                "parts": 512,
            },
        )
        fields = (
            "sources", "placements", "near", "far", "parts", "packet_bytes",
            "distinct_input_rgba", "shared_rgba",
        )
        self.assertEqual(
            report["total"],
            {k: sum(f[k] for f in families.values()) for k in fields},
        )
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
        self.assertEqual(report["target"], 3000)
        self.assertGreater(report["trials"], 0)
        catalog = json.loads((suite.ROOT / "assets/library/sources.json").read_bytes())
        expected = {
            f"{model['name']}_{method}"
            for model in catalog["models"].values()
            for method in ("brc", "blender", "gltfpack")
        }
        self.assertEqual(len(expected), 12)
        self.assertEqual(set(report["results"]), expected)
        for key, row in report["results"].items():
            self.assertEqual(row["status"], "ok")
            self.assertEqual(len(row["samples"]), report["trials"])
            self.assertIs(row["geometry_passed"], True)
            evidence = row["evidence"]
            self.assertTrue(0 < evidence["module_triangles"] <= 3000)
            self.assertIs(evidence["over_target"], False)
            if key.endswith("_brc"):
                self.assertIs(evidence.get("glb_over_target", False), False)
                self.assertEqual(evidence.get("residual_delta", 0), 0)
            else:
                self.assertIs(evidence["glb_over_target"], False)
                self.assertEqual(evidence["residual_delta"], 0)
                self.assertEqual(
                    evidence["glb_triangles"], evidence["module_triangles"]
                )
            views = row["silhouettes"]
            self.assertEqual(views["id"], key)
            self.assertIs(views["passed"], True)
            self.assertNotIn("error", views)
            self.check_views(views["ious"], views["directions"])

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

    def test_coverage_control(self):
        module = self.work / "Scene.rbxmx"
        write_packet(module)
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

    def test_refusal_evidence(self):
        model = {"path": "sample.glb"}
        metrics = {"iou": 0.94, "color": 0.01}
        result = {
            "input": str(suite.ROOT / model["path"]),
            "limits": dict(triangles=6000, mesh_parts=24, texture_rgba_bytes=1310720,
                           packet_bytes=3200000),
            "selected": None,
            "control": dict(source_triangles=10, texture_rgba_bytes=4, rgb_sha256="test"),
            "gate_passed": False,
            "resource_passed": True,
            "candidates": [],
        }

        def verify():
            return suite.verify_fit(model, "standard", self.work, None, 1, result)

        for method in ("coverage_control", "compiler_control"):
            result.update(visual=method, candidates=[])
            with self.assertRaisesRegex(ValueError, "missing refusal"):
                verify()
            candidate = dict(metrics=metrics, actual=result["limits"], violations=[])
            result["candidates"].append(candidate)
            for samples in (0, True, 4 * 256**2 + 1):
                candidate["coverage"] = dict(metrics, union_samples=samples)
                with self.assertRaisesRegex(ValueError, "coverage"):
                    verify()
            candidate["coverage"]["union_samples"] = 100
            self.assertEqual(verify()["attempts"], 1)

    def test_view_slots_and_scores(self):
        directions = [[1, -2, 3], [0, 1, 0], [0, 0, 1], [1, 1, 1], [-2, 1, 1]]
        score = {"directions": directions, "ious": [0.95] * 5, "passed": True}
        self.assertTrue(suite.silhouette_passed(score))
        for change in (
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
        argv = ["suite", sys.executable, str(output), "--limit", "1"]
        for target in (manifest, blender):
            manifest.write_bytes(suite.MANIFEST.read_bytes())
            blender.write_bytes(b"before")

            def run(*args, target=target):
                target.write_bytes(b'{"models":[{"id":"changed"}]}')
                return {tier: {} for tier in suite.POLICIES}

            with (
                patch.object(suite, "MANIFEST", manifest),
                patch.object(suite, "SCRATCH", self.work),
                patch.object(suite, "run", run),
                patch.object(mobile_assets, "verify_family"),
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


class FitBatchTests(unittest.TestCase):
    def test_trial_rejects_bad_evidence(self):
        def invoke(exe, work, jobs):
            (work / "ref").touch()
            (work / "trial").mkdir()
            comparison = {"reference": reference, "rgb_sha256": "digest"}
            (work / "trial/manifest.json").write_text(json.dumps({"comparison": comparison}))
            fit = dict(ms=1, control={"reference": "ref"}, selected=None,
                       candidates=[{"evidence": "trial"} for _ in range(count)])
            return 0, {"fits": [{"result": fit}]}, {}

        for bake, count, reference, error in (
            (True, 1, "ref", "bake_normals"),
            (False, 2, "ref", "duplicate evidence"),
            (False, 1, "wrong", "reference"),
        ):
            with (
                self.subTest(error=error),
                patch.object(bench_fit_batch, "invoke_ready", invoke),
                self.assertRaisesRegex(ValueError, error),
            ):
                bench_fit_batch.trial(None, [{"bake_normals": bake}])

    def test_mismatched_trials(self):
        args = ["bench_fit_batch", __file__, __file__, __file__, "--trials", "1"]
        sample = {"wall_ms": 1, "peak_bytes": 1}
        with (
            patch.object(sys, "argv", args),
            patch.object(bench_fit_batch, "trial", side_effect=[("a", sample), ("b", sample)]),
            self.assertRaisesRegex(ValueError, "different output"),
        ):
            bench_fit_batch.main()


if __name__ == "__main__":
    unittest.main()
