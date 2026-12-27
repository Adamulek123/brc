"""Check fresh JSONL requests, recovery, and a standalone textured conversion."""
import ctypes
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager


@contextmanager
def text_worker(exe, cwd=None):
    with subprocess.Popen(
        [Path(exe).resolve(), "--worker"], cwd=cwd, text=True, encoding="utf-8",
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    ) as worker:
        try:
            yield worker
        finally:
            worker.stdin.close()
    if worker.returncode:
        raise RuntimeError(f"worker exited with {worker.returncode}")


@contextmanager
def mcp_server(exe, root):
    with subprocess.Popen(
        [exe, "mcp", "--root", root], cwd=root.parent, text=True, encoding="utf-8",
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    ) as server:
        next_id = 0

        def rpc(method, params=None, notify=False):
            nonlocal next_id
            req = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            if not notify:
                next_id += 1
                req["id"] = next_id
            print(json.dumps(req), file=server.stdin, flush=True)
            if not notify:
                reply = json.loads(server.stdout.readline())
                assert reply["jsonrpc"] == "2.0" and reply["id"] == next_id, reply
                return reply["result"]

        try:
            rpc("initialize", {"protocolVersion": "2025-11-25"})
            rpc("notifications/initialized", notify=True)
            yield rpc
        finally:
            server.stdin.close()
    if server.returncode:
        raise RuntimeError(f"MCP server exited with {server.returncode}")


def embedded(bridge):
    lib = ctypes.CDLL(str(bridge))
    lib.brc_call.argtypes = [ctypes.c_char_p]
    lib.brc_call.restype = ctypes.c_void_p
    lib.brc_free.argtypes = [ctypes.c_void_p]
    lib.brc_free.restype = None

    def request(data):
        ptr = lib.brc_call(data)
        if not ptr:
            raise RuntimeError("brc_call returned a null pointer")
        try:
            return ctypes.string_at(ptr)
        finally:
            lib.brc_free(ptr)

    return request


def binary_request(w):
    def request(data):
        w.stdin.write(data + b"\n")
        w.stdin.flush()
        return w.stdout.readline()

    return request


def check_reply(response, jobs=None):
    assert isinstance(response, dict) and type(response.get("exit")) is int, response
    code = response["exit"]
    if "error" in response:
        assert code == 2 and "result" not in response, response
        assert isinstance(response.get("error"), str) and response["error"], response
        return
    result = response.get("result")
    assert isinstance(result, dict), response
    if jobs is None:
        if result.get("project") is True:
            assert "fits" not in result and result["project_exit"] == code, response
            assets = result["assets"]
            assert isinstance(assets, list) and assets, response
            if code == 2:
                assert result["status"] == "blocked" and any(
                    row["status"] == "failed" and isinstance(row.get("error"), str) and row["error"]
                    for row in assets
                ), response
                return
        assert code in (0, 1) and "fits" not in result, response
        return
    # A completed fit array reports the worst exit, including per-file errors.
    rows = result.get("fits")
    assert isinstance(rows, list) and len(rows) == len(jobs) > 0, response
    for row in rows:
        check_reply(row)
    assert code == max(row["exit"] for row in rows), response


def ask(worker, obj, code=0, *, error=None):
    print(json.dumps(obj), file=worker.stdin, flush=True)
    response = json.loads(worker.stdout.readline())
    check_reply(response, obj if isinstance(obj, list) else None)
    assert response["exit"] == code, response
    if error is not None:
        assert "error" in response and error in response["error"], response
    return response.get("result")


