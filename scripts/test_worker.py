"""Check fresh JSONL requests, recovery, and a standalone textured conversion."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def ask(worker, obj, code=0):
    print(json.dumps(obj), file=worker.stdin, flush=True)
    response = json.loads(worker.stdout.readline())
    assert response["exit"] == code, response
    return response.get("result")


def check(worker, root):
    ask(worker, {"unknown": 42}, 2)
    ask(worker, {"all": True}, 2)  # No catalog in this working directory yet.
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
    assert ask(worker, {"list": True})["cases"][0]["id"] == "sneaker"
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
    # A failed parallel job must release the place writer and allow the
    # worker to accept the next request.
    (root / "cases.json").write_text(json.dumps([case, dict(case, id="absent")]))
    ask(worker, {"all": True, "name": "partial", "jobs": 2}, 2)
    assert not (root / "runs/partial/report.json").exists()
    (root / "cases.json").write_text(json.dumps([case]))
    (root / "fixtures/sneaker/1.png").unlink()
    ask(worker, {"all": True, "name": "broken"}, 2)
    assert ask(worker, {"list": True})["cases"]


if __name__ == "__main__":
    Path(".local").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=Path(".local").resolve()) as temp:
        with subprocess.Popen([Path(sys.argv[1]).resolve(), "--worker"], cwd=temp, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
            try:
                check(worker, Path(temp))
            finally:
                worker.stdin.close()
        assert worker.returncode == 0
    print("JSONL recovery, fresh generation, standalone conversion and output parity passed")
