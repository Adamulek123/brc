"""Offline regression controls for the benchmark harnesses."""

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import call, patch
from urllib.error import HTTPError

import bench_agent as agent
import bench_drafts as drafts
import bench_mobile as mobile
import bench_visual_pair as pair
import holdout
import production_khronos as khronos
import score_holdout as scorer


@unittest.skipUnless(sys.platform == "win32", "Windows preview harness")
class PreviewTests(unittest.TestCase):
    def test_comparison_modes(self):
        import bench

        def compare(*args, reuse=None):
            def measure(exe, name, flags):
                hits = int("--both" in args and name == "perf-2-0") if reuse is None else reuse
                return dict(name=name, frames=1, reused=hits)

            def help_text(cmd):
                return b"--all" if cmd[0].name == "legacy" else b"--all\n  --no-cache\n"

            with (
                patch.object(sys, "argv", ["bench", *args, "--repeat", "1"]),
                patch("subprocess.check_output", side_effect=help_text),
                patch.object(bench, "measure", side_effect=measure) as run,
                patch.object(bench, "medians"),
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()),
            ):
                bench.main()
            return [call.args[2] for call in run.call_args_list]

        cold = ["--no-cache"]
        self.assertEqual(compare("modern", "modern"), [cold, cold])
        self.assertEqual(compare("legacy", "modern", "legacy"), [[], cold, []])
        self.assertEqual(compare("modern", reuse=1), [[]])
        self.assertEqual(compare("modern", "--cold"), [cold])
        self.assertEqual(compare("legacy", "modern", "--both"), [[], [], cold, []])
        with self.assertRaises(SystemExit):
            compare("modern", "legacy", "--both")
        for args, reuse in [
            (("modern", "modern"), 1),
            (("legacy", "modern"), 1),
            (("modern", "modern", "--both"), 0),
        ]:
            with self.assertRaisesRegex(RuntimeError, "Unexpected reuse"):
                compare(*args, reuse=reuse)

    def test_verification_needs_another_run(self):
        import bench

        with patch.object(bench, "outputs", return_value={"a": b"x"}) as read, \
             redirect_stdout(io.StringIO()) as log:
            bench.verify_outputs([[{"name": "first"}]])
            read.assert_called_once_with("first")
            self.assertIn("no cross-run comparison", log.getvalue())
            read.side_effect = [{"a": b"x"}, {"a": b"y"}]
            with self.assertRaisesRegex(RuntimeError, "second differs"):
                bench.verify_outputs([[{"name": "first"}], [{"name": "second"}]])

    def test_shared_windows_counters(self):
        import bench
        import runpy

        runpy.run_path(bench.__file__)
        with subprocess.Popen([sys.executable, "-c", "pass"]) as child:
            child.wait()
            sample = mobile._sample(child, None, b"", 0)
            self.assertEqual(sample["peak_bytes"], bench.process_memory(child).peak_ws)
            self.assertGreater(sample["peak_bytes"], 0)

    def test_bad_arguments(self):
        import bench_fresh

        for flag, value in [("--jobs", "0"), ("--jobs", "13"), ("--repeat", "0")]:
            argv = ["bench", "original", "candidate", "--label", "test", flag, value]
            with patch.object(sys, "argv", argv), redirect_stderr(io.StringIO()):
                with patch("subprocess.Popen") as launch, self.assertRaises(SystemExit):
                    bench_fresh.main()
                launch.assert_not_called()


class MobileSourceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(mobile, "ROOT", root))
        self.urlopen = self.enterContext(patch("urllib.request.urlopen"))
        self.sleep = self.enterContext(patch("time.sleep"))
        self.row = dict(name="Box", sha256=hashlib.sha256(b"glb").hexdigest())
        self.path = root / ".local/library/glb/Box.glb"

    def test_fetch_and_reuse(self):
        self.urlopen.return_value = io.BytesIO(b"glb")
        self.assertEqual(mobile.source(self.row, "rev", True), self.path)
        self.assertEqual(self.path.read_bytes(), b"glb")
        self.assertEqual(mobile.source(self.row, "rev", True), self.path)
        self.urlopen.assert_called_once()
        self.sleep.assert_not_called()

    def test_transient_failure(self):
        busy = HTTPError("url", 503, "busy", {}, io.BytesIO())
        self.urlopen.side_effect = [busy, io.BytesIO(b"glb")]
        self.assertEqual(mobile.source(self.row, "rev", True), self.path)
        self.assertTrue(busy.closed)
        url = "https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/rev/Models/Box/glTF-Binary/Box.glb"
        self.assertEqual(self.urlopen.call_args_list, [call(url, timeout=60)] * 2)
        self.sleep.assert_called_once_with(1)

    def test_production_component(self):
        pin = dict(self.row, bytes=3)
        busy = HTTPError("url", 503, "busy", {}, io.BytesIO())
        self.urlopen.side_effect = [busy, io.BytesIO(b"glb"), io.BytesIO(b"bad")]
        self.assertEqual(khronos.download("url", pin), b"glb")
        self.assertTrue(busy.closed)
        with self.assertRaisesRegex(ValueError, "Source mismatch"):
            khronos.download("url", pin)
        self.assertEqual(self.urlopen.call_args_list, [call("url", timeout=90)] * 3)
        self.sleep.assert_called_once_with(1)

    def test_production_header_timeout(self):
        pin = dict(self.row, bytes=3)
        self.urlopen.side_effect = [TimeoutError(), io.BytesIO(b"glb")]
        self.assertEqual(khronos.download("url", pin), b"glb")
        self.sleep.assert_called_once_with(1)
        self.sleep.reset_mock()
        self.urlopen.side_effect = [TimeoutError()] * 3
        with self.assertRaises(TimeoutError):
            khronos.download("url", pin)
        self.assertEqual(self.sleep.call_args_list, [call(1), call(2)])

    def test_http_failure(self):
        for codes, delays in [((503, 503, 503), [1, 2]), ((404,), []), ((501,), [])]:
            with self.subTest(codes=codes):
                errors = [HTTPError("url", code, "failed", {}, io.BytesIO()) for code in codes]
                self.urlopen.side_effect = errors
                with self.assertRaises(HTTPError) as caught:
                    mobile.source(self.row, "rev", True)
                self.assertIs(caught.exception, errors[-1])
                self.assertTrue(all(error.closed for error in errors))
                self.assertEqual(self.sleep.call_args_list, [call(delay) for delay in delays])
                self.assertFalse(self.path.exists())
                self.sleep.reset_mock()

    def test_hash_and_cache(self):
        with self.assertRaises(FileNotFoundError):
            mobile.source(self.row, "rev", False)
        self.urlopen.assert_not_called()
        self.urlopen.return_value = io.BytesIO(b"bad")
        with self.assertRaisesRegex(ValueError, "download hash mismatch"):
            mobile.source(self.row, "rev", True)
        self.assertFalse(self.path.exists())
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "local hash mismatch"):
            mobile.source(self.row, "rev", True)
        self.assertEqual(self.path.read_bytes(), b"bad")
        self.urlopen.assert_called_once()
        self.sleep.assert_not_called()


class HarnessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def test_timeout_covers_pipes_and_exit(self):
        launch = subprocess.Popen
        close_after_reply = """
import os
input()
print('{"exit":0}', flush=True)
input()
print('{"exit":0,"result":{}}', flush=True)
os.close(1)
"""
        for fn, body in [(mobile.invoke, ""), (mobile.invoke_ready, ""),
                         (mobile.invoke_ready, close_after_reply), (pair.convert, "")]:
            def hang(cmd, **kwargs):
                nonlocal child
                child = launch([sys.executable, "-c", body + "\nimport time; time.sleep(10)"], **kwargs)
                return child

            child = None
            with self.subTest(fn=fn, closed=bool(body)), patch("subprocess.Popen", hang):
                with self.assertRaises(subprocess.TimeoutExpired):
                    if fn is pair.convert:
                        fn("brc", {"source": "a.glb"}, self.work, timeout=0.5)
                    else:
                        fn("brc", self.work, {}, timeout=0.5)
                self.assertIsNotNone(child.returncode)

    @unittest.skipUnless(os.name == "posix", "POSIX process groups")
    def test_timeout_stops_descendants_holding_stdout(self):
        launch = subprocess.Popen
        for fn in (mobile.invoke, mobile.invoke_ready, pair.convert):
            read, write = os.pipe()
            with self.subTest(fn=fn), os.fdopen(read, "rb") as trace, os.fdopen(write, "wb") as notify:
                # The pipe transports lose their leader immediately. For the
                # file transport the leader stays blocked until the deadline.
                body = f"""
import os, time
if {fn is mobile.invoke_ready}:
    input()
if os.fork() == 0:
    os.write({write}, str(os.getpgrp()).encode())
    time.sleep(2)
    os.write({write}, b"survived")
elif {fn is mobile.invoke}:
    time.sleep(2)
"""
                def spawn(cmd, **kwargs):
                    nonlocal child
                    child = launch([sys.executable, "-c", body], pass_fds=(write,), **kwargs)
                    return child

                child = None
                with patch("subprocess.Popen", spawn), self.assertRaises(subprocess.TimeoutExpired):
                    if fn is pair.convert:
                        fn("brc", {"source": "a.glb"}, self.work, timeout=0.5)
                    else:
                        fn("brc", self.work, {}, timeout=0.5)
                notify.close()
                self.assertEqual(trace.read(), str(child.pid).encode())
                self.assertIsNotNone(child.returncode)

    def test_binary_swap(self):
        exe = self.work / "brc"
        exe.write_bytes(b"old")

        def replace(*args):
            exe.write_bytes(b"new")
            return {}, {}

        with patch.object(sys, "argv", ["bench", str(exe), "--trials", "1"]), \
             patch.object(mobile, "source", return_value=self.work / "a.glb"), \
             patch.object(mobile, "trial", replace), self.assertRaisesRegex(ValueError, "compiler changed"):
            mobile.main()

    def test_selection_must_name_the_only_module(self):
        (self.work / ".local").mkdir()
        other = self.work / "Scene.rbxmx"
        other.touch()

        def fake(exe, work, request):
            (work / "Scene.rbxmx").touch()
            return 0, dict(visual="compiler_control", selected={"module": str(other)}), {}

        with patch.object(mobile, "ROOT", self.work), self.assertRaisesRegex(ValueError, "selected path"):
            mobile.trial("brc", self.work / "input.glb", fake)

    def test_draft_rechecks_decoded_limit(self):
        (self.work / ".local").mkdir()
        cost = dict(triangles=6001, mesh_parts=1, packet_bytes=80, texture_rgba_bytes=4)

        def fake(exe, work, request):
            (work / "manifest.json").write_text('{"source_sha256":"input"}')
            selected = dict(module="Scene.rbxmx", actual=cost)
            return 0, dict(resource_passed=True, gate_passed=None, selected=selected), {}

        with patch.object(drafts, "ROOT", self.work), patch.object(drafts, "packet_cost", return_value=(cost, "key")):
            with self.assertRaisesRegex(ValueError, "triangles"):
                drafts.measure("brc", {"path": "input.glb", "sha256": "input"}, {}, fake)

    def test_optimized_entrypoint(self):
        result = subprocess.run([sys.executable, "-B", "-O", mobile.__file__, "--help"],
                                capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"without -O", result.stderr)

    def test_stray_verdict_output(self):
        before = agent.inventory(self.work)
        (self.work / "stray").touch()
        with self.assertRaisesRegex(RuntimeError, "worker directory"):
            agent.check_file_free(self.work, before)

    def test_accepted_packet(self):
        root = self.work / "runs/sample"
        root.mkdir(parents=True)
        (root / "Scene.rbxmx").write_text('<string name="Value">abc</string>')
        gate = {"actual": {"packet_bytes": 4}, "passed": True}
        key = "model/1-" + hashlib.sha256(b"abc").hexdigest()
        row = dict(evidence="runs/sample", gate_passed=None, studio_key=key,
                   triangles=1, resources=gate)

        def check(expected):
            record = dict(row, packet_bytes=3, source_sha256="source")
            (root / "manifest.json").write_text(json.dumps(record))
            agent.check_resources(self.work, [({"name": "sample"}, row)], "accepted",
                                  {"resource_passed": True}, ordinary_keys={"sample": expected})

        with self.assertRaisesRegex(RuntimeError, "packet size"):
            check(key)
        gate["actual"]["packet_bytes"] = 3
        with self.assertRaisesRegex(RuntimeError, "drift"):
            check("another packet")
        check(key)

    def test_damaged_split(self):
        key = self.work / "split.key"
        key.write_bytes(b"short")
        with patch.object(holdout, "ROOT", self.work), self.assertRaisesRegex(ValueError, "split key"):
            holdout.prepare()
        self.assertEqual(key.read_bytes(), b"short")

    def test_pinned_download(self):
        with patch("urllib.request.build_opener") as opener:
            responses = opener.return_value.open
            responses.side_effect = [io.BytesIO(b'data-download-id="1ab"'),
                                     io.BytesIO(b'{"url":"https://kenney.nl/download/test"}'),
                                     io.BytesIO(b"archive"), io.BytesIO(bytes(1024 * 1024 + 1))]
            expected = hashlib.sha256(b"archive").hexdigest()
            self.assertEqual(holdout.download_archive("test", expected), b"archive")
            with self.assertRaisesRegex(ValueError, "Oversized"):
                holdout.download_archive("test", expected)

    def test_hybrid_preflight_and_private_diagnostic(self):
        root = self.work / "set"
        case = root / "0"
        case.mkdir(parents=True)
        (root / "sources.json").write_text('["source"]')
        files = {}
        for name in ("reference.png", "scene.brcstage"):
            (case / name).touch()
            files[name] = hashlib.sha256(b"").hexdigest()
            (case / "integrity.json").write_text(json.dumps(dict(source="source", files=files)))
            self.assertEqual(scorer.verify(case, "source"), len(files) == 2)

        with chdir(self.work), patch.object(scorer, "directory", return_value=self.work), \
             patch.object(scorer, "prepare", return_value={"private": ["source"]}), \
             patch("subprocess.Popen") as launch, redirect_stdout(io.StringIO()):
            worker = launch.return_value.__enter__.return_value
            worker.stdin = io.StringIO()
            worker.stdout = io.StringIO('{"exit":2,"error":"diagnostic"}\n'
                                        '{"exit":0,"result":{"comparison":{"metrics":{"iou":1,"color":0}}}}\n')
            worker.returncode = 0
            self.assertEqual(scorer.score("private", "set", "ok", "brc", hybrid=True), 0)
            self.assertEqual(launch.call_args.kwargs["cwd"], root / "results/ok")
            self.assertEqual(list(Path("runs/ok").iterdir()), [Path("runs/ok/summary.json")])
            self.assertNotIn("diagnostic", Path("runs/ok/summary.json").read_text())
            (root / "results/taken").mkdir()
            with self.assertRaises(FileExistsError):
                scorer.score("private", "set", "taken", "brc", hybrid=True)
            self.assertFalse(Path("runs/taken").exists())
            self.assertEqual(json.loads((root / "native-errors.jsonl").read_text())["reply"]["error"],
                             "diagnostic")
            for path in ("bad-0", "retry-0-blender"):
                Path("runs", path).mkdir()
                with self.assertRaises(FileExistsError):
                    scorer.score("private", "set", path.split("-")[0], "brc", hybrid=True)
            launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
