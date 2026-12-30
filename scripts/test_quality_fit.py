"""Offline tests for quality_fit.py. Run with python scripts/test_quality_fit.py."""

import io
import json
import runpy
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest.mock import MagicMock, patch

import check_visual_release as release
import edge_suite
import quality_fit as fit


def lighting(color=0.01):
    return {
        "scope": "cycles_agx_straight_alpha",
        "samples": 16,
        "passed": color <= 0.06,
        "views": [
            {
                "pitch": pitch,
                "yaw": yaw,
                "light_scale": scale,
                "iou": 0.99,
                "color": color,
                "passed": color <= 0.06,
            }
            for pitch, yaw in ((-15, 20), (35, 115), (60, 230))
            for scale in (0.25, 1.0)
        ],
    }


def geometry(row):
    row.update(
        status="passed",
        views=[0.99] * 5,
        base_color={"ious": [0.99] * 5, "colors": [0.01] * 5, "passed": True},
    )


class QualitySearch(unittest.TestCase):
    def setUp(self):
        scratch = fit.ROOT / ".local" / "quality-tests"
        scratch.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.src = self.base / "source model.glb"
        self.work = self.base / "evidence"
        self.source({})

    def source(self, doc):
        raw = json.dumps(doc).encode()
        self.src.write_bytes(
            struct.pack("<4sIII4s", b"glTF", 2, 20 + len(raw), len(raw), b"JSON") + raw
        )

    def test_share_only_matching_renders(self):
        bpy, gallery = MagicMock(), MagicMock()
        scene = MagicMock()

        def setup():
            scene.world.color = [1, 1, 1]
            return scene

        gallery.setup.side_effect = setup

        def render(**kwargs):
            Path(scene.render.filepath).write_bytes(b"png")
            return {"FINISHED"}

        bpy.ops.render.render.side_effect = render
        with (
            patch.dict(
                sys.modules,
                bpy=bpy,
                gallery_render=gallery,
                mathutils=MagicMock(),
                numpy=MagicMock(),
            ),
            patch.object(sys, "path", sys.path.copy()),
        ):
            compare = runpy.run_path(str(fit.ROOT / "scripts/verify_lighting.py"))[
                "compare"
            ]
        measure = MagicMock(return_value=(0.99, 0.01))
        shared = {}

        def trial(key, data, **options):
            work = self.base / key
            work.mkdir()
            path = work / "candidate.rbxmx"
            path.write_bytes(data)
            job = {
                "id": key,
                "source": self.src,
                "source_sha256": fit.sha(self.src),
                "module": path,
                "module_sha256": fit.sha(path),
            }
            result = compare(job, work, shared=shared, **options)
            self.assertEqual(len(list(work.glob("*.png"))), 12)
            self.assertEqual(len(result["views"]), 6)
            return result.get("renders_from", {})

        with patch.dict(
            compare.__globals__,
            geometry=lambda *a, **k: [],
            read_png=Path.read_bytes,
            measure=measure,
        ):
            self.assertEqual(trial("standard", b"one"), {})
            self.assertEqual(trial("adaptive", b"two"), {"source": "standard"})
            self.assertEqual(
                trial("baked", b"two"), {"source": "standard", "module": "adaptive"}
            )
            self.assertEqual(bpy.ops.render.render.call_count, 18)
            self.assertEqual(measure.call_count, 18)
            for key, options in (
                ("noise", {"source_repeat_seed": 1}),
                ("bounce", {"diagnostic_bounces": 2}),
                ("custom", {"angles": [(0, 0), (10, 20), (30, 40)]}),
            ):
                before = bpy.ops.render.render.call_count
                self.assertEqual(trial(key, b"two", **options), {})
                self.assertEqual(bpy.ops.render.render.call_count - before, 12)
            shared.clear()
            measure.side_effect = ValueError("invalid render")
            with self.assertRaisesRegex(ValueError, "invalid render"):
                trial("invalid", b"one")
            self.assertEqual(shared, {})
            measure.side_effect = None
            self.assertEqual(trial("retry", b"one"), {})
            job = {"source": self.src, "source_sha256": fit.sha(self.src)}
            self.src.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "source changed"):
                compare(job, self.base, shared=shared)

    def invoke(self, code, *extra):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(
                fit.main([sys.executable, str(self.src), str(self.work), *extra]), code
            )
        result = json.loads(out.getvalue())
        self.assertEqual(result["exit"], code)
        if code:
            self.assertIsNone(result["selected"])
        return result

    def trial(self, code, scores, mutate=False, bad_reuse=False):
        def compile_fit(exe, model, folder, key, limits, row):
            folder.mkdir()
            self.assertEqual(limits["triangles"], 3000)
            path = folder / "candidate.rbxmx"
            path.write_bytes(key.encode())
            row.update(
                status="compiled",
                actual={"packet_bytes": 100},
                module_sha256=fit.sha(path),
                packet_sha256="b" * 64,
            )
            return {
                "id": key, "source": model["path"], "module": str(path),
                "source_sha256": model["sha256"],
                "module_sha256": row["module_sha256"],
            }

        def views(blender, workspace, jobs, rows, colors):
            self.assertTrue(colors)
            self.assertEqual(workspace, self.work)
            self.assertCountEqual([job["id"] for job in jobs], scores)
            for job in jobs:
                geometry(rows[job["id"]])

        def render(args, **kwargs):
            self.assertIn("--straight-alpha", args)
            self.assertIn("--share-quality-renders", args)
            workspace = Path(args[args.index("--") + 1])
            self.assertEqual(workspace, self.work)
            self.assertEqual(kwargs["cwd"], workspace)
            jobs = json.loads((workspace / "lights.json").read_bytes())
            self.assertCountEqual([job["id"] for job in jobs], scores)
            for job in jobs:
                key = job["id"]
                self.assertEqual(Path(job["source"]), self.src)
                self.assertEqual(Path(job["module"]), workspace / key / "candidate.rbxmx")
                light = lighting(scores[key])
                if key != "standard":
                    light["renders_from"] = {"source": "standard"}
                    if bad_reuse:
                        light["renders_from"]["module"] = "standard"
                (workspace / key / "lighting.json").write_text(
                    json.dumps(light), encoding="utf-8"
                )
            if mutate:
                (self.work / "standard" / "candidate.rbxmx").write_bytes(b"edited")

        with (
            patch.object(fit, "compile_fit", compile_fit),
            patch.object(fit, "verify_geometry", views),
            patch.object(fit.subprocess, "run", render),
        ):
            return self.invoke(
                code,
                "--triangles",
                "3000",
                "--sha256",
                fit.sha(self.src),
                *([] if "baked" in scores else ["--no-bake-normals"]),
            )

    def test_bake_must_beat_both_other_candidates(self):
        result = self.trial(0, {"standard": 0.06, "adaptive": 0.05, "baked": 0.03})
        self.assertEqual(result["selected"]["strategy"], "baked")
        with self.assertRaises(ValueError):
            fit.choose({"standard": {}, "adaptive": {}}, True)

    def test_adaptive_beats_passing_bake(self):
        result = self.trial(0, {"standard": 0.06, "adaptive": 0.03, "baked": 0.05})
        self.assertEqual(result["selected"]["strategy"], "adaptive")

    def test_select_lowest_error_and_stable_tie(self):
        result = self.trial(0, {"standard": 0.06, "adaptive": 0.03})
        self.assertEqual(result["selected"]["strategy"], "adaptive")
        self.assertEqual(
            fit.sha(Path(result["selected"]["module"])),
            result["selected"]["module_sha256"],
        )
        report = self.work / "report.json"
        original = report.read_bytes()
        adaptive = json.loads(original)["rows"]["adaptive"]
        rows = {"adaptive": adaptive, "standard": deepcopy(adaptive)}
        self.assertEqual(fit.choose(rows), "standard")
        adaptive["actual"]["packet_bytes"] -= 1
        self.assertEqual(fit.choose(rows), "adaptive")
        with patch.object(fit, "search") as search:
            refused = self.invoke(2)
            search.assert_not_called()
        self.assertNotIn("evidence", refused)
        self.assertEqual(report.read_bytes(), original)

    def test_no_pass_preserves_every_miss(self):
        scores = {"standard": 0.061, "adaptive": 0.2}
        result = self.trial(1, scores)
        saved = json.loads((self.work / "report.json").read_bytes())
        for report in (result, saved):
            self.assertEqual(report["rows"].keys(), scores.keys())
            for row in report["rows"].values():
                self.assertEqual(row["status"], "lighting")
        for key, color in scores.items():
            views = saved["rows"][key]["cycles"]["views"]
            self.assertEqual([v["color"] for v in views], [color] * 6)

    def test_changed_module_invalidates_search(self):
        self.trial(2, {"standard": 0.01, "adaptive": 0.02}, mutate=True)

    def test_reuse_of_distinct_module_invalidates_search(self):
        result = self.trial(2, {"standard": 0.04, "adaptive": 0.01}, bad_reuse=True)
        self.assertIn("render provenance", result["error"])

    def test_invalid_source_and_limits(self):
        self.invoke(2, "--sha256", "0" * 64)
        self.invoke(2, "--triangles", "6001")
        self.source({"images": [{"uri": "external.png"}]})
        self.invoke(2)
        self.src.write_bytes(b"bad")
        self.invoke(2)
        self.assertFalse(self.work.exists())

    def test_false_verdict_and_missing_angle(self):
        row = {}
        geometry(row)
        fake = lighting()
        fake["views"][1]["light_scale"] = True
        with self.assertRaisesRegex(ValueError, "lighting view"):
            fit.score(row, fake)
        fake = lighting()
        fake["views"][1]["iou"] = 0.8
        with self.assertRaises(ValueError):
            fit.score(row, fake)
        fake["views"][1] = fake["views"][0]
        with self.assertRaises(ValueError):
            fit.score(row, fake)

    def test_budget_miss_and_color_miss(self):
        row = {}
        geometry(row)
        row["base_color"].update(passed=False, colors=[0.07] * 5)
        row["status"] = "color"
        fit.score(row, lighting())
        rows = {"standard": {"status": "budget"}, "adaptive": row}
        self.assertIsNone(fit.choose(rows))
        rows["standard"]["status"] = "invalid"
        with self.assertRaises(ValueError):
            fit.choose(rows)


