"""Offline checks for saved lighting evidence. No Blender or Studio process."""

import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

import angles
import relight
import score_relight_client as client

SCRIPTS = Path(__file__).resolve().parent


class Evidence(unittest.TestCase):
    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(work))

    def test_reference_catalog(self):
        def check(code, *extra):
            result = subprocess.run(
                [sys.executable, "-B", SCRIPTS / "verify_reference.py", "stage", *extra],
                capture_output=True,
            )
            self.assertEqual(result.returncode, code, result.stderr)

        cases = '[{"id": "a", "frames": [1]}]'
        Path("cases.json").write_text(cases)
        check(2)
        for root in ("stage", "fixtures"):
            path = Path(root) / "a"
            path.mkdir(parents=True)
            (path / "1.json").write_text("{}")
        check(1)  # Same missing PNG on both sides.
        for root in ("stage", "fixtures"):
            Image.new("RGB", (1, 1)).save(Path(root) / "a/1.png")
        check(0)
        indexed = Image.new("P", (1, 1))
        indexed.putpalette([255, 0, 0])
        indexed.save("fixtures/a/1.png")
        indexed.putpalette([0, 255, 0])
        indexed.save("stage/a/1.png")
        check(1)  # Identical indices can display different colors.
        indexed.save("fixtures/a/1.png", transparency=0)
        check(1)
        indexed.save("fixtures/a/1.png")
        check(0)
        gray = Image.new("I;16", (1, 1), 512)
        gray.save("fixtures/a/1.png", transparency=0)
        for sample, key, expected in ((65535, 0, 1), (512, 512, 1), (512, 0, 0)):
            with self.subTest(sample=sample, transparency=key):
                Image.new("I;16", (1, 1), sample).save("stage/a/1.png", transparency=key)
                check(expected)
        Path("stage/extra").touch()
        check(1)
        Path("assets/rigs").mkdir(parents=True)
        Path("assets/rigs/cases.json").write_text(cases)
        check(0, "--pack", "rigs")
        Path("cases.json").write_text("[]")
        check(2)

    def test_incomplete_sweeps(self):
        folder = Path("runs/orbit")
        folder.mkdir(parents=True)
        for labels in (["a", "b"], ["R0desktop", "R0mobile", "R1desktop", "R1mobile"]):
            sources = ["runs/orbit-" + label for label in labels]
            (folder / "manifest.json").write_text(json.dumps({"runtime_sources": sources}))
            angles.check_sources(folder, labels)
            if labels[0] == "a":
                views = [{"name": f"a-{i}"} for i in range(3)]
                (folder / "views.json").write_text(json.dumps(views))
                with self.assertRaisesRegex(ValueError, "runtime sources"):
                    angles.score(folder)
            else:
                plan = {"sun": relight.SUN, "jobs": [{"module": m} for m in labels[:2]]}
                (folder / "relight.json").write_text(json.dumps(plan))
                with self.assertRaisesRegex(ValueError, "runtime sources"):
                    relight.score("orbit")

    def test_capture_and_reference(self):
        path = Path("dark.jpg")
        Image.new("RGB", (256, 256)).save(path)
        path.with_suffix(".b64").write_bytes(base64.b64encode(path.read_bytes()))
        self.assertEqual(angles.capture(path)[1], (256, 256))
        path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            angles.capture(path)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            angles.capture(path)
        angles.capture(path, extract=True)
        ref = Path("ref.png")
        for size, mode in [((256, 1), "RGBA"), ((256, 256), "RGB"), ((256, 256), "RGBA")]:
            Image.new(mode, size, "white").save(ref)
            with self.assertRaises(ValueError):
                angles.reference_image(ref)
        image = Image.new("RGBA", (256, 256))
        image.paste("white", (20, 20, 40, 40))
        image.save(ref)
        self.assertEqual(angles.reference_image(ref).shape, (256, 256, 4))

    def test_worker_shutdown(self):
        Path("assets").mkdir()
        Path(".local/surfaces").mkdir(parents=True)
        Path(".local/surfaces/a.glb").touch()
        Path("assets/surfaces.json").write_text(
            json.dumps({"models": {"a": hashlib.sha256(b"").hexdigest()}})
        )
        Path("stage").mkdir()
        Path("stage/scene.brcstage").write_text(json.dumps({"basis": np.eye(4).tolist(), "scale": 1}))
        responses = [
            dict(light_probes=0, lamps=4, profile=tier, studio_key="key")
            for tier in ("relightable", "mobile")
        ]
        for script, models in ((relight, []), (angles, ["a"])):
            with (
                patch.object(subprocess, "run"),
                patch.object(subprocess, "Popen") as process,
                patch.object(script, "ask", side_effect=responses),
                patch.object(script, "verify", return_value=(Path("."), {})),
                patch.object(script, "assemble_modules") as assemble,
            ):
                process.return_value.__enter__.return_value.returncode = 9
                with self.assertRaisesRegex(RuntimeError, "worker exited with 9"):
                    script.build("sweep", models)
                assemble.assert_not_called()
            proc = subprocess.run(
                [sys.executable, "-B", "-O", script.__file__, "--help"], capture_output=True
            )
            self.assertIn(b"without -O", proc.stderr)

    def test_client_evidence(self):
        folder = Path("runs/client")
        Path("runs/source").mkdir(parents=True)
        Path("runs/source-a").mkdir()
        Path("scripts").mkdir()
        for script in ("client_runner.luau", "relight_profile.luau"):
            (Path("scripts") / script).write_bytes((SCRIPTS / script).read_bytes())
        key = "model/1-" + hashlib.sha256(b"packet").hexdigest()
        job = dict(module="a", key=key, rig=False, tier="mobile")
        Path("runs/source-a/Scene.rbxmx").write_text(
            '<roblox><Item class="ModuleScript"><Properties><string name="Name">Scene</string>'
            '<ProtectedString>local runtimeOnly=true</ProtectedString></Properties>'
            f'<Item class="StringValue"><Properties><string name="Name">{key}</string>'
            '<string name="Value">packet</string></Properties></Item></Item></roblox>'
        )
        subprocess.run(
            [sys.executable, "-B", SCRIPTS / "client_probe.py", "--relight", "client", "source-a"],
            check=True,
        )
        result = dict(
            touch=True, running=True, studio=True, samples=120, lamps=0, shadows=0,
            meshes=1, opaqueMeshes=0, freezeStatic=False, viewport=[256, 256],
            frameMs={"p95": 15}, stepMs={"p95": 1}, loadMs=10, repeatLoadMs=2,
        )

        place = folder / "ClientProbe.rbxlx"
        digest = hashlib.sha256(place.read_bytes()).hexdigest()
        self.assertEqual(
            json.loads((folder / "probe.json").read_bytes()),
            dict(capture_format="relight-v1", place_sha256=digest),
        )
        capture = folder / "default.json"

        def score(jobs=(job,), ok=True, **changes):
            Path("runs/source/relight.json").write_text(json.dumps({"jobs": jobs}))
            row = dict(scene="source-a", ok=ok, result={**result, **changes} if ok else "error")
            capture.write_text(json.dumps(dict(preset="default", place_sha256=digest, trials=[row])))
            return client.score("client", "source", ["default"])

        Path("runs/source/relight.json").write_text(json.dumps({"jobs": [job]}))
        trials = [dict(scene="source-a", ok=True, result=result)]
        for stale in (trials, dict(preset="other", place_sha256=digest, trials=trials)):
            capture.write_text(json.dumps(stale))
            with self.assertRaisesRegex(ValueError, "wrong preset or probe"):
                client.score("client", "source", ["default"])
        self.assertTrue(score())
        original = place.read_bytes()
        new_key = "model/1-" + hashlib.sha256(b"replacement").hexdigest()
        place.write_bytes(
            original.replace(key.encode(), new_key.encode()).replace(b">packet<", b">replacement<")
        )
        with self.assertRaisesRegex(ValueError, "wrong preset or probe"):
            score(jobs=[dict(job, key=new_key)])
        place.write_bytes(original)
        self.assertTrue(score(freezeStatic=True, opaqueMeshes=1))
        report = json.loads((folder / "client-scores.json").read_bytes())
        self.assertEqual(report["place_sha256"], digest)
        row = report["presets"]["default"]["a"]
        self.assertEqual([row[k] for k in ("freezeStatic", "meshes", "opaqueMeshes")], [True, 1, 1])
        self.assertFalse(score(ok=False))
        for jobs in ([], [job, job], [dict(job, key="other")]):
            with self.assertRaises(ValueError):
                score(jobs)
        for field, value in (
            ("ok", "false"), ("studio", "false"), ("touch", "false"), ("running", 1),
            ("viewport", [256]), ("viewport", [256, 128.5]), ("meshes", 0),
            ("freezeStatic", True), ("frameMs", {"p95": True}), ("loadMs", float("inf")),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                score(**{field: value})

    def test_blender_evidence(self):
        bpy = Mock()
        with patch.dict(sys.modules, {
            "bpy": bpy, "mathutils": Mock(), "gallery_render": Mock(), "production_views": Mock(),
        }):
            import lighting_layers as layers
            import lighting_noise as noise
            import verify_lighting as lighting

            img = SimpleNamespace(size=(512, 128))
            bpy.data.images.load.return_value = img
            with self.assertRaises(ValueError):
                lighting.read_png("bad.png")
            bpy.data.images.remove.assert_called_once_with(img)
            self.assertEqual(layers.detail_box([760, 0, 8, 2]), (slice(0, 2), slice(760, 768)))
            for rect in ([760, 0, 20, 2], [-1, 0, 2, 1], [1, True, 2, 2], [0, 0, 0, 2]):
                with self.assertRaises(ValueError):
                    layers.detail_box(rect)

            def diagnose(status):
                data = {"binary_sha256": "hash", "rows": {"a": {"status": status, "misses": [{}]}}}
                Path("report.json").write_text(json.dumps(data))
                return noise.diagnose_misses(Path("."), Path(status))

            self.assertIsNone(diagnose("refused"))
            self.assertIsNone(diagnose("passed"))
            with self.assertRaisesRegex(ValueError, "Cycles"):
                diagnose("lighting")

            views = [
                dict(pitch=p, yaw=y, light_scale=w)
                for p, y in noise.ANGLES for w in noise.POWERS
            ]
            clear = np.zeros((1, 2, 4))
            clear[0, 0, 3] = 1
            changed = clear.copy()
            changed[0, 1, 0] = 1
            self.assertEqual(lighting.measure(clear, changed), (1, 0))
            with patch.object(noise, "read_png", return_value=clear) as read:
                self.assertTrue(noise.same_seed_exact(Path("."), views))
                read.side_effect = [clear] * 11 + [changed]
                self.assertFalse(noise.same_seed_exact(Path("."), views))
                with self.assertRaises(ValueError):
                    noise.same_seed_exact(Path("."), views[:-1])


if __name__ == "__main__":
    unittest.main()
