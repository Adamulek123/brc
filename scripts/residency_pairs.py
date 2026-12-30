"""Plan or audit four counterbalanced pairs of fresh Studio Edit processes."""

import argparse
import hashlib
import itertools
import json
from datetime import datetime
from pathlib import Path
from statistics import median

import residency_report as report
from residency_report import require


def plan():
    return [
        dict(
            index=i,
            block=i // 2,
            mode="Optimized" if arm == "A" else "Auto",
            count=1000,
            distinct=3,
            source="High",
            fidelity="Automatic",
        )
        for i, arm in enumerate("ABBABAAB")
    ]


def read(path):
    return json.loads(path.read_bytes())


def guard(path, previous, launch):
    samples = read(path)
    receipt = read(path.with_suffix(".json.pass"))
    times = [datetime.fromisoformat(s["utc"]).timestamp() * 1000 for s in samples]
    require(
        len(times) == 6
        and receipt["guard"].lower() == hashlib.sha256(path.read_bytes()).hexdigest()
        and times[-1] <= receipt["passedMs"] < launch
        and previous < times[0]
        and all(a < b for a, b in itertools.pairwise(times))
        and 0 < launch - times[-1] < 30000
        and sum(s["cpu"] for s in samples) <= 6 * 17
        and all(
            0 <= s["cpu"] <= 35
            and 0 <= s["playerCores"] <= 0.30
            and 0 <= s["vmCores"] <= 0.25
            and s["active"] == 0
            for s in samples
        ),
        "failed or stale preflight",
    )


def lifecycle(raw, state, launch, closed, pid):
    session = raw["session"]
    require(
        state["ProcessIds"] == [pid]
        and state["RunId"] == session
        and state["Owner"] == "compiler"
        and state["Place"] == f"Benchmark-{session}.rbxlx"
        and state["BuildHash"].lower() == raw["place"]
        and state["StudioVersion"] == raw["version"],
        "wrong managed session",
    )
    require(40000 <= raw["startMs"] - launch <= 40500, "startup drift")
    require(
        closed["session"] == session
        and closed["processId"] == pid
        and closed["registryEmpty"] is True
        and closed["processExited"] is True
        and raw["endMs"] < closed["closedMs"],
        "unverified process cleanup",
    )


def queues(raw):
    frames = raw["frames"]

    def phase(name):
        return [f for f in frames if f[0] == name]

    require(len(phase("route")) == 90, "wrong route length")
    if raw["spec"]["mode"] == "Optimized":
        require(all(f[12:] == ["-", 0] for f in frames), "unexpected controller")
        return
    require(
        raw["settleTier"] == raw["repeatRouteTier"] == "Medium"
        and raw["adaptiveTier"] == "High",
        "wrong mounted tiers",
    )

    def sweep(rows, tier):
        require(
            rows and rows[0][13] <= 5 and rows[-1][13] == 1001
            and all(f[12] == tier for f in rows)
            and all(a[13] <= b[13] for a, b in itertools.pairwise(rows)),
            "incomplete controller sweep",
        )

    def stable(rows, tier):
        require(rows and all(f[12:] == [tier, 1001] for f in rows), "unstable " + tier)

    for name in ("first", "warm"):
        sweep(phase(name), "Medium")
    for name in ("settle", "route", "repeatRoute"):
        stable(phase(name), "Medium")
    observed = phase("adaptive")
    high = next((i for i, f in enumerate(observed) if f[12] == "High"), None)
    require(high is not None, "missing upgrade")
    stable(observed[:high], "Medium")
    sweep(observed[high:], "High")
    stable(observed[-125:], "High")


