"""Score every prepared case through a persistent release worker, without tuning on private identifiers."""

import argparse
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

from holdout import directory, prepare


def verify(folder, source):
    path = folder / "integrity.json"
    if not path.is_file():
        return False
    expected = json.loads(path.read_text())
    actual = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in folder.iterdir()
        if p.is_file() and p != path
    }
    return expected == {"source": source, "files": actual}


def score(split, name, prefix, binary, fresh=False):
    sets = prepare(fresh)
    root = directory(fresh) / name
    sources = json.loads((root / "sources.json").read_text())
    if (
        not sources
        or sources != sets[split][: len(sources)]
        or (split == "private" and sources != sets[split])
    ):
        raise ValueError("Split mismatch or missing cases")
    report = Path("runs") / prefix
    report.mkdir()
    started = time.monotonic()
    errors, failures, metrics = [], [], []
    with subprocess.Popen(
        [str(Path(binary).resolve()), "--worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf8",
    ) as p:
        for i in range(len(sources)):
            folder = root / str(i)
            if not verify(folder, sources[i]):
                errors.append([i, "Incomplete or changed reference set"])
                continue
            run = f"{prefix}-{i}"
            req = {
                "input": str(folder / "scene.brcstage"),
                "reference": str(folder / "reference.png"),
                "name": run,
            }
            print(json.dumps(req), file=p.stdin, flush=True)
            row = json.loads(p.stdout.readline())
            if row["exit"] == 2:
                errors.append([i, row["error"]])
            else:
                result = row["result"]
                metrics.append(result["comparison"]["metrics"])
                if row["exit"]:
                    failures.append([i, metrics[-1]])
        p.stdin.close()
        if p.wait():
            raise RuntimeError("worker failed")
    summary = {
        "pool": "fresh" if fresh else "original",
        "split": split,
        "attempted": len(sources),
        "passed": len(metrics) - len(failures),
        "invalid": len(errors),
        "failed": len(failures),
        "seconds": round(time.monotonic() - started, 3),
        "worst_iou": min((v["iou"] for v in metrics), default=None),
        "worst_color": max((v["color"] for v in metrics), default=None),
    }
    if split == "development":
        summary.update(errors=errors, failures=failures)
    (report / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary))
    return 2 if errors else int(bool(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("split", choices=["development", "private"])
    parser.add_argument("name")
    parser.add_argument("prefix")
    parser.add_argument("--binary", default="target/release/brc.exe")
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()
    if not all(re.fullmatch("[a-zA-Z0-9_-]+", v) for v in (args.name, args.prefix)):
        parser.error("Invalid directory")
    raise SystemExit(score(**vars(args)))
