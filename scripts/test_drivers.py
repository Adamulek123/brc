"""Offline regression checks for the test drivers."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_advanced
import test_surfaces
from mount_probe import sha
from test_worker import ask

SCRIPTS = Path(__file__).resolve().parent


class WorkerShutdown(unittest.TestCase):
    def test_surface_report_requires_clean_exit(self):
        with tempfile.TemporaryDirectory(dir=".") as temp:
            out = Path(temp).resolve() / "audit"
            args = SimpleNamespace(name=str(out), binary="brc", views=False)
            with (
                patch.object(test_surfaces, "fetch", return_value=[]),
                patch("subprocess.Popen") as popen,
            ):
                popen.return_value.__enter__.return_value.returncode = 9
                with self.assertRaisesRegex(RuntimeError, "worker exited with 9"):
                    test_surfaces.check(args)
            self.assertFalse((out / "report.json").exists())


class WorkerReplies(unittest.TestCase):
    def reply(self, body, request=None):
        worker = SimpleNamespace(stdin=io.StringIO(), stdout=io.StringIO(json.dumps(body)))
        return ask(worker, {} if request is None else request, body["exit"])

    def test_incomplete_replies(self):
        for body in (
            {"exit": 0},
            {"exit": 1},
            {"exit": 2},
            {"exit": False, "result": {}},
            {"exit": 0, "result": []},
            {"exit": 1, "result": None},
            {"exit": 0, "result": {}, "error": "failed"},
            {"exit": 1, "result": {}, "error": "failed"},
            {"exit": 2, "error": ""},
            {"exit": 2, "error": True},
            {"exit": 2, "error": "failed", "result": {}},
        ):
            with self.subTest(body=body), self.assertRaises(AssertionError):
                self.reply(body)

    def test_malformed_fit_arrays(self):
        ok = {"exit": 0, "result": {}}
        failed = {"exit": 2, "error": "failed"}
        for body in (
            {"exit": 0, "result": {}},
            {"exit": 2, "result": {"fits": "bad"}},
            {"exit": 2, "result": {"fits": []}},
            {"exit": 2, "result": {"fits": [failed, failed]}},
            {"exit": 2, "result": {"fits": [failed]}, "error": "failed"},
            {"exit": 2, "result": {"fits": [ok]}},
            {"exit": 0, "result": {"fits": [failed]}},
            {"exit": 2, "result": {"fits": [{"exit": 2}]}},
            {"exit": 2, "result": {"fits": [dict(failed, result={})]}},
        ):
            with self.subTest(body=body), self.assertRaises(AssertionError):
                self.reply(body, [{}])

    def test_completed_fits_still_have_results(self):
        miss = {"exit": 1, "result": {"gate_passed": False}}
        self.assertEqual(self.reply(miss), miss["result"])
        ok = {"exit": 0, "result": {"gate_passed": True}}
        for worst in (ok, miss, {"exit": 2, "error": "failed"}):
            result = {"fits": [worst, ok]}
            self.assertEqual(self.reply({"exit": worst["exit"], "result": result}, [{}, {}]), result)
        self.assertIsNone(self.reply({"exit": 2, "error": "invalid job"}, [{}]))
        self.assertIsNone(self.reply({"exit": 2, "error": "failed"}))


class EntryPoints(unittest.TestCase):
    def test_probe_rejects_names_before_creating_files(self):
        absolute = str(Path("outside").resolve())
        with patch.object(Path, "mkdir") as mkdir, patch("subprocess.run") as launch:
            for bad in ("../outside", absolute):
                for args in ((bad, "base"), ("probe", bad)):
                    with self.assertRaisesRegex(ValueError, "Invalid run name"):
                        test_advanced.build(*args)
            mkdir.assert_not_called()
            launch.assert_not_called()

    def test_imports_and_entry_points(self):
        names = (
            "advanced", "agent", "blend", "brcmesh", "contacts", "coverage_control",
            "direct", "fit_glb", "focus", "glb_materials", "host", "incremental",
            "kit", "light_fit", "normal_fit",
        )
        python = [sys.executable, "-B", "-O"]
        imports = ", ".join("test_" + name for name in names)
        subprocess.run([*python, "-c", "import " + imports], cwd=SCRIPTS, check=True)
        with tempfile.TemporaryDirectory(dir=".") as scratch:
            for name in names:
                with self.subTest(script=name):
                    result = subprocess.run(
                        [*python, SCRIPTS / f"test_{name}.py"],
                        cwd=scratch, capture_output=True,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b"Enable assertions", result.stderr)
            self.assertEqual(list(Path(scratch).iterdir()), [])


class ProbeInputs(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.probe = self.root / "runs/probe"
        self.probe.mkdir(parents=True)

    def command(self, *args):
        return subprocess.run(
            [sys.executable, "-B", *args], cwd=self.root, capture_output=True, text=True
        )

    def test_optimized_python(self):
        result = self.command("-O", SCRIPTS / "test_capture_cache.py")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("without -O", result.stderr)
        (self.probe / "Benchmark.rbxlx").write_bytes(b"<roblox><Item></Item></roblox>")
        (self.probe / "Scene.rbxmx").write_text(
            '<roblox><Item class="ModuleScript"><Properties>'
            '<string name="Name">Scene</string><ProtectedString>local runtimeOnly=false'
            '</ProtectedString></Properties></Item></roblox>'
        )
        for name, args in [
            ("client_probe.py", ["client", "probe"]),
            ("runtime_probe.py", ["probe", "probe", "probe", "runtime"]),
        ]:
            result = self.command("-O", SCRIPTS / name, *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("runtime-only ModuleScript", result.stderr)

    def test_mount_capture_identity_and_timing(self):
        report = SCRIPTS.parent / "docs/measurements/edge-adaptive-windows.json"
        rows = json.loads(report.read_bytes())["rows"]
        (self.root / "report.json").write_text(json.dumps({"rows": rows}))
        place = self.probe / "ClientProbe.rbxlx"
        place.write_bytes(b"test")
        probe = dict(order=list(rows), settle=0, freezeStatic=True, place_sha256=sha(place),
                     modules={k: v["module_sha256"] for k, v in rows.items()})
        (self.probe / "probe.json").write_text(json.dumps(probe))
        trials = []
        for i, (name, row) in enumerate(rows.items(), 1):
            meshes = row["actual"]["mesh_parts"]
            spans = dict(Complete=True, packet=1, image=1, surface=1, mesh=1, freeze=1, part=1)
            result = dict(order=i, studio=True, running=True, touch=False, freezeStatic=True,
                          meshes=meshes, opaqueMeshes=meshes, mountMs=spans, loadMs=7, repeatLoadMs=1)
            trials.append(dict(scene=name, ok=True, result=result))

        def check(capture, expected):
            (self.probe / "default.json").write_text(json.dumps(capture))
            result = self.command(SCRIPTS / "mount_probe.py", ".", "probe", "--score")
            self.assertEqual(result.returncode, expected, result.stderr)
            self.assertNotIn("Traceback", result.stderr)

        capture = dict(preset="default", place_sha256=sha(place), trials=trials)
        check(trials, 2)
        check(dict(capture, preset="other"), 2)
        check(dict(capture, place_sha256="0" * 64), 2)
        check(capture, 0)
        trials[0]["result"]["mountMs"]["packet"] = 10**399
        check(capture, 2)


if __name__ == "__main__":
    unittest.main()
