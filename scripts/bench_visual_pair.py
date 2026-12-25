"""Alternate two Windows/Linux BRC builds on the same production mobile jobs."""

import argparse
import json
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from bench_mobile import ROOT, _deadline, _reap, _sample
from mobile_suite import packet_cost, require, sha


def convert(exe, job, scratch, *, timeout=600):
    with tempfile.TemporaryDirectory(dir=scratch) as cwd:
        cmd = [
            exe,
            "optimize",
            job["source"],
            "--target",
            "roblox-mobile",
            "--brief",
            "--json",
        ]
        start = time.perf_counter_ns()
        with subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE) as proc:
            with _deadline(proc, timeout):
                raw = proc.stdout.read()
                code, usage = _reap(proc)
            reply = json.loads(raw)
            elapsed = (time.perf_counter_ns() - start) / 1e6
            sample = _sample(proc, usage, raw, elapsed)
        require(code == reply["exit"] == 0, f"fit failed for {job['id']}")
        row = reply["result"]["selected"]
        path = Path(cwd) / row["module"]
        actual, digest = packet_cost(path)
        require(actual == row["actual"], "incorrect resource counts")
        require(
            sha(path) == job["module_sha256"] and digest == job["packet_sha256"],
            f"artifact changed for {job['id']}",
        )
        return sample, dict(actual, module_bytes=path.stat().st_size)


def compare(paths, rounds, scratch):
    require(rounds >= 2 and rounds % 2 == 0, "use an even number of rounds")
    jobs = {}
    report = {"rounds": rounds, "binaries": {}, "rows": {}}
    for label, (exe, screen) in paths.items():
        source = json.loads((screen / "lights.json").read_bytes())
        jobs[label] = {r["id"]: r for r in source}
        require(len(jobs[label]) == len(source) > 0, "duplicate or missing rows")
        report["binaries"][label] = sha(exe)
    require(jobs["before"].keys() == jobs["after"].keys(), "corpus mismatch")
    for key, job in jobs["before"].items():
        other = jobs["after"][key]
        require(
            job["source"] == other["source"]
            and job["source_sha256"]
            == other["source_sha256"]
            == sha(Path(job["source"])),
            f"input changed for {key}",
        )
        report["rows"][key] = {"source_sha256": job["source_sha256"]}
    for i in range(rounds):
        for j, (key, row) in enumerate(report["rows"].items()):
            for label in ("after", "before") if (i + j) % 2 else ("before", "after"):
                job = jobs[label][key]
                sample, size = convert(paths[label][0], job, scratch)
                group = row.setdefault(
                    label,
                    {"module_sha256": job["module_sha256"], "cost": size, "trials": []},
                )
                require(group["cost"] == size, "costs changed")
                group["trials"].append(sample)
            print(
                i + 1,
                key,
                *(row[v]["trials"][-1]["wall_ms"] for v in paths),
                flush=True,
            )
    for label, (exe, _) in paths.items():
        require(sha(exe) == report["binaries"][label], "compiler changed")
        for key, row in report["rows"].items():
            require(
                sha(Path(jobs[label][key]["source"])) == row["source_sha256"],
                "source changed",
            )
            group = row[label]
            for field in ("wall_ms", "peak_bytes"):
                group[field] = statistics.median(t[field] for t in group["trials"])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("before", "after"):
        parser.add_argument(name, type=Path)
        parser.add_argument(name + "_screen", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--rounds", type=int, default=4)
    args = parser.parse_args()
    require(not args.out.exists(), "use a fresh report path")
    directory = ROOT / ".local"
    directory.mkdir(exist_ok=True)
    data = compare(
        {
            "before": (args.before.resolve(), args.before_screen),
            "after": (args.after.resolve(), args.after_screen),
        },
        args.rounds,
        directory,
    )
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(data, file, indent=2, allow_nan=False)
        file.write("\n")
