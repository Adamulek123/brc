"""Offline regression checks for the test drivers."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_surfaces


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


if __name__ == "__main__":
    unittest.main()