class ReleaseGate(unittest.TestCase):
    def test_details_are_bound_to_the_actual_module(self):
        key = "ph-drill-press-01"
        hashes = {"source_sha256": "a" * 64, "module_sha256": "b" * 64}
        report = {"rows": {key: hashes}}
        policy = {key: {"regions": {"side-plate": {}}}}
        region = {"passed": True, "failed_checks": []}
        case = dict(hashes, regions={"side-plate": region})
        details = {"cases": {key: case}}
        self.assertTrue(release.check_details(report, details, policy))
        region["passed"] = False
        region["failed_checks"] = ["edge_f1"]
        with self.assertRaisesRegex(ValueError, "close-up regression"):
            release.check_details(report, details, policy)
        region["passed"] = True
        region["failed_checks"] = []
        case["module_sha256"] = "c" * 64
        with self.assertRaisesRegex(ValueError, "stale"):
            release.check_details(report, details, policy)

    def test_existing_lamp_miss_does_not_hide_new_failures(self):
        baseline = release.PIN.with_name("visual-details-windows.json")
        details = json.loads(baseline.read_bytes())
        report = json.loads(
            release.PIN.with_name("visual-repairs-windows.json").read_bytes()
        )
        policy = json.loads((fit.ROOT / "docs/edge/detail-regions.json").read_bytes())
        with redirect_stdout(io.StringIO()):
            key = "khronos-stainedglasslamp"
            with self.assertRaisesRegex(ValueError, "close-up regression"):
                release.check_details(report, details, policy)
            lamp = details["cases"]["khronos-stainedglasslamp"]
            for name in release.REPAIRED_DETAILS[key]:
                lamp["regions"][name].update(passed=True, failed_checks=[])
            # Even a still-failing region cannot lose a recovered metric.
            pending = lamp["regions"]["pendants"]
            pending.update(passed=False, failed_checks=["color", "iou", "edge_f1"])
            with self.assertRaisesRegex(ValueError, "close-up regression"):
                release.check_details(report, details, policy)
            pending.update(passed=False, failed_checks=["color", "iou"])
            self.assertFalse(release.check_details(report, details, policy))
            for name in ("foot-engraving", "lattice", "glass-pattern"):
                with self.subTest(region=name):
                    region = lamp["regions"][name]
                    region.update(passed=False, failed_checks=["color"])
                    with self.assertRaisesRegex(ValueError, "close-up regression"):
                        release.check_details(report, details, policy)
                    region.update(passed=True, failed_checks=[])

    def test_disclose_approximations(self):
        def candidate():
            path = release.PIN.with_name("visual-fittings-windows.json")
            return json.loads(path.read_bytes())

        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(release.check(candidate()))
            self.assertIn("automatic lighting views passed", out.getvalue())
            self.assertIn("automatic pitch=", out.getvalue())
            self.assertIn("standard pitch=", out.getvalue())
            old = release.PIN.with_name("visual-reflections-windows.json")
            with self.assertRaisesRegex(ValueError, "lost upper lamp view"):
                release.check(json.loads(old.read_bytes()))
            dim = candidate()
            side = next(
                v
                for v in dim["rows"]["khronos-carconcept"]["cycles"]["views"]
                if v["pitch"] == 35 and v["light_scale"] == 0.25
            )
            self.assertTrue(side["passed"])
            side.update(color=0.061, passed=False)
            with self.assertRaisesRegex(ValueError, "lost lighting color"):
                release.check(dim)
            for pitch in (35, 60):
                report = candidate()
                lamp = report["rows"]["khronos-stainedglasslamp"]
                view = next(
                    v
                    for v in lamp["cycles"]["views"]
                    if v["pitch"] == pitch and v["light_scale"] == 1
                )
                # The underside still fails by more. Neither the worst error
                # nor the overall model verdict changes with this regression.
                self.assertTrue(view["passed"])
                view.update(color=0.061, passed=False)
                with self.assertRaisesRegex(
                    ValueError, f"lost upper lamp view at {pitch}"
                ):
                    release.check(report)
            old = release.PIN.with_name("visual-panels-windows.json")
            with self.assertRaisesRegex(ValueError, "lost dim vase view"):
                release.check(json.loads(old.read_bytes()))
            old = release.PIN.with_name("visual-repairs-windows.json")
            with self.assertRaisesRegex(ValueError, "khronos-mosquitoinamber"):
                release.check(json.loads(old.read_bytes()))
            for key, flag in (
                ("khronos-sheencloth", "ignored_occlusion"),
                ("khronos-sheencloth", "sheen_roughness_only"),
                ("khronos-glassbrokenwindow", "reflective_cutout"),
                ("khronos-carconcept", "glossy_normal_transfer"),
                ("khronos-glassvaseflowers", "hollow_glass"),
                ("khronos-glassvaseflowers", "review_transparency"),
            ):
                report = candidate()
                report["rows"][key]["decisions"][flag] = False
                with self.assertRaisesRegex(ValueError, "disclosure"):
                    release.check(report)
            report = candidate()
            report["rows"]["khronos-sheencloth"]["decisions"]["normal_transfer"] = True
            with self.assertRaisesRegex(ValueError, "periodic normal transfer"):
                release.check(report)

    def test_surface_repairs_require_targeted_review(self):
        path = release.PIN.with_name("visual-interfaces-windows.json")
        key = "khronos-stainedglasslamp"
        for flag, review in (
            ("glazing_normals", "review_transparency"),
            ("fitting_outlines", "review_fine_detail"),
        ):
            row = json.loads(path.read_bytes())["rows"][key]
            row["issues"][flag] = 1
            with self.assertRaisesRegex(ValueError, flag):
                release.check_decisions(key, row)
            row["decisions"][flag] = True
            row["decisions"][review] = False
            with self.assertRaisesRegex(ValueError, flag):
                release.check_decisions(key, row)
            row["decisions"][review] = True
            release.check_decisions(key, row)

    def test_partial_lighting_regressions(self):
        path = release.PIN.with_name("visual-reflections-windows.json")
        key = "khronos-glassvaseflowers"
        prior = json.loads(path.read_bytes())["rows"][key]
        row = json.loads(path.read_bytes())["rows"][key]
        views = row["cycles"]["views"]
        views.reverse()
        release.check_views(key, row, prior)
        recovered = next(
            v for v in views if v["pitch"] == 35 and v["light_scale"] == 0.25
        )
        self.assertTrue(recovered["passed"])
        with patch.dict(recovered, color=0.061):
            with self.assertRaisesRegex(ValueError, "lost lighting color"):
                release.check_views(key, row, prior)
        for view in views:
            view["iou"] = 0.94
        with self.assertRaisesRegex(ValueError, "lost lighting coverage"):
            release.check_views(key, row, prior)

    def test_incomplete_or_false_pass(self):
        def original():
            return json.loads(release.PIN.read_bytes())

        with redirect_stdout(io.StringIO()):
            release.check(original(), require_repairs=False)
            pinned = original()
            pinned["options"].extend(["--format", "module"])
            release.check(pinned, require_repairs=False)
            with self.assertRaisesRegex(ValueError, "lost automatic visual repairs"):
                release.check(original())
            for mutate in (
                lambda d: d["options"].extend(["--format", "auto"]),
                lambda d: d["options"].extend(["--format", "module", "--fast"]),
                lambda d: d["verified"].clear(),
                lambda d: d["standard_retry"].clear(),
                lambda d: d["rows"]["ph-drill-press-01"]["actual"].update(
                    triangles=6001
                ),
                lambda d: d["rows"]["ph-drill-press-01"].update(worst_color=0.0),
                lambda d: d["rows"]["ph-drill-press-01"]["base_color"].update(
                    passed=False
                ),
                lambda d: d["rows"]["ph-drill-press-01"]["views"].pop(),
                lambda d: d["rows"]["ph-drill-press-01"]["base_color"].update(
                    colors=[0.1] * 5
                ),
                lambda d: d["verified"].update(
                    {"khronos-stainedglasslamp": "automatic"}
                ),
            ):
                report = original()
                mutate(report)
                with self.assertRaises(ValueError):
                    release.check(report, require_repairs=False)