def stages(raw, host):
    """Align the clocks before taking per-channel medians or sampled maxima."""
    frames, events = raw["frames"], raw["events"]
    idle_start, idle_end = 0.25, 2.25
    require(
        events["base"] <= idle_start and idle_end <= events["build"],
        "idle drift window outside empty phase",
    )

    def window(start, end, reduce=median):
        samples = [
            r for r in host if start <= (r["utcMs"] - raw["sampleMs"]) / 1000 < end
        ]
        rows = [
            (f, m) for f, m in zip(frames, raw["memory"], strict=True)
            if start <= f[1] < end
        ]
        require(len(samples) >= 5 and len(rows) >= 45, "sparse memory window")
        return {
            "private": reduce(s["privateBytes"] for s in samples) / 2**20,
            "ws": reduce(s["workingSetBytes"] for s in samples) / 2**20,
            "studio": reduce(f[4] for f, _ in rows),
            "texture": reduce(m[1] for _, m in rows),
            "instances": reduce(m[4] for _, m in rows),
        }

    def tail(name, count):
        samples = [f for f in frames if f[0] == name][-count:]
        require(len(samples) == count, "short " + name)
        if name in ("templates", "cleanup"):
            require(max(f[8] for f in samples) < 256, "stale geometry in " + name)
        return window(samples[0][1], samples[-1][1] + 0.000001)

    return {
        "idle1": window(idle_start, idle_end),
        "idle": tail("base", 120),
        "templates": tail("templates", 90),
        "initial": tail("route", 80),
        "settled": tail("adaptive", 120),
        "peak": window(events["build"], events["unmount"], max),
        "remount": tail("repeatRoute", 50),
        "end": tail("cleanup", 120),
    }


def compare(rows, stage, metric):
    def delta(row, key):
        data = row["absolute"]
        return data[key][metric] - data["idle"][metric]

    gaps, drift = [], []
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        if a["mode"] == "Auto":
            a, b = b, a
        gaps.append(delta(b, stage) - delta(a, stage))
        drift.append(abs(delta(a, "idle1")) + abs(delta(b, "idle1")))
    direction = None
    for sign, label in ((1, "higher"), (-1, "lower")):
        if len(gaps) == 4 and all(sign * x > y for x, y in zip(gaps, drift)):
            direction = label
    return {"auto_minus_native": gaps, "idle_drift": drift, "auto": direction}


def study(root):
    require(read(root / "plan.json") == plan(), "wrong paired plan")
    place = hashlib.sha256((root / "Benchmark.rbxlx").read_bytes()).hexdigest()
    require(place == read(root / "inputs.json")["place"], "place changed")
    rows, seen, previous = [], set(), 0
    profile = None
    for spec in plan():
        i = spec["index"]
        folder = root / f"trial{i}"
        raw = read(root / "raw" / f"{i}.json")
        result = report.summarize(raw, spec, "Automatic", paired=True)
        queues(raw)
        session = raw["session"]
        require(session not in seen and raw["place"] == place, "reused run or wrong place")
        seen.add(session)
        state = read(folder / "session.json")
        hashes = report.drivers(folder)
        require("residency_pause.ps1" in hashes, "missing paired drivers")
        key = (raw["viewport"], raw["version"], state["Head"], hashes)
        profile = profile or key
        require(key == profile, "profile or driver changed")
        launch = int((folder / "launch.txt").read_bytes())
        guards = sorted(root.glob(f"guard{i}_*.json"))
        require(guards, "missing preflight")
        guard(guards[-1], previous, launch)
        host = report.read_host(root, session)
        scans = report.read_builds(root, session)
        closed = read(folder / "closed.json")
        lifecycle(raw, state, launch, closed, host[0]["pid"])
        previous = closed["closedMs"]
        require(
            int((folder / "saves.txt").read_bytes()) == 0
            and not (root / f"host-{session}.err").read_bytes()
            and not any(s["busy"] for s in scans)
            and all(launch <= trace[0]["utcMs"] <= raw["sampleMs"] - 5000 for trace in (host, scans)),
            "autosave or host activity",
        )
        cost = report.process_cost(raw, host, scans)
        data = stages(raw, host)
        rows.append({
            **spec, "session": session, "launch": launch, "closed": previous,
            "pid": host[0]["pid"], "other_cpu_pct": cost["other_cpu_pct"],
            "images": report.checkpoints(folder, raw["viewport"], paired=True),
            "drain_ms": result.get("adaptive_max_drain_ms"),
            "absolute": data,
            "delta": {
                name: {k: v - data["idle"][k] for k, v in values.items()}
                for name, values in data.items()
            },
        })
    return {
        "place": place, "profile": profile, "trials": rows,
        "pairs": {
            name: {metric: compare(rows, name, metric) for metric in rows[0]["absolute"][name]}
            for name in ("templates", "initial", "settled", "peak", "remount", "end")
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
        print(json.dumps(study(args.directory), indent=2))
