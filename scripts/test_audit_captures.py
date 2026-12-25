"""Offline regression checks for disposable probe inputs."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mount_probe import sha

SCRIPTS = Path(__file__).resolve().parent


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

    def test_mount_timing_overflow(self):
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
        for value, expected in [(1, 0), (10**399, 2)]:
            trials[0]["result"]["mountMs"]["packet"] = value
            (self.probe / "default.json").write_text(json.dumps(trials))
            result = self.command(SCRIPTS / "mount_probe.py", ".", "probe", "--score")
            self.assertEqual(result.returncode, expected, result.stderr)
            self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
