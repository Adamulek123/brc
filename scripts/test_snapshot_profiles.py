"""Verify preview-only delivery against the tracked per-frame visual scores."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image


def main():
    binary = Path(sys.argv[1]).resolve(strict=True)
    repo = Path(__file__).resolve().parents[1]
    expected = json.loads((repo / "baselines/preview.json").read_bytes())["frames"]
    jobs = {}
    for case in json.loads((repo / "cases.json").read_bytes()):
        root = repo / "fixtures" / case["id"]
        for frame in case["frames"]:
            key = f"{case['id']}/{frame}"
            job = dict(input=str(root / f"{frame}.json"), reference=str(root / f"{frame}.png"),
                       name=key.replace("/", "-"), snapshot_samples=case.get("samples", 4))
            if (root / "albedo.png").is_file():
                job["albedo"] = str(root / "albedo.png")
            if key in jobs:
                raise ValueError(f"duplicate frame {key}")
            jobs[key] = job
    if not jobs or jobs.keys() != expected.keys():
        raise ValueError("case catalog differs from preview baseline")
    keys = list(jobs)
    failures = []
    size = 0
    with tempfile.TemporaryDirectory(dir=repo) as tmp, subprocess.Popen(
        [binary, "--worker"], cwd=tmp, text=True, encoding="utf-8",
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    ) as worker:
        try:
            for start in range(0, len(keys), 64):
                group = keys[start:start + 64]
                request = dict(batch=[jobs[k] for k in group], preview_only=True, brief=True)
                print(json.dumps(request), file=worker.stdin, flush=True)
                reply = json.loads(worker.stdout.readline())
                if reply["exit"] not in (0, 1):
                    raise RuntimeError(reply)
                result = reply["result"]
                print(json.dumps(dict(batch=request["batch"], verdict_only=True, brief=True)),
                      file=worker.stdin, flush=True)
                verdict = json.loads(worker.stdout.readline())
                if verdict["exit"] != reply["exit"] or verdict["result"]["completed"] != len(group):
                    raise ValueError(f"verdict exit or count mismatch {verdict}")
                for preview, score in zip(result["jobs"], verdict["result"]["jobs"], strict=True):
                    with Image.open(Path(tmp, preview["preview"])) as image:
                        if image.mode != "RGB" or image.size != (256, 256):
                            raise ValueError(f"unexpected preview format {preview}")
                        digest = hashlib.sha256(image.tobytes()).hexdigest()
                    if (score["name"] != Path(preview["evidence"]).name or "evidence" in score
                            or score["rgb_sha256"] != digest or not score["verdict_only"]
                            or any(score[k] != preview[k] for k in
                                   ("comparison", "snapshot_samples", "scored", "gate_passed"))):
                        raise ValueError(f"verdict mismatch {score}")
                passed = True
                for key, row in zip(group, result["jobs"], strict=True):
                    job = jobs[key]
                    folder = Path(tmp, "runs", job["name"])
                    png = folder / "model/1.png"
                    paths = {p for p in folder.rglob("*") if p.is_file()}
                    if paths != {png, folder / "manifest.json"} or Path(tmp, row["preview"]) != png:
                        raise ValueError(f"{key} unexpected evidence")
                    size += sum(p.stat().st_size for p in paths)
                    if hashlib.sha256(png.read_bytes()).hexdigest() != row["preview_sha256"]:
                        raise ValueError(f"{key} preview digest mismatch")
                    metrics = row["comparison"]["metrics"]
                    if (not row["scored"] or not row["preview_only"]
                            or row["snapshot_samples"] != job["snapshot_samples"]):
                        raise ValueError(f"{key} unexpected preview profile")
                    if type(row["gate_passed"]) is not bool:
                        raise ValueError(f"{key} invalid gate")
                    passed &= row["gate_passed"]
                    if not row["gate_passed"] or not all(
                        type(metrics[m]) in (float, int)
                        and abs(metrics[m] - expected[key]["metrics"][m]) <= 1e-12
                        for m in ("iou", "color")
                    ):
                        failures.append(key)
                if (result["gate_passed"] is not passed
                        or verdict["result"]["gate_passed"] is not passed
                        or reply["exit"] != int(not passed)):
                    raise ValueError("incorrect aggregate gate")
        finally:
            worker.stdin.close()
    if worker.returncode:
        raise RuntimeError(f"worker exited with {worker.returncode}")
    print(json.dumps(dict(frames=len(keys), bytes=size, failures=failures)))
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
