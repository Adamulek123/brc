"""Fresh, hash-locked mobile fit trials. Python 3.11+, no Blender or Studio needed."""

import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from threading import Timer

ROOT = Path(__file__).resolve().parents[1]
POLICY = {
    "triangles": 3000,
    "texture_bytes": 524288,
    "packet_bytes": 1600000,
    "parts": 12,
}


def source(row, revision, fetch):
    name = row["name"]
    path = ROOT / ".local/library/glb" / (name + ".glb")
    if not path.exists() and fetch:
        url = f"https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/{revision}/Models/{name}/glTF-Binary/{name}.glb"
        with urllib.request.urlopen(url, timeout=60) as f:
            data = f.read(32 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError(f"{name} download hash mismatch")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(data)
    if not path.exists():
        raise FileNotFoundError(
            f"{path} missing. Pass --fetch to download pinned public inputs."
        )
    if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
        raise ValueError(f"{name} local hash mismatch")
    return path


@contextmanager
def _deadline(proc, timeout):
    """Cover blocking pipe I/O and the final wait with one deadline."""
    expired = False

    def abort():
        nonlocal expired
        expired = True
        proc.kill()

    timer = Timer(timeout, abort)
    timer.start()
    try:
        yield
    except BaseException:
        proc.kill()
        raise
    finally:
        timer.cancel()
        timer.join()
        if expired:
            proc.wait()
            raise subprocess.TimeoutExpired(proc.args, timeout)


def _reap(proc):
    if sys.platform == "win32":
        return proc.wait(), None
    import os

    _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)
    return proc.returncode, usage


def _finish(proc, timeout=120):
    if sys.platform == "win32":
        try:
            return proc.wait(timeout=timeout), None
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise
    with _deadline(proc, timeout):
        return _reap(proc)


def _sample(proc, usage, raw, wall):
    if sys.platform == "win32":
        from bench import process_memory

        peak = process_memory(proc).peak_ws
    else:
        peak = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    return {"wall_ms": round(wall, 3), "peak_bytes": peak, "reply_bytes": len(raw)}


