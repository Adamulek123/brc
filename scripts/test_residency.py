"""Synthetic validation fixtures only. No timing data from these tests is evidence."""

import copy
import hashlib
import json
import math
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from residency_report import (
    adaptive_periods,
    aggregate,
    autosave_spans,
    checkpoints,
    drivers,
    interval_audit,
    plan,
    process_cost,
    read_builds,
    summarize,
)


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
        "sampleMs": 1000,
        "memory": [],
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
            raw["memory"].append([0, 1, 21, 10, 3000, 0])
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
                    spec["count"] + 1,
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

    def test_controller_completion(self):
        for mode, phase, index in [
            ("Auto", "settle", 0),
            ("Auto", "adaptive", -1),
            ("Auto", "repeatRoute", -1),
            ("Low", "settle", 0),
            ("Low", "after", 0),
            ("Low", "repeatRoute", -1),
        ]:
            with self.subTest(mode=mode, phase=phase):
                raw = fixture(mode)
                frames = [f for f in raw["frames"] if f[0] == phase]
                frames[index][13] = raw["spec"]["count"]
                with self.assertRaisesRegex(ValueError, "unfinished controller"):
                    summarize(raw, raw["spec"])

        raw = fixture("Low")
        swap = [f for f in raw["frames"] if f[0] == "swap"]
        for frame in swap[:-1]:
            frame[13] = 1
        self.assertAlmostEqual(summarize(raw, raw["spec"])["swap_ms"], 400)
        for cursor in (0, 1.5, raw["spec"]["count"] + 2):
            swap[0][13] = cursor
            with self.assertRaisesRegex(ValueError, "invalid controller cursor"):
                summarize(raw, raw["spec"])

    def test_route_stability_includes_settling_frames(self):
        raw = fixture("Auto")
        route = [f for f in raw["frames"] if f[0] == "route"]
        self.assertEqual(summarize(raw, raw["spec"])["route_stable_medium"], 1)
        route[0][13] = 1
        route[0][2] = 300
        summary = summarize(raw, raw["spec"])
        self.assertEqual(summary["route_stable_medium"], 0)
        self.assertEqual(summary["route_p100_ms"], 70)

    def test_auto_drain(self):
        raw = fixture("Auto")
        raw["adaptiveTier"] = "High"
        for i, row in enumerate(r for r in raw["frames"] if r[0] == "adaptive"):
            row[12] = "High"
            row[13] = min(i * 4 + 1, 101)
        summary = summarize(raw, raw["spec"])
        self.assertEqual(summary["adaptive_drained"], 1)
        self.assertAlmostEqual(summary["adaptive_max_drain_ms"], 400)
        periods = adaptive_periods(raw)
        self.assertEqual(periods["transition"]["frames"], 25)
        self.assertEqual(periods["settling"]["frames"], 5)
        self.assertEqual(periods["High"]["frames"], 690)
        self.assertAlmostEqual(periods["High"]["wall_seconds"], 690 * 0.016)
        self.assertNotIn("adaptive_triangles", summary)
        for row in raw["frames"]:
            if row[0] == "adaptive":
                row[13] = 100
        with self.assertRaisesRegex(ValueError, "unfinished controller switch"):
            summarize(raw, raw["spec"])

    def test_mixed_observation(self):
        raw = fixture("Auto")
        for i, row in enumerate(r for r in raw["frames"] if r[0] == "adaptive"):
            if i >= 400:
                row[12] = "High"
                row[13] = min((i - 400) * 4 + 1, 101)
                row[8] = 600000
        periods = adaptive_periods(raw)
        self.assertEqual(periods["High"]["triangles"], 600000)
        self.assertEqual(periods["Medium"]["triangles"], 300000)
        self.assertEqual(sum(p["frames"] for p in periods.values()), 720)
        self.assertEqual(periods["settling"]["frames"], 10)

    def test_inclusive_stalls(self):
        raw = fixture("Low")
        original = summarize(raw, raw["spec"])
        self.assertAlmostEqual(
            original["build_first_ms"], original["build_ms"] + original["first_ms"]
        )
        for phase in ["route", "build", "after", "unmount", "cleanup"]:
            next(r for r in raw["frames"] if r[0] == phase)[2] = 300
        audit = interval_audit(raw)
        self.assertEqual(audit["phases"]["route"]["render_max_ms"], 300)
        self.assertEqual(audit["phases"]["route"]["wall_max_ms"], 70)
        self.assertEqual(len(audit["stalls"]), 10)
        self.assertEqual(summarize(raw, raw["spec"])["route_p100_ms"], 70)
        raw["frames"][-1][3] = 99
        with self.assertRaisesRegex(ValueError, "disordered"):
            summarize(raw, raw["spec"])

    def test_explicit_graphics_and_memory(self):
        raw = fixture("Optimized")
        raw["graphics"] = "Automatic"
        with self.assertRaisesRegex(ValueError, "profile"):
            summarize(raw, raw["spec"])
        summarize(raw, raw["spec"], "Automatic")
        raw["changed"] = True
        with self.assertRaisesRegex(ValueError, "profile"):
            summarize(raw, raw["spec"], "Automatic")
        del raw["changed"]
        raw["memory"].pop()
        with self.assertRaisesRegex(ValueError, "memory"):
            summarize(raw, raw["spec"], "Automatic")

    def test_startup_delay_and_sample_clock_are_independent(self):
        raw = fixture("Optimized")
        # A trace can match its sample clock exactly after a long startup stall.
        raw["sampleMs"] += 2200
        raw["endMs"] += 2200
        with self.assertRaisesRegex(ValueError, "wrong clock span"):
            summarize(raw, raw["spec"])
        raw = fixture("Optimized")
        raw["endMs"] += 600
        with self.assertRaisesRegex(ValueError, "wrong clock span"):
            summarize(raw, raw["spec"])

    def test_host_sampling(self):
        raw = fixture("Optimized")
        samples = [
            dict(
                utcMs=i,
                workingSetBytes=2**20,
                privateBytes=(2 if i < 1500 else 3) * 2**20,
                cpuTicks=i,
                totalTicks=i * 10,
                idleTicks=i * 8,
                busy=0,
            )
            for i in range(1000, raw["endMs"], 100)
        ]
        result = process_cost(raw, samples)
        self.assertEqual(result["other_cpu_pct"], 10)
        self.assertEqual(result["route_private_delta_mib"], 1)
        self.assertEqual(result["peak_working_set_mib"], 1)
        with self.assertRaisesRegex(ValueError, "missing process samples"):
            process_cost(raw, samples[:5] + samples[10:])
        raw["startMs"] -= 250
        startup = dict(samples[0], utcMs=800, busy=1)
        with self.assertRaisesRegex(ValueError, "busy host"):
            process_cost(raw, [startup, *samples])
        samples[10]["busy"] = 1
        with self.assertRaisesRegex(ValueError, "busy host"):
            process_cost(raw, samples)

    def test_checkpoints(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            path = Path(tmp)
            for i in range(4):
                image = Image.new("L", (320, 200))
                x = 70 if i % 2 else 190
                ImageDraw.Draw(image).rectangle((x, 30, x + 50, 180), fill=255)
                image.save(path / f"checkpoint{i}.jpg")
            self.assertEqual(len(checkpoints(path, "320, 200")), 4)
            with self.assertRaisesRegex(ValueError, "size"):
                checkpoints(path, "321, 200")
            image.save(path / "checkpoint2.jpg")
            with self.assertRaisesRegex(ValueError, "stale"):
                checkpoints(path, "320, 200")
            blank = Image.new("L", (320, 200))
            ImageDraw.Draw(blank).rectangle((0, 0, 30, 30), fill=255)
            blank.save(path / "checkpoint0.jpg")
            with self.assertRaisesRegex(ValueError, "blank"):
                checkpoints(path, "320, 200")

    def test_separate_build_clock(self):
        raw = fixture("Optimized")
        host = [
            dict(
                utcMs=i,
                privateBytes=1,
                workingSetBytes=1,
                idleTicks=i * 4,
                totalTicks=i * 10,
                cpuTicks=i,
            )
            for i in range(1000, raw["endMs"], 100)
        ]
        builds = [dict(utcMs=r["utcMs"], endMs=r["utcMs"] + 5, busy=0) for r in host]
        self.assertEqual(process_cost(raw, host, builds)["other_cpu_pct"], 50)
        with self.assertRaisesRegex(ValueError, "missing build evidence"):
            process_cost(raw, host)
        with self.assertRaisesRegex(ValueError, "missing process samples"):
            process_cost(raw, host, builds[:4] + builds[8:])
        with self.assertRaisesRegex(ValueError, "busy host"):
            process_cost(raw, host, [dict(utcMs=960, endMs=1000, busy=1), *builds])
        builds[2]["busy"] = 1
        with self.assertRaisesRegex(ValueError, "busy host"):
            process_cost(raw, host, builds)
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            path = Path(tmp)
            (path / "builds-test.csv").write_text("utcMs,endMs,busy\n100,600,0\n")
            with self.assertRaisesRegex(ValueError, "invalid build samples"):
                read_builds(path, "test")

    def test_driver_snapshots(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            path = Path(tmp)
            driver = path / "driver"
            driver.mkdir()
            entries = []
            for name in ("residency.js", "residency.luau", "residency_host.ps1"):
                data = name.encode()
                (driver / name).write_bytes(data)
                entries.append(
                    {
                        "Path": "C:\\scripts\\" + name,
                        "Hash": hashlib.sha256(data).hexdigest(),
                    }
                )
            (path / "scripts.json").write_text(json.dumps(entries))
            self.assertEqual(len(drivers(path)), 3)
            (driver / "residency.js").write_bytes(b"edited")
            with self.assertRaisesRegex(ValueError, "driver changed"):
                drivers(path)

    def test_autosaves_only_between_blocks(self):
        gaps = [(100, 160), (250, 300)]
        events = [
            {"start": i % 2 == 0, "utcMs": t}
            for i, t in enumerate([110, 125, 280, 290])
        ]
        self.assertEqual(autosave_spans(events, gaps), [15, 10])
        self.assertEqual(
            autosave_spans(
                events + [{"start": True, "utcMs": 321}, {"start": False, "utcMs": 350}],
                gaps + [(320, 370)],
            ),
            [15, 10, 29],
        )
        for invalid in [events[:2], events + events[:2], events[::-1]]:
            with self.assertRaises(ValueError):
                autosave_spans(invalid, gaps)
        for i, t in [(0, 100), (1, 160), (2, 240), (3, 301), (3, 270)]:
            bad = copy.deepcopy(events)
            bad[i]["utcMs"] = t
            with self.assertRaises(ValueError):
                autosave_spans(bad, gaps)

    def test_ranges_preserve_absent_switches(self):
        trials = [{"n": 2, "ms": 4}, {"n": 0}, {"n": 1, "ms": 3}]
        summary = aggregate(trials)
        self.assertEqual(summary["range"], {"n": [0, 2]})
        self.assertEqual(summary["median"], {"n": 1})
        self.assertEqual(summary["trials"], trials)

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
