"""Measure agent round trips, reply sizes and parsing on fresh public GLB builds."""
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
    for key in ("evidence", "game_module", "studio_key", "gate_passed", "triangles"):
        if row[key] != manifest[key]:
            raise RuntimeError(f"reply differs from manifest at {key}")
    stable = {k: v for k, v in manifest.items() if not k.endswith("_ms")}
    files = {str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest()
             for f in root.rglob("*") if f.is_file() and f.name != "manifest.json"}
    if "Scene.rbxmx" not in files:
        raise RuntimeError("missing game module")
    return stable, files


def consume(raw):
    result = json.loads(raw)["result"]
    return result["gate_passed"], [(j["evidence"], j["studio_key"], j["gate_passed"])
                                    for j in result["jobs"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--repeat", type=int, default=7)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    batch = jobs("profile", lean=True)
    for job in batch:
        job.update(input=str(Path(job["input"]).resolve(strict=True)), atlas_size=64)
    batch.extend(dict(j, name=j["name"] + "-again") for j in batch[:2])
    modes = ("file", "inline", "brief")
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
                        raw, result = send(req)
                        wall = (time.perf_counter_ns() - start) / 1e6
                        if root.resolve() != root or folder.resolve().parent != Path(temp):
                            raise RuntimeError("unexpected scratch path")
                        root.rename(folder / "runs")
                        checks = [check_result(folder, job, row)
                                  for job, row in zip(batch, result["jobs"], strict=True)]
                        current = consume(raw), checks
                        if oracle is None:
                            oracle = current
                        elif current != oracle:
                            raise RuntimeError(f"output drift on {mode} trial {i}")
                        decode = timeit.timeit(lambda: consume(raw), number=500) * 2000
                        samples[mode].append(dict(wall_ms=wall, reply_bytes=len(raw.rstrip(b"\r\n")),
                                                  decode_us=decode))
        finally:
            worker.stdin.close()
    if worker.returncode:
        raise RuntimeError(f"worker exited with {worker.returncode}")
    medians = {mode: {key: statistics.median(row[key] for row in rows) for key in rows[0]}
               for mode, rows in samples.items()}
    print(json.dumps(dict(jobs=len(batch), medians=medians, samples=samples), indent=2))


if __name__ == "__main__":
    main()
