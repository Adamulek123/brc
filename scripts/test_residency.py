"""Synthetic validation fixtures only. No timing data from these tests is evidence."""

import copy
import math
import unittest

from residency_report import plan, summarize


def fixture(mode):
    spec = next(row for row in plan() if row["mode"] == mode)
    tier = "Medium" if mode == "Auto" else mode
    target = "Low" if mode == "High" else "High"
    triangles = {"Low": 150000, "Medium": 300000, "High": 600000}
    raw = {
        "spec": spec,
        "complete": True,
        "session": "a" * 32,
        "graphics": "Level10",
        "viewport": "794, 461",
        "version": "fixture",
        "startMs": 1000,
        "events": {},
        "frames": [],
    }
    phases = [
        ("base", 20),
        ("build", 2),
        ("templates", 24),
        ("first", 2),
        ("settle", 15),
        ("route", 90),
    ]
    if mode == "Auto":
        phases.append(("adaptive", 720))
    if mode in triangles:
        phases.extend([("swap", 25), ("after", 20)])
    phases.extend([("unmount", 15), ("warm", 2), ("repeatRoute", 60), ("cleanup", 30)])
    elapsed = 0
    for phase, frames in phases:
        raw["events"][phase] = elapsed
        raw[phase + "Count"] = spec["count"]
        requested = target if phase in ("swap", "after") else tier
        raw[phase + "Tier"] = requested
        for i in range(frames):
            dt = 70 if phase == "route" and 5 <= i < 10 else 16
            elapsed += dt / 1000
            tris = (
                24
                if phase in ("base", "build", "templates", "cleanup", "unmount")
                else triangles.get(requested, 600000)
            )
            raw["frames"].append(
                [
                    phase,
                    elapsed,
                    dt,
                    dt,
                    1024,
                    0,
                    1,
                    1,
                    tris,
                    5,
                    4,
                    2,
                    requested,
                    1,
                ]
            )
    raw["endMs"] = round(1000 + elapsed * 1000)
    return raw


class Tests(unittest.TestCase):
    def test_orders(self):
        rows = plan()
        self.assertEqual(len(rows), 81)
        for row in rows:
            matching = [
                r
                for r in rows
                if all(r[k] == row[k] for k in ("mode", "count", "distinct"))
            ]
            self.assertEqual({r["block"] for r in matching}, {0, 1, 2})
            self.assertEqual(
                len({r["index"] % 3 for r in matching}),
                3 if row["count"] < 100 or row["distinct"] == 1 else 1,
            )

    def test_summary(self):
        for mode in ("Runtime", "High", "Auto", "Original"):
            raw = fixture(mode)
            stats = summarize(raw, raw["spec"])
            self.assertEqual(stats["route_p95_ms"], 70)
            self.assertEqual(stats["route_over50ms"], 5)
            if mode == "High":
                self.assertAlmostEqual(stats["swap_ms"], 400)

    def test_fixed_telemetry(self):
        for mode in ("High", "Medium", "Low"):
            raw = fixture(mode)
            self.assertAlmostEqual(summarize(raw, raw["spec"])["swap_ms"], 400)
            for phase in ("settle", "route", "swap", "after", "repeatRoute"):
                row = next(r for r in raw["frames"] if r[0] == phase)
                expected = row[12]
                for wrong in ("-", "Low" if expected == "High" else "High"):
                    with self.subTest(mode=mode, phase=phase, wrong=wrong):
                        row[12] = wrong
                        with self.assertRaisesRegex(ValueError, "wrong fixed tier"):
                            summarize(raw, raw["spec"])
                row[12] = expected

    def test_settling_and_early_auto(self):
        raw = fixture("Auto")
        raw["settleTier"] = raw["repeatRouteTier"] = raw["adaptiveTier"] = "Low"
        for row in raw["frames"]:
            row[12] = "Low"
        for row in [r for r in raw["frames"] if r[0] == "route"][:5]:
            row[2], row[8] = 300, 0
        result = summarize(raw, raw["spec"])
        self.assertEqual(result["route_p100_ms"], 70)
        self.assertEqual(result["adaptive_changes"], 1)
        self.assertEqual(result["remount_changes"], 1)
        raw["frames"][0][8] = 100000
        with self.assertRaisesRegex(ValueError, "stale geometry"):
            summarize(raw, raw["spec"])

    def test_auto_telemetry(self):
        for phase in ("settle", "route", "adaptive", "repeatRoute"):
            raw = fixture("Auto")
            next(r for r in raw["frames"] if r[0] == phase)[12] = "-"
            with self.assertRaisesRegex(ValueError, "unknown controller tier"):
                summarize(raw, raw["spec"])
        for phase in ("adaptive", "repeatRoute"):
            raw = fixture("Auto")
            raw[phase + "Tier"] = "Low"
            with self.assertRaisesRegex(ValueError, "inconsistent final"):
                summarize(raw, raw["spec"])
        raw = fixture("Auto")
        for row in raw["frames"]:
            if row[0] in ("first", "warm"):
                row[12] = "-"
        self.assertEqual(summarize(raw, raw["spec"])["remount_final"], 2)

    def test_reject(self):
        for phase, column, value in [
            ("base", 8, 600000),
            ("unmount", 8, 600000),
            ("cleanup", 8, 600000),
            ("route", 8, 0),
            ("after", 8, 600000),
            ("route", 4, math.nan),
            ("route", 2, -1),
            ("route", 11, 0),
        ]:
            raw = fixture("High")
            for row in raw["frames"]:
                if row[0] == phase:
                    row[column] = value
            with self.assertRaises(ValueError):
                summarize(raw, raw["spec"])
        for k, v in [
            ("complete", False),
            ("afterCount", 99),
            ("afterTier", "High"),
            ("viewport", "1, 1"),
        ]:
            raw = fixture("High")
            raw[k] = v
            with self.assertRaises(ValueError):
                summarize(raw, raw["spec"])
        raw = fixture("Auto")
        raw["frames"] = [r for r in raw["frames"] if r[0] != "adaptive"]
        with self.assertRaises(ValueError):
            summarize(raw, copy.copy(raw["spec"]))


if __name__ == "__main__":
    unittest.main()
