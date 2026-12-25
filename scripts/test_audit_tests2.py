"""Check optimized imports and command-line guards without starting a compiler."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class OptimizedTests(unittest.TestCase):
    def test_imports_and_entry_points(self):
        scripts = Path(__file__).resolve().parent
        names = ("glb_materials", "host", "incremental", "kit", "light_fit", "normal_fit")
        python = [sys.executable, "-B", "-O"]
        imports = ", ".join("test_" + name for name in names)
        subprocess.run([*python, "-c", "import " + imports], cwd=scripts, check=True)
        with tempfile.TemporaryDirectory(dir=".") as scratch:
            for name in names:
                with self.subTest(script=name):
                    result = subprocess.run(
                        [*python, scripts / f"test_{name}.py"],
                        cwd=scratch, capture_output=True,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b"Enable assertions", result.stderr)
            self.assertEqual(list(Path(scratch).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