def check_scores(worker, root, case):
    catalog = root / "cases.json"
    runs = root / "runs"
    bursts = next(c for c in json.loads(Path("cases.json").read_bytes()) if c["id"] == "burst")
    shutil.copytree("fixtures/burst", root / "fixtures/burst")
    cases = [dict(case, frames=[1, 2]), bursts]
    catalog.write_text(json.dumps(cases))
    job = dict(input="fixtures/sneaker/1.json", albedo="fixtures/sneaker/albedo.png", name="invalid")
    for req in (job, {"batch": [job]}, {"list": True}, {"capabilities": True}):
        ask(worker, dict(req, scores_only=True), 2)
    ask(worker, {"batch": [dict(job, scores_only=True)]}, 2)
    assert not (runs / "invalid").exists()
    full = ask(worker, dict(all=True, jobs=2, name="full"))
    raw = (runs / "full/scores.json").read_bytes()
    scores = json.loads(raw)
    for key, row in scores["frames"].items():
        packet = (runs / "full" / (key + ".json")).read_bytes()
        assert row["packet"] == hashlib.sha256(packet).hexdigest()

    def verify(name):
        out = runs / name
        assert sorted(f.name for f in out.iterdir()) == ["report.json", "scores.json"]
        report = json.loads((out / "report.json").read_bytes())
        assert report["scores_only"] and not report["reused"]
        assert (out / "scores.json").read_bytes() == raw
        return report

    opts = dict(all=True, scores_only=True, against="baseline.json", name="light")
    baseline = root / "baseline.json"
    ask(worker, opts, 2)
    baseline.write_text("{")
    ask(worker, opts, 2)
    for bad in (dict(scores, backend="studio"), dict(scores, frames={}),
                dict(scores, frames={**scores["frames"], "extra/1": scores["frames"]["sneaker/1"]})):
        baseline.write_text(json.dumps(bad))
        ask(worker, dict(opts, fail_fast=True), 2)
        ask(worker, dict(opts, scores_only=False), 2)
    baseline.write_bytes(raw)
    for bad in ([case, case], [dict(case, frames=[2, 1])], [dict(case, samples=3)]):
        catalog.write_text(json.dumps(bad))
        ask(worker, dict(opts, all=False, only="sneaker"), 2)
    assert not (runs / "light").exists()
    catalog.write_text(json.dumps(cases))
    light = ask(worker, dict(opts, jobs=2))
    assert light == verify("light")
    assert full["frames"] == len(scores["frames"])
    subprocess.run([Path(sys.argv[1]).resolve(), "--all", "--scores-only", "--name", "cli",
                    "--jobs", "1", "--against", str(baseline)], cwd=root, check=True)
    assert verify("cli")["gate_passed"] and not (root / ".local/preview").exists()

    # Force a regression without changing any source files or pinned baselines.
    scores["frames"]["sneaker/1"]["metrics"] = {"iou": 1., "color": 0., "motion": 0.}
    baseline.write_text(json.dumps(scores))
    failure = ask(worker, dict(opts, name="regression", brief=True), 1)
    assert failure["scores_only"] and len(failure["cases"]) == 1
    assert failure["cases"][0]["regressions"] == [1]
    assert len(verify("regression")["cases"]) == 2
    stopped = ask(worker, dict(opts, name="stopped", fail_fast=True), 1)
    assert stopped["selected"] == 2 and stopped["completed"] == 1 and stopped["frames"] == 2
    ask(worker, dict(opts, name="missing-capture", against=None, captures="absent"), 2)
    assert not (runs / "missing-capture/report.json").exists()
    # Mismatch the reference only in this throwaway worker directory.
    shutil.copyfile("fixtures/shape/1.png", root / "fixtures/sneaker/1.png")
    ask(worker, dict(opts, name="stale-fixture"), 2)
    assert not (runs / "stale-fixture/report.json").exists()
    miss = ask(worker, dict(only="sneaker", scores_only=True, brief=True, name="miss"), 1)
    assert miss["cases"][0]["first_failure"] == 1 and not miss["baseline_gate"]
    shutil.copyfile("fixtures/sneaker/1.png", root / "fixtures/sneaker/1.png")
    listing = ask(worker, {"list": True})
    assert listing["cases"]


def check(worker, root):
    from test_kit import fixture

    ask(worker, {"unknown": 42}, 2)
    ask(worker, {"all": True}, 2)  # No catalog in this working directory yet.
    assets = root / "assets"
    assets.mkdir()
    fixture(assets / "good.glb")
    (assets / "bad.glb").write_bytes(b"invalid")
    plan = dict(op="optimize", input="assets", target="roblox-mobile", plan=True)
    bad, good = ask(worker, plan, 2)["assets"]
    assert bad["error"] and good["status"] == "planned"
    (assets / "bad.glb").unlink()
    assert ask(worker, plan)["status"] == "planned"

    frame = Path("fixtures/sneaker/1.json").resolve()
    standalone = {"input": str(frame), "name": "standalone"}
    ask(worker, standalone, 2)  # Missing required texture.
    standalone["albedo"] = str(frame.with_name("albedo.png"))
    result = ask(worker, standalone)
    assert not result["scored"] and result["texture_size"] == [512, 512]
    assert result["studio_key"].encode() in (root / "runs/standalone/Benchmark.rbxlx").read_bytes()
    ask(worker, standalone, 2)  # Never overwrite existing evidence.

    case = next(c for c in json.loads(Path("cases.json").read_bytes()) if c["id"] == "sneaker")
    case["frames"] = [1]
    (root / "cases.json").write_text(json.dumps([case]))
    shutil.copytree(frame.parent, root / "fixtures/sneaker")
    listing = ask(worker, {"list": True})
    assert listing["cases"][0]["id"] == "sneaker"
    for name in ("first", "second"):
        report = ask(worker, {"all": True, "name": name, "against": str(Path("baselines/preview.json").resolve()),
                              "only": "sneaker"})
        assert report["reused"] == 0 and report["frames"] == 1
        for ext in ("json", "png"):
            assert (root / f"runs/{name}/sneaker/1.{ext}").read_bytes() == (
                root / f"runs/standalone/model/1.{ext}").read_bytes()
    compact = ask(worker, {"only": "sneaker", "name": "compact", "brief": True,
                           "against": str(Path("baselines/preview.json").resolve())})
    disk = json.loads((root / "runs/compact/report.json").read_bytes())
    assert compact["gate_passed"] and compact["cases"] == []
    assert len(disk["cases"]) == 1 and disk["cases"][0]["status"] == "PASS"
    assert not (root / ".local/preview").exists()
    check_scores(worker, root, case)
    # A failed parallel job must release the place writer and allow the
    # worker to accept the next request.
    (root / "cases.json").write_text(json.dumps([case, dict(case, id="absent")]))
    ask(worker, {"all": True, "name": "partial", "jobs": 2}, 2)
    assert not (root / "runs/partial/report.json").exists()
    (root / "cases.json").write_text(json.dumps([case]))
    (root / "fixtures/sneaker/1.png").unlink()
    ask(worker, {"all": True, "name": "broken"}, 2)
    listing = ask(worker, {"list": True})
    assert listing["cases"]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    Path(".local").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=Path(".local").resolve()) as temp:
        with text_worker(sys.argv[1], cwd=temp) as worker:
            check(worker, Path(temp))
    print("JSONL recovery, fresh generation, standalone conversion and output parity passed")
