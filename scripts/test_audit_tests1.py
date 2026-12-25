"""Offline checks for the assertion-based test entry points."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_advanced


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

    def test_optimized_python(self):
        scripts = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(dir=".") as work:
            for name in (
                "advanced", "agent", "blend", "brcmesh", "contacts",
                "coverage_control", "direct", "fit_glb", "focus",
            ):
                with self.subTest(script=name):
                    result = subprocess.run(
                        [sys.executable, "-B", "-O", scripts / f"test_{name}.py"],
                        cwd=work, capture_output=True,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b"Enable assertions", result.stderr)
            self.assertEqual(list(Path(work).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
