"""Exercise production evidence checks without a compiler, Blender or Studio."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import edge_client
import production_blend as blend
import production_client as client
import production_diagnostic as diagnostic
import production_suite as suite


class Evidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.limits = suite.resource_limits(suite.POLICIES["standard"])

    def test_refusals(self):
        over = dict(
            self.limits, mesh_parts=25, texture_rgba_bytes=None, packet_bytes=None
        )
        budget = {"actual": over, "metrics": None, "violations": ["mesh_parts"]}
        visual = {
            "actual": self.limits,
            "metrics": {"iou": 0.94, "color": 0},
            "violations": [],
        }
        result = {"resource_passed": True, "limits": self.limits}
        row = {"misses": [budget, visual]}
        suite.refusal(row, result)
        self.assertEqual(row["status"], "visual")
        for bad in (
            dict(budget, metrics=visual["metrics"]),
            dict(budget, violations=["triangles"]),
            dict(budget, actual=self.limits),
            dict(visual, actual=over),
        ):
            with self.assertRaises(ValueError):
                suite.refusal({"misses": [visual, bad]}, result)

    def test_diagnostic_requires_real_budget_misses(self):
        model = {"id": "test", "triangles": 10, "path": "test.glb"}
        result = {
            "input": str(suite.ROOT / model["path"]),
            "selected": None,
            "resource_passed": False,
            "limits": self.limits,
        }
        reply = (1, {"fits": [{"exit": 1, "result": result}]}, {})
        with (
            patch.object(diagnostic, "load", return_value=({}, [model])),
            patch.object(diagnostic, "invoke", return_value=reply),
        ):
            for i, attempts in enumerate(
                ([], [{"violations": []}], [{"violations": ["atlas_too_small"]}])
            ):
                result["candidates"] = attempts
                folder = self.work / str(i)
                folder.mkdir()
                if i < 2:
                    with self.assertRaises(ValueError):
                        diagnostic.inspect(Path(__file__), None, folder, lit=True)
                else:
                    report = diagnostic.inspect(Path(__file__), None, folder, lit=True)
                    self.assertEqual(diagnostic.failures(report), {"test": ["budget"]})
                    self.assertIsNone(report["cycles_blender_sha256"])

    def test_independent_imports_must_agree(self):
        job = {
            "id": "test",
            "source": "test.glb",
            "source_sha256": "a",
            "module_sha256": "b",
            "packet_sha256": "c",
        }
        row = {"source_triangles": 10, "actual": {"triangles": 3}}
        shape = dict(
            job,
            source_triangles=10,
            module_triangles=3,
            directions=[(1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 1), (-2, 1, 1)],
            ious=[1] * 5,
            passed=True,
        )
        color = dict(
            shape,
            source_triangles=9,
            scope="opaque_base_color",
            colors=[0] * 5,
            flags=[],
        )
        with (
            patch.object(suite, "verify_views", side_effect=[[shape], [color]]),
            patch.object(blend, "distinct_faces", return_value=9),
            self.assertRaisesRegex(ValueError, "between imports"),
        ):
            suite.verify_geometry(None, self.work, [job], {"test": row}, colors=True)

    def test_changed_report_stops_build(self):
        report = self.work / "report.json"
        exe = Path(__file__)
        data = json.loads(
            (
                suite.ROOT / "docs/measurements/production-v4-coverage-windows.json"
            ).read_bytes()
        )
        data["binary_sha256"] = suite.sha(exe)
        report.write_text(json.dumps(data))
        name, row = next(
            (k.split("/")[0], v)
            for k, v in data["rows"].items()
            if k.endswith("/standard") and v["status"] == "passed"
        )

        def replay(model, tiers, work, dest, *args):
            (dest / "standard.rbxmx").touch()
            report.write_bytes(report.read_bytes() + b"\n")
            return {"standard": dict(row, status="compiled")}

        with (
            patch.object(client, "SCRATCH", self.work),
            patch.object(
                client,
                "load",
                return_value=(data["manifests"], [{"id": name, "path": "test.glb"}]),
            ),
            patch.object(client, "invoke", return_value=(0, {"fits": []}, {})),
            patch.object(client, "verify_pack", side_effect=replay),
            patch.object(client, "build") as build,
            self.assertRaisesRegex(ValueError, "report changed"),
        ):
            client.prepare(exe, report, self.work / "probe", [name], "standard")
        build.assert_not_called()

    def test_edge_mesh_count_types_and_storage(self):
        data = json.loads(
            (suite.ROOT / "docs/measurements/edge-play-windows.json").read_bytes()
        )
        probe = data["probe"]
        trial = next(
            t for t in data["trials"]["iphone_17_pro"] if t["result"]["meshes"] == 1
        )
        rows = {trial["scene"]: {"actual": {"mesh_parts": 1}, "status": "passed"}}

        def score():
            for preset in data["trials"]:
                capture = {
                    "preset": preset,
                    "place_sha256": probe["place_sha256"],
                    "trials": [trial],
                }
                (self.work / (preset + ".json")).write_text(json.dumps(capture))
            with patch.object(edge_client, "checked_probe", return_value=(rows, probe)):
                return edge_client.score(self.work, self.work)["studio_runtime_passed"]

        for bad in ({"meshes": True}, {"opaqueMeshes": True}, {"opaqueMeshes": 2}):
            with (
                patch.dict(trial["result"], bad),
                self.assertRaisesRegex(ValueError, "mesh counts"),
            ):
                score()
        trial["result"]["opaqueMeshes"] = 0
        self.assertFalse(score())

    def test_changed_blender_invalidates_diagnostic(self):
        blender = self.work / "blender.exe"
        blender.touch()
        model = {"id": "test", "triangles": 1, "path": "test.glb", "sha256": "abc"}
        manifest = {
            "studio_key": "model/1-xyz",
            "source_sha256": "abc",
            "resources": {"actual": self.limits},
        }
        result = {
            "input": str(suite.ROOT / model["path"]),
            "selected": {"actual": self.limits, "module": "Scene.rbxmx"},
        }

        def invoke(exe, folder, requests, timeout):
            (folder / "Scene.rbxmx").touch()
            (folder / "manifest.json").write_text(json.dumps(manifest))
            return 0, {"fits": [{"exit": 0, "result": result}]}, {}

        with (
            patch.object(diagnostic, "load", return_value=({}, [model])),
            patch.object(diagnostic, "invoke", side_effect=invoke),
            patch.object(diagnostic, "packet_cost", return_value=(self.limits, "xyz")),
            patch.object(
                diagnostic,
                "verify_geometry",
                side_effect=lambda *a, **kw: blender.write_bytes(b"changed"),
            ),
            self.assertRaisesRegex(ValueError, "Blender changed"),
        ):
            diagnostic.inspect(Path(__file__), str(blender), self.work)

    def test_blender_sampling_and_deadline(self):
        psutil = MagicMock(NoSuchProcess=ProcessLookupError)
        proc = psutil.Popen.return_value.__enter__.return_value
        proc.memory_info.return_value.rss = 10
        proc.returncode = 0
        child, gone = Mock(), Mock()
        child.memory_info.return_value.rss = 20
        child.exe.return_value = sys.executable
        gone.memory_info.side_effect = ProcessLookupError
        proc.children.return_value = [child, gone]

        def launch(*args, stdout, **kwargs):
            stdout.write(b'{"exit":0}')
            proc.poll.side_effect = [None, 0]
            return psutil.Popen.return_value

        psutil.Popen.side_effect = launch
        with (
            patch.dict(sys.modules, psutil=psutil),
            patch.dict(os.environ, BLENDER=sys.executable),
        ):
            _, sample = blend.measure("compiler", self.work, {})
            self.assertEqual(sample["peak_bytes"], 30)
            child.exe.return_value = __file__
            with self.assertRaisesRegex(ValueError, "missed Blender"):
                blend.measure("compiler", self.work, {})
            with self.assertRaises(subprocess.TimeoutExpired):
                blend.measure("compiler", self.work, {}, timeout=0)
            proc.kill.assert_called_once()
            child.kill.assert_called_once()
            psutil.wait_procs.assert_called_once()


if __name__ == "__main__":
    unittest.main()
