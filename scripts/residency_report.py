"""Generate the test order or validate and summarize complete independent Studio trials."""

import argparse
import csv
import hashlib
import itertools
import json
import math
import re
from collections import defaultdict
from pathlib import Path, PureWindowsPath
from statistics import median

from PIL import Image, ImageChops, ImageStat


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


def interval_audit(raw):
    """Keep long frames from both clocks, including settling and destruction."""
    phases = {}
    stalls = []
    frames = raw["frames"]
    for phase in raw["events"]:
        samples = [f for f in frames if f[0] == phase]
        phases[phase] = {"samples": len(samples)}
        if not samples:
            continue
        for col, clock in [(2, "render"), (3, "wall")]:
            times = [f[col] for f in samples]
            phases[phase][clock + "_max_ms"] = max(times)
            phases[phase][clock + "_over50ms"] = sum(x > 50 for x in times)
    for i, f in enumerate(frames):
        if max(f[2], f[3]) > 50:
            stalls.append(
                dict(frame=i, phase=f[0], seconds=f[1], render_ms=f[2], wall_ms=f[3])
            )
    return {
        "warmup_ms": raw["sampleMs"] - raw["startMs"],
        "phases": phases,
        "stalls": stalls,
    }


def adaptive_periods(raw):
    """Describe the observation window without crediting mixed detail to one tier."""
    groups = defaultdict(list)
    count = raw["spec"]["count"]
    previous, settling = None, 0
    for frame in raw["frames"]:
        if frame[0] != "adaptive":
            continue
        tier, cursor = frame[12:14]
        if cursor <= count:
            label = "transition"
            previous = None
        else:
            if previous != tier:
                settling = 5
            previous = tier
            label = "settling" if settling else tier
            settling = max(0, settling - 1)
        groups[label].append(frame)
    return {
        label: {
            "frames": len(rows),
            "wall_seconds": sum(r[3] for r in rows) / 1000,
            "gpu_ms": median(r[11] for r in rows),
            "triangles": median(r[8] for r in rows),
            "p95_ms": percentile([r[2] for r in rows], 95),
        }
        for label, rows in groups.items()
    }


def validate(raw, spec, graphics="Level10", *, paired=False):
    require(
        raw.get("complete") is True and "failure" not in raw and raw["spec"] == spec,
        "failed or wrong trial",
    )
    require(
        graphics in ("Level10", "Automatic")
        and raw["graphics"] == graphics
        and not raw.get("changed")
        and re.fullmatch(r"[a-f0-9]{32}", raw["session"]),
        "profile",
    )
    require(
        re.fullmatch(r"[1-9]\d{2,4}, [1-9]\d{2,4}", raw["viewport"]) and raw["version"],
        "viewport",
    )
    mode, count = spec["mode"], spec["count"]
    fixed = mode in ("High", "Medium", "Low")
    observe = paired or mode == "Auto"
    extra = ["swap", "after"] if fixed else ["adaptive"] if observe else []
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
        if (fixed or mode == "Auto") and row[12] != "-":
            require(
                type(row[13]) is int and 1 <= row[13] <= count + 1,
                "invalid controller cursor",
            )
        require(
            index >= order
            and row[1] > last
            and min(row[2:5]) > 0
            and abs((row[1] - last) * 1000 - row[3]) < 0.1,
            "disordered or empty frame",
        )
        require(
            events[phase] <= row[1]
            and (index + 1 == len(phases) or row[1] <= starts[index + 1]),
            "frame outside phase",
        )
        last, order = row[1], index
        groups[phase].append(row)
    require(
        raw["startMs"] <= raw["sampleMs"] < raw["endMs"]
        and abs((raw["endMs"] - raw["startMs"]) / 1000 - last) < 2
        and abs((raw["endMs"] - raw["sampleMs"]) / 1000 - last) < 0.5,
        "wrong clock span",
    )
    require(
        len(raw["memory"]) == len(raw["frames"])
        and all(
            len(sample) == 6
            and all(
                type(v) in (float, int) and math.isfinite(v) and v >= 0 for v in sample
            )
            and sample[4] > 0
            for sample in raw["memory"]
        ),
        "missing or invalid memory samples",
    )
    for phase, minimum in {
        "base": 358 if paired else 18,
        "templates": 118 if paired else 22,
        "first": 1,
        "settle": 14,
        "route": 90,
        "unmount": 14,
        "warm": 1,
        "repeatRoute": 60,
        "cleanup": 239 if paired else 29,
        **({"swap": 1, "after": 19} if fixed else {}),
        **({"adaptive": 960 if paired else 720} if observe else {}),
    }.items():
        require(len(groups[phase]) >= minimum, "missing frames in " + phase)
    if fixed or mode == "Auto":
        # Match check() in the driver before trimming pipeline settling frames.
        checkpoints = [("settle", 0), ("repeatRoute", -1)]
        checkpoints.append(("after", 0) if fixed else ("adaptive", -1))
        for phase, index in checkpoints:
            require(
                groups[phase][index][13] == count + 1,
                "unfinished controller switch in " + phase,
            )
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


