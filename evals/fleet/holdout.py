"""Run matched first-use tasks against two trusted local Windows kit archives."""
import argparse
import concurrent.futures
import datetime
import os
from pathlib import Path
import random
import re
import subprocess
import sys

from first_grade import read, render_evidence, review
from first_use import HERE, OUT, ROOT, attempt, client, digest, save, snapshot


def fixtures(spec):
    data = read(ROOT / spec["manifest"])
    tasks, catalog, hashes = {}, {}, set()
    t, p, x, b = spec["limits"]
    for model in data["models"]:
        path = (ROOT / model["path"]).resolve(strict=True)
        name = path.stem
        if (not path.is_relative_to(ROOT) or not re.fullmatch(r"[a-zA-Z0-9_-]+", name)
                or path.suffix != ".glb" or name.lower() in tasks
                or name.lower() in ("camera", "camp", "handoff")
                or model["sha256"] in hashes or digest(path) != model["sha256"]):
            raise ValueError(f"Invalid or duplicate fixture: {path}")
        hashes.add(model["sha256"])
        catalog[path.name] = {**model, "license": data["license"]}
        prompt = spec["brief"].format(asset=path.name, triangles=t, parts=p, textures=x, packet=b)
        tasks[name.lower()] = dict(brief=prompt, files=[path.name], limits=spec["limits"])
    if not tasks:
        raise ValueError("Empty asset catalog")
    return tasks, catalog


def install(folder, archive, sha):
    folder.mkdir()
    if digest(archive) != sha:
        raise ValueError("Kit archive checksum mismatch")
    raw = subprocess.check_output(
        [sys.executable, ROOT / "scripts/kit.py", "--archive", archive.resolve(),
         "--sha256", sha, "--home", folder / "install"], cwd=ROOT)
    (folder / "kit.json").write_bytes(raw)
    return Path(read(folder / "kit.json")["executable"])


def run_case(folder, name, task, exe, blender, catalog, connection):
    case = folder / name
    print("start", folder.name, name, flush=True)
    attempt(case, name, exe, connection, task=task, catalog=catalog)
    row = review(exe, case, name, task)
    if row.get("module") and row["checks"].get("scored_module") and row["checks"]["inputs_intact"]:
        render_evidence(case, task, row, blender)
        row = review(exe, case, name, task)
    save(case / "grade.json", row)
    print("finish", folder.name, name, row["task_pass"], row.get("worker_review"), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arm in ("before", "after"):
        parser.add_argument("--" + arm, nargs=2, metavar=("ZIP", "SHA256"))
    setup = parser.add_mutually_exclusive_group()
    setup.add_argument("--check", action="store_true", help="Only verify local fixtures")
    setup.add_argument("--fetch", action="store_true", help="Only fetch and verify pinned Poly Haven fixtures")
    parser.add_argument("--spec", type=Path, default=HERE / "holdout.json")
    parser.add_argument("--model", default="gpt-6.1-terra")
    parser.add_argument("--blender", type=Path)
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=2)
    args = parser.parse_args()
    spec = read(args.spec)
    if args.fetch:
        sys.path.insert(0, str(ROOT / "scripts"))
        from production_polyhaven import verify
        for model in read(ROOT / spec["manifest"])["models"]:
            verify(model, fetch=True)
    tasks, catalog = fixtures(spec)
    if args.fetch or args.check:
        print(f"Verified {len(tasks)} unique GLBs")
        return 0
    if not (args.before and args.after and args.blender):
        parser.error("Pass --before ZIP SHA256 --after ZIP SHA256 --blender PATH")
    connection = client(args.model)
    blender = args.blender.resolve(strict=True)
    if not blender.is_file() or blender.name.lower() != "blender.exe":
        parser.error("Expected an installed blender.exe")
    env = connection[1]
    env["BLENDER"] = str(blender)
    env["PATH"] = str(blender.parent) + os.pathsep + env["PATH"]
    root = OUT / ("batch-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    root.mkdir(parents=True)
    print(root, flush=True)
    save(root / "spec.json", spec)
    arms = {}
    for label in ("before", "after"):
        path, checksum = getattr(args, label)
        folder = root / label
        exe = arms[label] = install(folder, Path(path), checksum)
        save(folder / "briefs.json", tasks)
        save(folder / "revision.json", dict(binary=digest(exe), client=connection[2],
                                            blender=digest(blender), note=False))
    a, b = [snapshot(exe.parent) for exe in arms.values()]
    if a["brc.exe"] != b["brc.exe"]:
        raise ValueError("Different compiler executables")
    save(root / "kit-diff.json", {k: [a.get(k), b.get(k)] for k in sorted(a.keys() | b.keys())
                                  if a.get(k) != b.get(k)})
    names = list(tasks)
    random.Random(20261225).shuffle(names)
    order = [(name, label) for i, name in enumerate(names)
             for label in (list(arms) if i % 2 == 0 else list(reversed(arms)))]
    save(root / "order.json", order)
    errors = []
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        futures = {pool.submit(run_case, root / label, name, tasks[name], arms[label], blender,
                               catalog, connection): (name, label) for name, label in order}
        for future in concurrent.futures.as_completed(futures):
            name, label = futures[future]
            if future.exception():
                error = str(future.exception())
                print("incomplete", label, name, error, flush=True)
                errors.append((label, name))
                save(root / label / name / "incomplete.json", {"error": error})
    if errors:
        raise RuntimeError(f"Incomplete evaluation. Check the saved sessions for {errors}")
    for label in arms:
        folder = root / label
        rows = {name: read(folder / name / "grade.json") for name in names}
        save(folder / "graded.json", rows)
    from compare_first import compare
    save(root / "comparison.json", compare([root / "before"], [root / "after"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
