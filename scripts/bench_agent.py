"""Measure round trips, response sizes and parsing on public GLBs or evaluated poses."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
import timeit

from test_direct import jobs


def check_result(folder, job, row):
    root = folder / "runs" / job["name"]
    manifest = json.loads((root / "manifest.json").read_bytes())
    snapshot = "direct_glb" not in job
    fields = ("scored",) if snapshot else ("game_module", "gate_passed")
    for key in ("evidence", "studio_key", "triangles", *fields):
        if row[key] != manifest[key]:
            raise RuntimeError(f"reply differs from manifest at {key}")
    stable = {k: v for k, v in manifest.items() if not k.endswith("_ms")}
    files = {str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest()
             for f in root.rglob("*") if f.is_file() and f.name != "manifest.json"}
    required = {"Benchmark.rbxlx", "model/1.png", "model/1.json"} if snapshot else {"Scene.rbxmx"}
    if not required.issubset(Path(name).as_posix() for name in files):
        raise RuntimeError("incomplete evidence")
    return stable, files


def consume(replies):
    results = [json.loads(raw)["result"] for raw in replies]
    batch = results[0] if "jobs" in results[0] else None
    rows = batch["jobs"] if batch else results
    return (batch["gate_passed"] if batch else None,
            [(j["evidence"], j["studio_key"], j.get("gate_passed"), j.get("scored")) for j in rows])


def snapshots():
    cases = {case["id"]: case["frames"] for case in json.loads(Path("cases.json").read_bytes())}
    batch = []
    for case in ("dropped", "wingbeat", "sneaker", "roadster", "comet", "rig_run"):
        root = Path("fixtures", case).resolve(strict=True)
        for frame in cases[case][:2]:
            job = dict(name=f"{case}-{frame}", input=str(root / f"{frame}.json"))
            if (root / "albedo.png").is_file():
                job["albedo"] = str(root / "albedo.png")
            batch.append(job)
    return batch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--repeat", type=int, default=7)
    parser.add_argument("--snapshots", action="store_true", help="use 12 tracked mesh poses")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    modes = ("file", "inline", "brief")
    if args.snapshots:
        batch = snapshots()
        modes = ("individual", *modes)
    else:
        batch = jobs("profile", lean=True)
        for job in batch:
            job.update(input=str(Path(job["input"]).resolve(strict=True)), atlas_size=64)
        batch.extend(dict(j, name=j["name"] + "-again") for j in batch[:2])
    samples = {mode: [] for mode in modes}
    oracle = None
    with tempfile.TemporaryDirectory(dir=Path.cwd().resolve()) as temp, subprocess.Popen(
        [binary, "--worker"], cwd=temp, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as worker:
        def send(req):
            worker.stdin.write(json.dumps(req, separators=(",", ":")).encode() + b"\n")
            worker.stdin.flush()
            raw = worker.stdout.readline()
            reply = json.loads(raw)
            if reply["exit"]:
                raise RuntimeError(reply)
            return raw, reply["result"]

        try:
            send({"capabilities": True})
            for i in range(args.repeat):
                for mode in modes[::1 if i % 2 == 0 else -1]:
                    # Separate roots allow identical names, paths and hashes in every trial.
                    with tempfile.TemporaryDirectory(dir=temp) as trial:
                        folder = Path(trial)
                        root = Path(temp, "runs")
                        start = time.perf_counter_ns()
                        req = {"batch": batch}
                        if mode == "file":
                            path = folder / "jobs.json"
                            path.write_bytes(json.dumps(batch, separators=(",", ":")).encode())
                            req = {"batch": str(path)}
                        elif mode == "brief":
                            req["brief"] = True
                        if mode == "individual":
                            replies, rows = zip(*(send(job) for job in batch))
                        else:
                            raw, result = send(req)
                            replies, rows = [raw], result["jobs"]
                        wall = (time.perf_counter_ns() - start) / 1e6
                        if root.resolve() != root or folder.resolve().parent != Path(temp):
                            raise RuntimeError("unexpected scratch path")
                        root.rename(folder / "runs")
                        checks = [check_result(folder, job, row)
                                  for job, row in zip(batch, rows, strict=True)]
                        current = consume(replies), checks
                        if oracle is None:
                            oracle = current
                        elif current != oracle:
                            raise RuntimeError(f"output drift on {mode} trial {i}")
                        decode = timeit.timeit(lambda: consume(replies), number=500) * 2000
                        size = sum(len(raw.rstrip(b"\r\n")) for raw in replies)
                        samples[mode].append(dict(wall_ms=wall, reply_bytes=size,
                                                  decode_us=decode, requests=len(replies)))
        finally:
            worker.stdin.close()
    if worker.returncode:
        raise RuntimeError(f"worker exited with {worker.returncode}")
    medians = {mode: {key: statistics.median(row[key] for row in rows) for key in rows[0]}
               for mode, rows in samples.items()}
    print(json.dumps(dict(jobs=len(batch), medians=medians, samples=samples), indent=2))


if __name__ == "__main__":
    main()
