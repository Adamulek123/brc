"""Generate the test order or validate and summarize complete independent Studio trials."""

import argparse
import hashlib
import itertools
import json
import math
import re
from collections import defaultdict
from pathlib import Path
from statistics import median


def plan():
    rows = []
    modes = [
        "Original",
        "OriginalPrecise",
        "Optimized",
        "OptimizedPrecise",
        "Runtime",
        "Low",
        "Medium",
        "High",
        "Auto",
    ]
    subset = ["Optimized", "Runtime", "High"]
    cells = [
        (100, 3, modes),
        (1, 1, subset),
        (3, 3, subset),
        (100, 1, subset),
        (1000, 3, modes),
    ]
    for block in range(3):
        for count, distinct, options in cells[block:] + cells[:block]:
            shift = len(options) * block // 3
            order = options[shift:] + options[:shift]
            for mode in order:
                rows.append(
                    {
                        "index": len(rows),
                        "block": block,
                        "mode": mode,
                        "count": count,
                        "distinct": distinct,
                        "source": "Original" if mode.startswith("Original") else "High",
                        "fidelity": "Precise"
                        if mode.endswith("Precise")
                        else "Automatic",
                    }
                )
    return rows


def require(condition, message):
    if not condition:
        raise ValueError(message)


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p / 100) - 1]


def validate(raw, spec):
    require(
        raw.get("complete") is True and "failure" not in raw and raw["spec"] == spec,
        "failed or wrong trial",
    )
    require(
        raw["graphics"] == "Level10" and re.fullmatch(r"[a-f0-9]{32}", raw["session"]),
        "profile",
    )
    require(
        re.fullmatch(r"[1-9]\d{2,4}, [1-9]\d{2,4}", raw["viewport"]) and raw["version"],
        "viewport",
    )
    mode, count = spec["mode"], spec["count"]
    fixed = mode in ("High", "Medium", "Low")
    extra = ["swap", "after"] if fixed else ["adaptive"] if mode == "Auto" else []
    phases = [
        "base",
        "build",
        "templates",
        "first",
        "settle",
        "route",
        *extra,
        "unmount",
        "warm",
        "repeatRoute",
        "cleanup",
    ]
    events = raw["events"]
    starts = [events[k] for k in phases]
    require(
        set(events) == set(phases)
        and all(math.isfinite(x) and x >= 0 for x in starts)
        and all(a < b for a, b in itertools.pairwise(starts)),
        "bad phase timing",
    )
    swap_target = "Low" if mode == "High" else "High"
    for phase in ["settle", "repeatRoute", *extra[-1:]]:
        expected = swap_target if phase == "after" else mode
        actual = raw[phase + "Tier"]
        require(
            raw[phase + "Count"] == count
            and (
                actual in ("Low", "Medium", "High")
                if mode == "Auto"
                else actual == expected
            ),
            "incomplete placements or wrong tier",
        )
    groups = defaultdict(list)
    last, order = 0, -1
    for row in raw["frames"]:
        require(
            len(row) == 14
            and all(
                type(v) in (float, int) and math.isfinite(v) and v >= 0
                for v in row[1:12] + row[13:]
            ),
            "bad sample",
        )
        phase = row[0]
        index = phases.index(phase)
        if fixed and phase in ("settle", "route", "swap", "after", "repeatRoute"):
            expected = swap_target if phase in ("swap", "after") else mode
            require(row[12] == expected, "wrong fixed tier in " + phase)
        require(
            index >= order and row[1] > last and min(row[2:5]) > 0,
            "disordered or empty frame",
        )
        require(
            events[phase] <= row[1]
            and (index + 1 == len(phases) or row[1] <= starts[index + 1]),
            "frame outside phase",
        )
        last, order = row[1], index
        groups[phase].append(row)
    require(abs((raw["endMs"] - raw["startMs"]) / 1000 - last) < 2, "wrong clock span")
    for phase, minimum in {
        "base": 18,
        "templates": 22,
        "first": 1,
        "settle": 14,
        "route": 90,
        "unmount": 14,
        "warm": 1,
        "repeatRoute": 60,
        "cleanup": 29,
        **({"swap": 1, "after": 19} if fixed else {}),
        **({"adaptive": 720} if mode == "Auto" else {}),
    }.items():
        require(len(groups[phase]) >= minimum, "missing frames in " + phase)
    for phase in ("base", "templates", "unmount", "cleanup"):
        samples = groups[phase] if phase == "base" else groups[phase][-10:]
        require(max(r[8] for r in samples) < 256, "stale geometry in " + phase)
    for phase in ("route", "repeatRoute", *extra[-1:]):
        # Ignore the same pipeline settling frames in validation and statistics.
        groups[phase] = groups[phase][5:]
        samples = groups[phase]
        require(
            min(r[8] for r in samples) > 256
            and min(r[9] for r in samples) > 0
            and median(r[11] for r in samples) > 0,
            "missing render in " + phase,
        )
    if fixed:
        before, after = [
            median(r[8] for r in groups[p][-8:]) for p in ("route", "after")
        ]
        require((before > after if mode == "High" else before < after), "stale swap")
    return groups


