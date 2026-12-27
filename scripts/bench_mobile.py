"""Fresh, hash-locked mobile fit trials. Python 3.11+, no Blender or Studio needed."""

import argparse
import hashlib
import json
import os
import platform
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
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


def _open_pinned(url):
    for attempt in range(3):
        try:
            return urllib.request.urlopen(url, timeout=60)
        except urllib.error.HTTPError as error:
            error.close()
            if error.code not in (500, 502, 503, 504) or attempt == 2:
                raise
            time.sleep(2**attempt)


def source(row, revision, fetch):
    name = row["name"]
    path = ROOT / ".local/library/glb" / (name + ".glb")
    if not path.exists() and fetch:
        url = f"https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/{revision}/Models/{name}/glTF-Binary/{name}.glb"
        with _open_pinned(url) as f:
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


def _launch(cmd, **kwargs):
    # On POSIX the benchmark owns a fresh process group, even after its
    # leader exits while a descendant still holds the worker pipes open.
    return subprocess.Popen(cmd, start_new_session=os.name == "posix", **kwargs)


def _kill(proc):
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        proc.kill()


@contextmanager
def _deadline(proc, timeout):
    """Cover blocking pipe I/O and the final wait with one deadline."""
    expired = False

    def abort():
        nonlocal expired
        expired = True
        _kill(proc)

    timer = Timer(timeout, abort)
    timer.start()
    try:
        yield
    except BaseException:
        if not expired:
            _kill(proc)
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
    with _launch(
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
        with _launch(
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
    # mobile_suite imports our transports. Load the verifier only for this harness.
    from mobile_suite import require, sha, verify_fit

    with tempfile.TemporaryDirectory(dir=ROOT / ".local") as tmp:
        work = Path(tmp)
        spec = dict(POLICY, input=str(path))
        code, r, sample = measure(exe, work, {"fit": spec, "brief": True})
        selected = r["selected"]
        require(r["visual"] == "compiler_control", "wrong visual strategy")
        modules = list(work.rglob("Scene.rbxmx"))
        require(len(modules) == int(code == 0), "unexpected module count")
        module = modules[0] if modules else None
        if module is not None:
            require(
                selected is not None
                and (work / selected["module"]).resolve(strict=True) == module.resolve(),
                "selected path differs from created module",
            )
        model = {"path": path, "sha256": sha(path)}
        verified = verify_fit(model, "tight", work, module, code, r, limits=POLICY)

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
            "module_sha256": verified.get("module_sha256"),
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
