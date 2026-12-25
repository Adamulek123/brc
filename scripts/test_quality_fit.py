"""Offline tests for quality_fit.py. Run with python scripts/test_quality_fit.py."""

import io
import json
import runpy
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import check_visual_release as release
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
            for pitch, yaw, scale in sorted(fit.VIEWS)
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

        def trial(key, data):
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
            result = compare(job, work, shared=shared)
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
                "id": key,
                "module": str(path),
                "source_sha256": model["sha256"],
                "module_sha256": fit.sha(path),
            }

        def views(blender, workspace, jobs, rows, colors):
            self.assertTrue(colors)
            self.assertEqual(len(jobs), len(scores))
            for row in rows.values():
                geometry(row)

        def render(args, **kwargs):
            self.assertIn("--straight-alpha", args)
            self.assertIn("--share-quality-renders", args)
            for key, score in scores.items():
                light = lighting(score)
                if key != "standard":
                    light["renders_from"] = {"source": "standard"}
                    if bad_reuse:
                        light["renders_from"]["module"] = "standard"
                (self.work / key / "lighting.json").write_text(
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

    def test_select_lowest_error_and_stable_tie(self):
        result = self.trial(0, {"standard": 0.06, "adaptive": 0.03})
        self.assertEqual(result["selected"]["strategy"], "adaptive")
        self.assertEqual(
            fit.sha(Path(result["selected"]["module"])),
            result["selected"]["module_sha256"],
        )
        rows = json.loads((self.work / "report.json").read_bytes())["rows"]
        rows["standard"] = rows["adaptive"]
        self.assertEqual(fit.choose(rows), "standard")
        self.invoke(2)  # Existing evidence cannot be replaced

    def test_no_pass_preserves_every_miss(self):
        result = self.trial(1, {"standard": 0.061, "adaptive": 0.2})
        self.assertEqual(
            [r["status"] for r in result["rows"].values()], ["lighting"] * 2
        )
        rows = json.loads((self.work / "report.json").read_bytes())["rows"]
        for row in rows.values():
            self.assertEqual(len(row["cycles"]["views"]), 6)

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
    def test_incomplete_or_false_pass(self):
        def original():
            return json.loads(release.PIN.read_bytes())

        with redirect_stdout(io.StringIO()):
            release.check(original())
            for mutate in (
                lambda d: d["verified"].clear(),
                lambda d: d["standard_retry"].clear(),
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
                    release.check(report)


if __name__ == "__main__":
    unittest.main()