def summarize(raw, spec, graphics="Level10", *, paired=False):
    groups = validate(raw, spec, graphics, paired=paired)
    base = median(r[4] for r in groups["base"])
    events = raw["events"]
    result = {
        "base_mb": base,
        "build_ms": 1000 * (events["templates"] - events["build"]),
        "first_ms": 1000 * (events["settle"] - events["first"]),
        "remount_ms": 1000 * (events["repeatRoute"] - events["warm"]),
        "peak_delta_mb": max(r[4] for r in raw["frames"]) - base,
        "route_peak_delta_mb": max(r[4] for r in groups["route"]) - base,
    }
    result["build_first_ms"] = result["build_ms"] + result["first_ms"]
    for phase in ["templates", "route", "cleanup"]:
        result[phase + "_delta_mb"] = median(r[4] for r in groups[phase][-10:]) - base
    for column, name in [(1, "dynamic_texture_mb"), (4, "instances")]:
        for phase in ("base", "route", "cleanup"):
            result[phase + "_" + name] = median(
                sample[column]
                for frame, sample in zip(raw["frames"], raw["memory"], strict=True)
                if frame[0] == phase
            )
    for phase in ["base", "first", "route", "swap", "warm", "repeatRoute"]:
        if phase not in groups:
            continue
        samples = groups[phase]
        for p in [50, 95, 99, 100]:
            result[f"{phase}_p{p}_ms"] = percentile([r[2] for r in samples], p)
        result[phase + "_triangles"] = median(r[8] for r in samples)
        result[phase + "_triangles_min"] = min(r[8] for r in samples)
        result[phase + "_triangles_max"] = max(r[8] for r in samples)
        result[phase + "_gpu_ms"] = median(r[11] for r in samples)
        result[phase + "_cpu_ms"] = median(r[10] for r in samples)
        result[phase + "_gpu_p95_ms"] = percentile([r[11] for r in samples], 95)
        result[phase + "_over50ms"] = sum(r[2] > 50 for r in samples)
    if "swap" in events:
        result["swap_ms"] = 1000 * (events["after"] - events["swap"])
    if spec["mode"] == "Auto":
        # Stability covers the full route, including the five frames omitted from timings.
        route = (f for f in raw["frames"] if f[0] == "route")
        result["route_stable_medium"] = int(
            all(f[12] == "Medium" and f[13] > spec["count"] for f in route)
        )
        for key, mounting, phases in (
            ("adaptive", "first", ("settle", "route", "adaptive")),
            ("remount", "warm", ("repeatRoute",)),
        ):
            previous = "Medium"
            changes = 0
            completed = 0
            requested_at = None
            latencies = []
            for frame in raw["frames"]:
                # The controller can be absent while the mount itself yields.
                if frame[0] in phases or (frame[0] == mounting and frame[12] != "-"):
                    require(
                        frame[12] in ("Low", "Medium", "High"),
                        "unknown controller tier",
                    )
                    if previous != frame[12]:
                        changes += 1
                        requested_at = frame[1]
                    if requested_at is not None and frame[13] > spec["count"]:
                        completed += 1
                        latencies.append(1000 * (frame[1] - requested_at))
                        requested_at = None
                    previous = frame[12]
            require(
                previous == raw[phases[-1] + "Tier"],
                "inconsistent final controller tier in " + key,
            )
            result[key + "_changes"] = changes
            require(requested_at is None, "unfinished controller switch")
            result[key + "_drained"] = completed
            if latencies:
                result[key + "_max_drain_ms"] = max(latencies)
            result[key + "_final"] = {"Low": 1, "Medium": 2, "High": 3}[previous]
            result[key + "_seconds"] = (
                events["unmount" if key == "adaptive" else "cleanup"] - events[mounting]
            )
    return result


def read_host(directory, session):
    with (directory / f"host-{session}.csv").open() as source:
        rows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(source)]
    require(
        rows
        and len({r["pid"] for r in rows}) == 1
        and all(
            r["pid"] > 0 and min(r["privateBytes"], r["workingSetBytes"]) > 0
            for r in rows
        )
        and all(a["utcMs"] < b["utcMs"] for a, b in itertools.pairwise(rows)),
        "invalid Studio process samples",
    )
    return rows


