"""Offline regression checks for the test drivers."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_surfaces
from test_worker import ask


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
            {"exit": 2, "error": "failed", "result": {}},
        ):
            with self.subTest(body=body), self.assertRaises(AssertionError):
                self.reply(body)

    def test_failed_fits_still_have_results(self):
        result = {"fits": [{"exit": 2, "error": "failed"}]}
        self.assertEqual(self.reply({"exit": 2, "result": result}, [{}]), result)
        self.assertIsNone(self.reply({"exit": 2, "error": "failed"}))


if __name__ == "__main__":
    unittest.main()
