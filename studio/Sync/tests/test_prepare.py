"""Fixture tests for local handoff validation. Pass --brc to run a native GLB check too."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prepare


class Preparation(unittest.TestCase):
    def setUp(self):
        # Keep test files in the invocation workspace, including on Windows.
        self.tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(self.tmp.cleanup)
        self.root = (
            Path(self.tmp.name).relative_to(Path.cwd())
            if Path(self.tmp.name).is_absolute()
            else Path(self.tmp.name)
        )
        self.manifest = self.root / "handoff.json"
        self.output = self.root / "Ready"
        self.a, self.b = "Ash_0ad147aa1234", "Oak_aabbccddeeff"
        self.path = self.root / f"{self.a}.glb"
        self.path.write_bytes(b"fixture")
        self.digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.entry = {"path": self.path.as_posix(), "sha256": self.digest}
        self.manifest.write_text(json.dumps({self.a: self.entry, self.b: self.entry}))

    def run_prepare(self):
        prepare.prepare(self.manifest, self.output, "brc", 2)

    @patch("prepare.subprocess.run")
    def test_aliases_and_modules(self, run):
        module = self.root / "Other.rbxmx"
        module.write_bytes(b"untrusted")
        data = json.loads(self.manifest.read_bytes())
        data["Other_012345678900"] = {"path": module.as_posix(), "sha256": "c" * 64}
        self.manifest.write_text(json.dumps(data))
        bounds = {"space": "glb", "min": [-1, 0, -2], "max": [1, 6, 2]}
        result = {
            "bounds": bounds,
            "glb_sha256": self.digest,
            "mesh_parts": 1,
            "gate_passed": True,
        }
        run.return_value = subprocess.CompletedProcess(
            [], 0, json.dumps({"result": result}).encode()
        )
        self.run_prepare()
        self.assertEqual(run.call_count, 1)
        self.assertEqual(
            run.call_args.args[0][-3:], ["--sha256", self.digest, "--json"]
        )
        self.assertEqual(list(self.output.iterdir()), [self.output / "sync.json"])
        index = json.loads((self.output / "sync.json").read_bytes())
        self.assertEqual(
            index,
            [
                "brc-sync-1",
                *[[k, self.digest, 1, -2, 0, -4, 2, 12, 4] for k in (self.a, self.b)],
            ],
        )
        with self.assertRaises(FileExistsError):
            self.run_prepare()

    def test_duplicate_keys(self):
        row = json.dumps(self.entry)
        self.manifest.write_text(f'{{"{self.a}":{row},"{self.a}":{row}}}')
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            self.run_prepare()
        self.manifest.write_text(f'{{"{self.a}":{{"path":"a","path":"b"}}}}')
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            self.run_prepare()

    def test_paths_and_metadata(self):
        for row in [
            {"path": "../bad.glb"},
            {"path": "https://example.org/a.glb"},
            {"path": "other.lua"},
            {"path": str(self.path.resolve())},
            {"path": "absent.glb"},
            {"sha256": "a" * 63},
            {"extra": True},
        ]:
            with (
                self.subTest(row=row),
                self.assertRaises((ValueError, FileNotFoundError)),
            ):
                self.manifest.write_text(json.dumps({self.a: self.entry | row}))
                self.run_prepare()
        self.assertFalse(self.output.exists())

    def test_conflicting_alias(self):
        data = {self.a: self.entry, self.b: self.entry | {"sha256": "a" * 64}}
        self.manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "conflicting"):
            self.run_prepare()

    def test_modified_input(self):
        self.path.write_bytes(b"tamper")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.run_prepare()
        self.assertFalse((self.output / "sync.json").exists())

    @patch("prepare.subprocess.run")
    def test_rejected_verification(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, b"blocked")
        with self.assertRaisesRegex(ValueError, "verify failed"):
            self.run_prepare()
        self.assertFalse((self.output / "sync.json").exists())

    @patch("prepare.subprocess.run")
    def test_older_verifier(self, run):
        result = {"gate_passed": True, "glb_sha256": self.digest}
        run.return_value = subprocess.CompletedProcess(
            [], 0, json.dumps({"result": result}).encode()
        )
        with self.assertRaisesRegex(ValueError, "result.bounds.*--brc.*15f5616"):
            self.run_prepare()
        self.assertFalse(self.output.exists())

    def test_native(self):
        if not native:
            self.skipTest("pass --brc PATH from the BRC root for native integration")
        # Existing BRC test geometry. Only the handoff wrapper is a fixture.
        sys.path.insert(0, str(Path("scripts").resolve()))
        from test_glb_export import textured

        source = self.root / "Tree.glb"
        source.write_bytes(textured())
        result = subprocess.run(
            [native, "optimize", source.name, "--format", "glb", "--json"],
            cwd=self.root,
            capture_output=True,
            check=True,
        )
        selected = json.loads(result.stdout)["result"]["selected"]
        self.path.write_bytes((self.root / selected["glb"]).read_bytes())
        data = {self.a: self.entry | {"sha256": selected["glb_sha256"]}}
        self.manifest.write_text(json.dumps(data))
        prepare.prepare(self.manifest, self.output, native, 1)
        row = json.loads((self.output / "sync.json").read_bytes())[1]
        self.assertEqual(row[:3], [self.a, selected["glb_sha256"], 1])
        for actual, expected in zip(row[3:], [0, -7, 7, 3, -5, 11], strict=True):
            self.assertAlmostEqual(actual, expected, delta=0.0003)


native = None
if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--brc":
        native = str(Path(sys.argv[2]).resolve(strict=True))
        del sys.argv[1:3]
    unittest.main()