def covered(raw, host):
    samples = [r for r in host if raw["startMs"] <= r["utcMs"] <= raw["endMs"]]
    require(
        samples
        and samples[0]["utcMs"] - raw["startMs"] < 300
        and raw["endMs"] - samples[-1]["utcMs"] < 300
        and all(b["utcMs"] - a["utcMs"] < 500 for a, b in itertools.pairwise(samples)),
        "missing process samples",
    )
    start = raw["sampleMs"]
    require(
        any(start <= r["utcMs"] < start + 300 for r in samples),
        "missing process samples",
    )
    return samples


def read_builds(directory, session):
    with (directory / f"builds-{session}.csv").open() as source:
        rows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(source)]
    require(
        rows
        and all(0 <= r["endMs"] - r["utcMs"] < 500 for r in rows)
        and all(a["endMs"] < b["utcMs"] for a, b in itertools.pairwise(rows)),
        "invalid build samples",
    )
    return rows


def process_cost(raw, host, builds=None):
    samples = covered(raw, host)
    if "busy" in samples[0]:
        require(not any(r["busy"] for r in samples), "busy host")
    else:
        require(builds is not None, "missing build evidence")
        scans = covered(raw, builds)
        require(
            not any(r["busy"] for r in scans)
            and not any(
                r["busy"] and r["utcMs"] < raw["startMs"] <= r["endMs"]
                for r in builds
            ),
            "busy host",
        )
    start = raw["sampleMs"]
    samples = [r for r in samples if r["utcMs"] >= start]
    result = {}
    events = raw["events"]
    route_end = next(k for k in ("adaptive", "swap", "unmount") if k in events)
    for col, key in [("privateBytes", "private"), ("workingSetBytes", "working_set")]:
        for phase, end in [("base", "build"), ("route", route_end), ("cleanup", None)]:
            values = [
                r[col]
                for r in samples
                if events[phase] <= (r["utcMs"] - start) / 1000
                < (events[end] if end else math.inf)
            ]
            require(values, "no process sample for " + phase)
            result[f"{phase}_{key}_mib"] = median(values) / 2**20
            if phase == "route":
                result[f"route_peak_{key}_mib"] = max(values) / 2**20
        result[f"peak_{key}_mib"] = max(r[col] for r in samples) / 2**20
        for phase in ("route", "cleanup"):
            result[f"{phase}_{key}_delta_mib"] = (
                result[f"{phase}_{key}_mib"] - result[f"base_{key}_mib"]
            )
    total, idle, studio = (
        samples[-1][k] - samples[0][k] for k in ("totalTicks", "idleTicks", "cpuTicks")
    )
    require(total > 0 and 0 <= idle <= total and studio >= 0, "bad host CPU sample")
    result["other_cpu_pct"] = 100 * (total - idle - studio) / total
    return result