def summarize(raw, spec):
    groups = validate(raw, spec)
    base = median(r[4] for r in groups["base"])
    events = raw["events"]
    result = {
        "build_ms": 1000 * (events["templates"] - events["build"]),
        "first_ms": 1000 * (events["settle"] - events["first"]),
        "remount_ms": 1000 * (events["repeatRoute"] - events["warm"]),
        "peak_delta_mb": max(r[4] for r in raw["frames"]) - base,
    }
    for phase in ["templates", "route", "cleanup"]:
        result[phase + "_delta_mb"] = median(r[4] for r in groups[phase][-10:]) - base
    for phase in ["base", "first", "route", "swap", "adaptive", "repeatRoute"]:
        if phase not in groups:
            continue
        samples = groups[phase]
        for p in [50, 95, 99, 100]:
            result[f"{phase}_p{p}_ms"] = percentile([r[2] for r in samples], p)
        result[phase + "_triangles"] = median(r[8] for r in samples)
        result[phase + "_gpu_ms"] = median(r[11] for r in samples)
        result[phase + "_over50ms"] = sum(r[2] > 50 for r in samples)
    if "swap" in events:
        result["swap_ms"] = 1000 * (events["after"] - events["swap"])
    if "adaptive" in events:
        for key, mounting, phases in (
            ("adaptive", "first", ("settle", "route", "adaptive")),
            ("remount", "warm", ("repeatRoute",)),
        ):
            previous = "Medium"
            changes = 0
            for frame in raw["frames"]:
                # The controller can be absent while the mount itself yields.
                if frame[0] in phases or (frame[0] == mounting and frame[12] != "-"):
                    require(
                        frame[12] in ("Low", "Medium", "High"),
                        "unknown controller tier",
                    )
                    changes += previous != frame[12]
                    previous = frame[12]
            require(
                previous == raw[phases[-1] + "Tier"],
                "inconsistent final controller tier in " + key,
            )
            result[key + "_changes"] = changes
            result[key + "_final"] = {"Low": 1, "Medium": 2, "High": 3}[previous]
    return result


def report(directory):
    inputs = json.loads((directory / "inputs.json").read_bytes())
    require(
        hashlib.sha256((directory / "Benchmark.rbxlx").read_bytes()).hexdigest()
        == inputs["place"],
        "place changed",
    )
    expected = plan()
    require(
        json.loads((directory / "plan.json").read_bytes()) == expected, "plan changed"
    )
    sessions, cells = {}, defaultdict(list)
    profile, previous = None, 0
    for spec in expected:
        raw = json.loads((directory / "raw" / f"{spec['index']}.json").read_bytes())
        require(
            raw["place"] == inputs["place"] and raw["startMs"] > previous,
            "wrong input or trial order",
        )
        previous = raw["endMs"]
        key = (raw["viewport"], raw["version"], raw["graphics"])
        profile = profile or key
        require(key == profile, "profile changed")
        require(
            sessions.setdefault(spec["block"], raw["session"]) == raw["session"],
            "session changed",
        )
        label = f"{spec['count']}/{spec['distinct']}/{spec['mode']}"
        cells[label].append(summarize(raw, spec))
    require(
        len(set(sessions.values())) == 1, "batch trials in one owned Studio session"
    )
    return {
        "profile": profile,
        "sessions": sessions,
        "inputs": inputs,
        "cells": {
            name: {
                "trials": trials,
                "median": {k: median(t[k] for t in trials) for k in trials[0]},
            }
            for name, trials in cells.items()
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    if args.plan:
        with (args.directory / "plan.json").open("x") as f:
            json.dump(plan(), f, indent=2)
    else:
        print(json.dumps(report(args.directory), indent=2))
