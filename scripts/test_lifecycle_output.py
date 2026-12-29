"""Check run directory creation without installing a kit or starting Studio."""

from argparse import Namespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_asset_lifecycle as lifecycle


class LifecycleOutput(unittest.TestCase):
    @patch.object(lifecycle, "activate", side_effect=RuntimeError("stop at install"))
    def test_missing_parents_and_existing_run(self, install):
        with tempfile.TemporaryDirectory(dir=".") as root:
            out = Path(root) / "runs" / "door"
            args = Namespace(out=out, archive=Path(root) / "kit.zip", sha256="0" * 64)
            with self.assertRaisesRegex(RuntimeError, "stop at install"):
                lifecycle.prepare(args)
            self.assertTrue(out.is_dir())
            with self.assertRaises(FileExistsError):
                lifecycle.prepare(args)

            evidence = out / "packet.json"
            evidence.write_bytes(b"prior run")
            with self.assertRaises(FileExistsError):
                lifecycle.prepare(args)
            install.assert_called_once()
            self.assertEqual(evidence.read_bytes(), b"prior run")
            self.assertEqual(list(out.iterdir()), [evidence])


if __name__ == "__main__":
    unittest.main()