def checkpoints(directory, viewport, *, paired=False):
    width, height = map(int, viewport.split(", "))
    previous = None
    hashes = []
    for i in range(2 if paired else 4):
        paths = list(directory.glob(f"checkpoint{i}.*"))
        require(len(paths) == 1, "missing or ambiguous checkpoint")
        path = paths[0]
        hashes.append(hashlib.sha256(path.read_bytes()).hexdigest())
        with Image.open(path) as image:
            w, h = image.size
            require(
                w == min(1920, width) and abs(h - height * w / width) <= 1,
                "wrong capture size",
            )
            # Ignore editor widgets at the edge. Alternate front and rear each block.
            center = image.crop((w // 8, h // 4, 7 * w // 8, 3 * h // 4)).convert("L")
        require(ImageStat.Stat(center).stddev[0] > 10, "blank checkpoint")
        if previous is not None:
            delta = ImageChops.difference(center, previous)
            require(ImageStat.Stat(delta).mean[0] > 2, "stale checkpoint")
        previous = center
    return hashes


def drivers(directory):
    entries = json.loads((directory / "scripts.json").read_bytes())
    hashes = {}
    for entry in entries:
        name = PureWindowsPath(entry["Path"]).name
        require(
            re.fullmatch(r"residency(?:_[a-z]+)?\.(?:js|luau|ps1)", name)
            and name not in hashes,
            "unexpected driver",
        )
        data = (directory / "driver" / name).read_bytes()
        hashes[name] = hashlib.sha256(data).hexdigest()
        require(hashes[name] == entry["Hash"].lower(), "driver changed")
    core = {"residency.js", "residency.luau", "residency_host.ps1"}
    batch = {"residency_batch.js", "residency_checkpoint.luau"}
    aligned = core | batch | {"residency_pause.ps1"}
    require(set(hashes) in (core, core | batch, aligned), "incomplete driver manifest")
    return hashes


def autosave_spans(events, gaps):
    require(
        len(gaps) in (2, 3) and len(events) == 2 * len(gaps),
        "missing autosave evidence",
    )
    spans = []
    for i, (start, end) in enumerate(gaps):
        begin, finish = events[2 * i : 2 * i + 2]
        require(
            begin["start"] is True
            and finish["start"] is False
            and start < begin["utcMs"] < finish["utcMs"] < end,
            "autosave outside block gap",
        )
        spans.append(finish["utcMs"] - begin["utcMs"])
    return spans


def aggregate(trials):
    # A missing drain duration means no completed switch. Never impute zero.
    keys = [k for k in trials[0] if all(k in t for t in trials)]
    values = {k: [t[k] for t in trials] for k in keys}
    return {
        "trials": trials,
        "range": {k: [min(v), max(v)] for k, v in values.items()},
        "median": {k: median(v) for k, v in values.items()},
    }


def report(directory, graphics="Level10"):
    inputs = json.loads((directory / "inputs.json").read_bytes())
    require(
        hashlib.sha256((directory / "Benchmark.rbxlx").read_bytes()).hexdigest()
        == inputs["place"],
        "place changed",
    )
    expected = plan()
    state = json.loads((directory / "session.json").read_bytes())
    require(
        json.loads((directory / "plan.json").read_bytes()) == expected, "plan changed"
    )
    sessions, cells, audits, gaps = {}, defaultdict(list), {}, []
    profile, previous, host, builds = None, 0, None, None
    for spec in expected:
        raw = json.loads((directory / "raw" / f"{spec['index']}.json").read_bytes())
        require(
            raw["place"] == inputs["place"] and raw["startMs"] > previous,
            "wrong input or trial order",
        )
        if spec["index"] in ((25, 40, 60) if builds is not None else (27, 54)):
            gaps.append((previous, raw["startMs"]))
        previous = raw["endMs"]
        key = (raw["viewport"], raw["version"], raw["graphics"])
        profile = profile or key
        require(key == profile, "profile changed")
        require(
            sessions.setdefault(spec["block"], raw["session"]) == raw["session"],
            "session changed",
        )
        label = f"{spec['count']}/{spec['distinct']}/{spec['mode']}"
        try:
            summary = summarize(raw, spec, graphics)
            if host is None:
                host = read_host(directory, raw["session"])
                if "busy" not in host[0]:
                    builds = read_builds(directory, raw["session"])
                require(
                    state["ProcessIds"] == [host[0]["pid"]]
                    and state["RunId"] == raw["session"]
                    and state["Place"] == f"Benchmark-{raw['session']}.rbxlx"
                    and state["Owner"] == "compiler"
                    and state["BuildHash"].lower() == inputs["place"],
                    "wrong managed session",
                )
            summary.update(process_cost(raw, host, builds))
        except ValueError as exc:
            raise ValueError(f"trial {spec['index']} ({label}): {exc}") from exc
        cells[label].append(summary)
        audit = interval_audit(raw)
        if spec["mode"] == "Auto":
            audit["observation"] = adaptive_periods(raw)
        audits[spec["index"]] = {"label": label, **audit}
    require(
        len(set(sessions.values())) == 1, "batch trials in one owned Studio session"
    )
    hashes = drivers(directory)
    if builds is not None:
        require("residency_pause.ps1" in hashes, "missing autosave driver")
    saves = None
    if "residency_pause.ps1" in hashes:
        saves = autosave_spans(
            json.loads((directory / "autosaves.json").read_bytes()), gaps
        )
    return {
        "profile": profile,
        "sessions": sessions,
        "checkpoints": checkpoints(directory, profile[0]),
        "inputs": inputs,
        "drivers": hashes,
        "segment_gaps_seconds": [(end - start) / 1000 for start, end in gaps],
        "autosave_ms": saves,
        "audits": audits,
        "cells": {name: aggregate(trials) for name, trials in cells.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument(
        "--graphics", choices=["Level10", "Automatic"], default="Level10"
    )
    args = parser.parse_args()
    if args.plan:
        with (args.directory / "plan.json").open("x") as f:
            json.dump(plan(), f, indent=2)
    else:
        print(json.dumps(report(args.directory, args.graphics), indent=2))
