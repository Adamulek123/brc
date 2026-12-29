"""Evaluate a completed local benchmark without launching Blender again."""

import json
import sys
from pathlib import Path

import numpy as np
from cases import CASES, fixture
from metrics import LIMITS, compare, srgb, validate
from PIL import Image, ImageDraw
from run import CONFIG, FORMATS, digest, expected, inspect_fit, save


def read(path):
    return json.loads(path.read_bytes())


def load_capture(path, case, spec, source):
    audit = read(path / "capture.json")
    if audit["triangles"] < 1:
        raise ValueError(f"No triangles in {path}")
    views = {}
    for view in spec["views"]:
        mask = np.load(path / (view + ".npy"), allow_pickle=False)
        images = {}
        for light in spec["backgrounds"]:
            if light == "unlit" and case not in spec["unlit_cases"]:
                continue
            stem = path / f"{view}-{light}"
            if stem.with_suffix(".exr").stat().st_size == 0:
                raise ValueError("Missing raw image")
            images[light] = np.load(stem.with_suffix(".npy"), allow_pickle=False)
        validate(case, mask, images, spec, source=source)
        views[view] = mask, images
    return views


def sheet(path, source, output, size):
    lights = list(next(iter(source.values()))[1])
    panel = Image.new("RGB", (size * len(lights) * 2, (size + 22) * len(source)), "#191919")
    draw = ImageDraw.Draw(panel)
    for i, view in enumerate(source):
        for j, light in enumerate(lights):
            for k, (tag, images) in enumerate([("source", source), ("result", output)]):
                rgb = images[view][1][light]
                x, y = size * (2 * j + k), (size + 22) * i
                draw.text((x + 4, y + 3), f"{view} / {light} / {tag}", fill="white")
                panel.paste(Image.fromarray(np.rint(srgb(rgb) * 255).astype(np.uint8)), (x, y + 22))
    panel.save(path)


def check_matrix(records, spec):
    repeats = spec["repeats"]
    if repeats < 2 or any(spec.get(k) != v for k, v in CONFIG.items()):
        raise ValueError("Incomplete repeats or changed capture settings")
    keys = [(r["repeat"], r["case"], r["request"]) for r in records]
    required = [(i, c, f) for i in range(1, repeats + 1) for c in CASES for f in FORMATS]
    if sorted(keys) != sorted(required):
        raise ValueError("Missing or duplicate format trial")


def compact(summary, repeats):
    """Keep the per-format extrema and the largest same-view repeat spread."""
    rows = {}
    for trial in summary["trials"]:
        _, name = trial["id"].split("/", 1)
        rows.setdefault(name, []).append(trial)
    groups = {}
    for name, group in rows.items():
        first = group[0]
        record = {
            "statuses": sorted({r["status"] for r in group}),
            "source_sha256": first["source_sha256"],
            "outputs": sorted({r["sha256"] for r in group if r["sha256"]}),
        }
        groups[name] = record
        values = {}
        for trial in group:
            for view, m in trial.get("views", {}).items():
                metrics = {"iou": m["iou"], **m["rgb"], "response": m["response_mae"]}
                if "unlit_mae" in m:
                    metrics["unlit"] = m["unlit_mae"]
                for key, value in metrics.items():
                    values.setdefault(key, {}).setdefault(view, []).append(value)
        if values:
            record["worst"] = {
                k: (min if k == "iou" else max)(x for seq in v.values() for x in seq)
                for k, v in values.items()
            }
            record["max_repeat_spread"] = (
                max(max(seq) - min(seq) for v in values.values() for seq in v.values())
                if all(len(seq) == repeats for v in values.values() for seq in v.values())
                else None
            )
            record["failed_views"] = sorted(
                {view for t in group for view, m in t.get("views", {}).items() if m["failed"]}
            )
    return {
        "brc_sha256": summary["brc_sha256"],
        "repeats": repeats,
        "backend": summary["backend"],
        "studio_verified": False,
        "passed": summary["passed"],
        "limits": LIMITS,
        "routes": groups,
    }


def evaluate(root):
    spec, records = read(root / "spec.json"), read(root / "records.json")
    check_matrix(records, spec)
    if read(root / "render.json")["exit"] != 0:
        raise ValueError("Incomplete Blender run")
    jobs = {j["folder"]: j for j in spec["jobs"]}
    folders = {r[k] for r in records for k in ("capture", "reference") if k in r}
    if len(jobs) != len(spec["jobs"]) or set(jobs) != folders:
        raise ValueError("Inconsistent capture manifest")
    hashes = {}
    for job in jobs.values():
        folder = Path(job["folder"])
        if digest(Path(job["path"])) != job["sha256"]:
            raise ValueError("Render input digest mismatch")
        for file in folder.iterdir():
            if file.suffix in (".exr", ".npy", ".json"):
                hashes[str(file.relative_to(root))] = digest(file)
    manifest = root / "captures.sha256.json"
    if manifest.exists() and read(manifest) != hashes:
        raise ValueError("Capture hashes changed")
    save(manifest, hashes)
    results, failures, fingerprints = [], [], {}
    for r in records:
        repeat, case, fmt = r["repeat"], r["case"], r["request"]
        name = f"{repeat}/{case}/{fmt}"
        base = root / str(repeat) / case
        work = base / fmt
        source = base / (case + ".glb")
        if (
            source.read_bytes() != fixture(case)
            or digest(source) != r["source_sha256"]
            or jobs[r["reference"]]["path"] != str(source)
            or Path(r["reference"]) != base / "source"
        ):
            raise ValueError("Source mismatch")
        ref = load_capture(Path(r["reference"]), case, spec, True)
        row = {
            "id": name,
            "status": r["status"],
            "reason": r.get("reason"),
            "source_sha256": r["source_sha256"],
            "sha256": r.get("sha256"),
        }
        signature = (r["status"], r.get("sha256"))
        if fingerprints.setdefault((case, fmt), signature) != signature:
            failures.append(name + " changed output across repeats")
        if r["status"] != expected(case, fmt):
            failures.append(name + " unexpected route or export failure")
        if r["status"] != "failed":
            saved = inspect_fit(
                read(work / "fit.json"), work, fmt, lambda _, work=work: read(work / "verify.json")
            )
            if any(r.get(k) != v for k, v in saved.items()):
                raise ValueError("Fit evidence mismatch")
        if r["status"] in ("glb", "module"):
            capture = Path(r["capture"])
            if capture.parent.parent != base or jobs[r["capture"]]["sha256"] != r["sha256"]:
                raise ValueError("Capture does not match repeat and output")
            out = load_capture(capture, case, spec, False)
            row["views"] = {}
            for view in spec["views"]:
                m = compare(*ref[view], *out[view], spec["backgrounds"])
                row["views"][view] = m
                if m["failed"]:
                    failures.append(f"{name}/{view} " + ",".join(m["failed"]))
            sheet(base / fmt / "review.png", ref, out, spec["size"])
        results.append(row)
    summary = {
        "backend": "Blender Cycles, decoded module or reimported GLB",
        "studio_verified": False,
        "limits": LIMITS,
        "passed": not failures,
        "failures": failures,
        "brc_sha256": spec["brc_sha256"],
        "scoring": {f: digest(Path(__file__).with_name(f)) for f in ("score.py", "metrics.py")},
        "trials": results,
    }
    save(root / "scores.json", summary)
    save(root / "summary.json", compact(summary, spec["repeats"]))
    print(f"{len(results)} trials, {len(failures)} failures")
    for failure in failures:
        print(failure)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(evaluate(Path(sys.argv[1]).resolve()))
