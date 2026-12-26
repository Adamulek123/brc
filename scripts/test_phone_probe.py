"""Exercise the phone report contract without launching Studio."""

import json
import tempfile
import unittest
from pathlib import Path

from phone_probe import score, sha


class PhoneEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        data = Path(__file__).resolve().parents[1] / "docs/measurements"
        evidence = json.loads((data / "optics-windows.json").read_bytes())
        suite = evidence["edge"]
        (self.root / "report.json").write_text(json.dumps(suite))
        place = self.root / "ClientProbe.rbxlx"
        place.write_bytes(b"test")
        self.probe = {
            "phone": {"place": 42, "run": "test", "count": 9, "samples": 120},
            "place_sha256": sha(place),
            "modules": {k: v["module_sha256"] for k, v in suite["rows"].items()},
            "freezeStatic": True,
        }
        self.trials = sorted(
            evidence["studio"]["trials"]["samsung_galaxy_a06"], key=lambda t: t["scene"]
        )
        self.report = {"trials": self.trials, "place": 0, "run": "test", "studio": True}

    def check(self, environment="studio"):
        (self.root / "probe.json").write_text(json.dumps(self.probe))
        return score(self.root, self.root, self.report, environment, "test profile")

    def test_environment_is_declared(self):
        self.assertTrue(self.check()["runtime_passed"])
        for environment in ["phone", "emulator"]:
            with self.assertRaises(ValueError):
                self.check(environment)
        self.report.update(studio=False, place=42)
        for t in self.trials:
            t["result"]["studio"] = False
        for kind in ["phone", "emulator"]:
            self.assertFalse(self.check(kind)["hardware_verified"])
            for record in (self.report, self.trials[0]["result"]):
                record["studio"] = True
                with self.assertRaises(ValueError):
                    self.check(kind)
                record["studio"] = False
        self.report["place"] = 43
        with self.assertRaises(ValueError):
            self.check("phone")

    def test_mount_or_frame_failure_does_not_hide_visual_misses(self):
        self.trials[0].update(ok=False, result="mesh allocation failed")
        self.trials[1]["result"].update(
            frameMs={"p50": 20, "p95": 40, "max": 80}, frameBudget30=False
        )
        result = self.check()
        self.assertFalse(result["runtime_passed"])
        self.assertEqual(len(result["failures"]), 2)
        self.assertEqual(result["visual_misses"], ["khronos-stainedglasslamp"])

    def test_malformed_timings_and_duplicate_rows(self):
        result = self.trials[0]["result"]
        frame = result["frameMs"]
        for field, value in (
            ("p95", float("nan")), ("p95", -2), ("p95", True), ("p95", 1100),
            ("p50", True), ("max", float("inf")),
        ):
            result["frameMs"] = {**frame, field: value}
            with self.assertRaises(ValueError):
                self.check()
        result["frameMs"] = frame
        self.trials[0] = self.trials[1]
        with self.assertRaises(ValueError):
            self.check()

    def test_wrong_report_or_place(self):
        self.report["run"] = "stale"
        with self.assertRaises(ValueError):
            self.check()
        self.report["run"] = "test"
        (self.root / "ClientProbe.rbxlx").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.check()


if __name__ == "__main__":
    unittest.main()