def invoke_ready(exe, work, request, *, allow_fit_errors=False, timeout=120):
    """Time one JSON Lines request after a capabilities handshake."""
    with subprocess.Popen(
        [exe, "--worker"], cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:

        def ask(value):
            proc.stdin.write(json.dumps(value).encode() + b"\n")
            proc.stdin.flush()
            return proc.stdout.readline()

        with _deadline(proc, timeout):
            handshake = json.loads(ask({"capabilities": True}))
            if handshake["exit"] != 0:
                raise ValueError(handshake)
            start = time.perf_counter_ns()
            raw = ask(request)
            reply = json.loads(raw)
            wall = (time.perf_counter_ns() - start) / 1e6
            proc.stdin.close()
            if proc.stdout.read(1):
                raise ValueError("unexpected worker output")
            code, usage = _reap(proc)
        if code or not accepted(reply, allow_fit_errors):
            raise ValueError(reply)
        return reply["exit"], reply["result"], _sample(proc, usage, raw, wall)


def accepted(reply, allow_fit_errors):
    # Some production sources need Blender. Accept a completed batch with
    # per-job diagnostics only when the caller inspects each row separately.
    return reply["exit"] in (0, 1) or (
        allow_fit_errors
        and reply["exit"] == 2
        and bool(reply.get("result", {}).get("fits"))
    )


def invoke(exe, work, request, *, allow_fit_errors=False, timeout=120):
    # The OS high-water mark includes startup and excludes Blender child processes.
    with (
        tempfile.TemporaryFile(dir=work) as inp,
        tempfile.TemporaryFile(dir=work) as out,
    ):
        start = time.perf_counter_ns()
        inp.write(json.dumps(request).encode())
        inp.seek(0)
        with subprocess.Popen(
            [exe, "--json", "-"], cwd=work, stdin=inp, stdout=out
        ) as proc:
            code, usage = _finish(proc, timeout)
            out.seek(0)
            raw = out.read()
            reply = json.loads(raw)
            wall = (time.perf_counter_ns() - start) / 1e6
            sample = _sample(proc, usage, raw, wall)
    if not accepted(reply, allow_fit_errors) or code != reply["exit"]:
        raise ValueError(reply)
    return code, reply["result"], sample


def trial(exe, path, measure=invoke):
    with tempfile.TemporaryDirectory(dir=ROOT / ".local") as tmp:
        work = Path(tmp)
        spec = dict(POLICY, input=str(path))
        code, r, sample = measure(exe, work, {"fit": spec, "brief": True})
        selected = r["selected"]
        assert bool(selected) == (code == 0)
        modules = list(work.rglob("Scene.rbxmx"))
        assert len(modules) == int(code == 0)
        if selected:
            assert selected["visual_passed"] and not selected["violations"]
            p = work / selected["module"]
            manifest = json.loads((p.parent / "manifest.json").read_bytes())
            assert (
                manifest["resources"]["actual"] == selected["actual"]
                and manifest["gate_passed"]
            )
            source_digest = hashlib.sha256(path.read_bytes()).hexdigest()
            assert manifest["source_sha256"] == source_digest
            for field, key in [
                ("triangles", "triangles"),
                ("texture_rgba_bytes", "texture_bytes"),
                ("packet_bytes", "packet_bytes"),
                ("mesh_parts", "parts"),
            ]:
                assert selected["actual"][field] <= spec[key]
            assert (
                selected["metrics"]["iou"] >= 0.95
                and selected["metrics"]["color"] <= 0.06
            )
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
        else:
            assert r["gate_passed"] is False or r["resource_passed"] is False
            digest = None

        def costs(row):
            return {
                k: row.get(k)
                for k in (
                    "atlas_size",
                    "budget",
                    "actual",
                    "violations",
                    "metrics",
                    "visual_passed",
                    "issue_counts",
                )
            }

        control = r["control"]
        return {
            "exit": code,
            "control": {k: v for k, v in control.items() if k != "reference"},
            "selected": costs(selected) if selected else None,
            "module_sha256": digest,
            "misses": list(map(costs, r["candidates"])),
        }, sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--ready-worker", action="store_true")
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--trials", type=int, default=3, choices=range(1, 21))
    args = parser.parse_args()
    measure = invoke_ready if args.ready_worker else invoke
    exe = args.exe.resolve(strict=True)
    binary_digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    pins = json.loads((ROOT / "assets/library/sources.json").read_bytes())
    files = [
        source(row, pins["revision"], args.fetch) for row in pins["models"].values()
    ]
    results = {}
    for i in range(args.trials):
        for path in files if i % 2 == 0 else reversed(files):
            evidence, sample = trial(exe, path, measure)
            item = results.setdefault(path.stem, {"evidence": evidence, "samples": []})
            assert item["evidence"] == evidence, f"unstable output {path.stem}"
            item["samples"].append(sample)
    if hashlib.sha256(exe.read_bytes()).hexdigest() != binary_digest:
        raise ValueError("compiler changed during benchmark")
    for row in results.values():
        samples = row["samples"]
        row["median_ms"] = statistics.median(s["wall_ms"] for s in samples)
        row["max_peak_bytes"] = max(s["peak_bytes"] for s in samples)
    # Lock both a useful pass and a genuine visual refusal.
    assert results["WaterBottle"]["evidence"]["selected"]
    boom = results["BoomBox"]["evidence"]
    assert boom["exit"] == 1 and any(
        x["visual_passed"] is False for x in boom["misses"]
    )
    print(
        json.dumps(
            {
                "system": platform.platform(),
                "transport": "ready-worker" if args.ready_worker else "fresh-process",
                "cpu": platform.machine(),
                "binary_sha256": binary_digest,
                "revision": pins["revision"],
                "policy": POLICY,
                "results": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("bench_mobile requires assertions. Run without -O.")
    main()