class ReleaseEvidence(unittest.TestCase):
    def setUp(self):
        path = release.PIN.with_name("visual-fittings-windows.json")
        self.report = json.loads(path.read_bytes())

    def test_require_camera_scope_output_hashes_and_derived_scores(self):
        key = "khronos-carconcept"
        for branch in ("rows", "standard_retry"):
            for change in (
                lambda r: r["directions"].reverse(),
                lambda r: r.update(directions=[[1, 0, 0]] * 5),
                lambda r: r["base_color"].update(scope="other"),
                lambda r: r.pop("module_sha256"),
                lambda r: r.update(packet_sha256="g" * 64),
                lambda r: r.update(worst_fraction=-1),
                lambda r: r.update(independent_only="unknown"),
            ):
                report = deepcopy(self.report)
                change(report[branch][key])
                with self.subTest(branch=branch, change=change), self.assertRaises(ValueError):
                    with redirect_stdout(io.StringIO()):
                        release.check(report)

    def test_retry_cannot_lose_a_passing_light(self):
        row = self.report["standard_retry"]["khronos-carconcept"]
        dim = next(
            v for v in row["cycles"]["views"]
            if v["pitch"] == -15 and v["light_scale"] == 0.25
        )
        self.assertTrue(dim["passed"])
        dim.update(color=0.061, passed=False)
        with (
            redirect_stdout(io.StringIO()),
            self.assertRaisesRegex(ValueError, "lost lighting color"),
        ):
            release.check(self.report)

    def test_wrong_automatic_mode(self):
        result = dict(
            adaptive=True, bake_normals=True, visual="coverage_control",
            policy=dict(source="builtin", target="roblox-mobile", profile="standard"),
        )
        edge_suite.check_strategy(result, automatic=True)
        for key in ("profile", "target", "source"):
            bad = dict(result, policy={**result["policy"], key: "wrong"})
            with self.assertRaisesRegex(ValueError, "policy"):
                edge_suite.check_strategy(bad, automatic=True)
        with self.assertRaisesRegex(ValueError, "strategy"):
            edge_suite.check_strategy(dict(result, visual="disabled"), automatic=True)


if __name__ == "__main__":
    unittest.main()
