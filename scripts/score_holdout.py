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
    return {"scene.brcstage", "reference.png"} <= actual.keys() and expected == {
        "source": source, "files": actual
    }


def generate(worker, request, fallback, *, on_retry=None):
    def submit(job):
        print(json.dumps(job), file=worker.stdin, flush=True)
        return json.loads(worker.stdout.readline())

    row = submit(request)
    if not fallback or row["exit"] != 2:
        return row, False
    if on_retry is not None:
        on_retry(request["name"], row)
    # Only for pinned library inputs. A visual failure is final. A rejected
    # import gets one new source conversion, in a separate evidence folder.
    retry = dict(request, name=request["name"] + "-blender")
    del retry["direct_glb"]
    return submit(retry), True


def score(split, name, prefix, binary, fresh=False, direct_glb=False, hybrid=False):
    sets = prepare(fresh)
    root = directory(fresh).resolve() / name
    sources = json.loads((root / "sources.json").read_text())
    if (
        not sources
        or sources != sets[split][: len(sources)]
        or (split == "private" and sources != sets[split])
    ):
        raise ValueError("Split mismatch or missing cases")
    report = Path("runs") / prefix
    for i in range(len(sources)):
        for suffix in ("", "-blender") if hybrid else ("",):
            path = report.with_name(f"{prefix}-{i}{suffix}")
            if path.exists() or path.is_symlink():
                raise FileExistsError(path)
    # Keep case artifacts with the private inputs. Only the aggregate is shareable.
    work = root / "results" / prefix
    if work.exists() or work.is_symlink():
        raise FileExistsError(work)
    report.mkdir(parents=True)
    work.mkdir(parents=True)

    # Keep source-specific diagnostics with the local references, out of the
    # public summary even when the second conversion succeeds.
    def save_error(run, reply):
        with (root / "native-errors.jsonl").open("a", encoding="utf-8") as log:
            print(json.dumps({"run": run, "reply": reply}), file=log)

    started = time.monotonic()
    errors, failures, metrics = [], [], []
    retries = 0
    with subprocess.Popen(
        [str(Path(binary).resolve()), "--worker"],
        cwd=work,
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
            if direct_glb or hybrid:
                # prepare() checked the GLB and adjacent palette against the
                # original archive. Only the scorer reads reference pixels.
                req.update(
                    input=str(root.parent / (sources[i] + ".glb")),
                    direct_glb=True,
                    atlas_size=128,
                )
            row, retried = generate(p, req, hybrid, on_retry=save_error)
            retries += int(retried)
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
        "input": "hybrid" if hybrid else "glb" if direct_glb else "stage",
        "blender_retries": retries,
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--direct-glb", action="store_true")
    mode.add_argument(
        "--hybrid",
        action="store_true",
        help="Retry source conversion errors once through Blender",
    )
    args = parser.parse_args()
    if not all(re.fullmatch("[a-zA-Z0-9_-]+", v) for v in (args.name, args.prefix)):
        parser.error("Invalid directory")
    raise SystemExit(score(**vars(args)))
