"""Benchmark the original production GLBs, retaining failures alongside successes."""

import argparse
import collections
import hashlib
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from bench_mobile import ROOT, invoke, invoke_ready
from mobile_suite import POLICIES, apply_views, require, sha, verify_fit, verify_views

SOURCES = ("polyhaven", "khronos")
SCRATCH = ROOT / ".local/production"


def load(names, only=None):
    sources = {}
    catalog = []
    models = []
    requested = set(only) if only is not None else None
    for name in names:
        manifest = ROOT / "assets/production" / (name + ".json")
        data = manifest.read_bytes()
        sources[name] = hashlib.sha256(data).hexdigest()
        for m in json.loads(data)["models"]:
            catalog.append(m)
            if requested is not None and m["id"] not in requested:
                continue
            path = ROOT / m["path"]
            require(
                path.resolve().is_relative_to((SCRATCH / name).resolve())
                and path.suffix.lower() == ".glb"
                and path.stat().st_size == m["bytes"]
                and sha(path) == m["sha256"],
                f"missing or changed source {m['id']}",
            )
            models.append(m)
    for field in ("id", "sha256"):
        require(
            len(catalog) == len({m[field] for m in catalog}) > 0,
            f"duplicate {field} or empty corpus",
        )
    if only is not None:
        require(models and len(models) == len(only), "unknown or duplicate --only id")
    return sources, models


def rejection(message):
    # Only known, explicit importer limitations count as unsupported.
    # Bad evidence, malformed sources, process errors and crashes fail the run.
    prefix = "static GLB import failed, try Blender evaluation with --input or save as .blend: "
    require(message.startswith(prefix), message)
    detail = message[len(prefix) :]
    require(
        detail.startswith("unsupported extension KHR_")
        or detail
        in {
            "textured extension",
            'invalid glTF: extensionsRequired[0] = "KHR_texture_transform": Unsupported extension;',
        },
        message,
    )
    return {"status": "unsupported", "reason": detail}


def resource_limits(policy):
    return {
        "triangles": policy["triangles"],
        "mesh_parts": policy["parts"],
        "texture_rgba_bytes": policy["texture_bytes"],
        "packet_bytes": policy["packet_bytes"],
    }


def check_miss(attempt, limits):
    violations = attempt["violations"]
    scored = attempt.get("metrics") is not None
    require(
        isinstance(violations, list) and bool(violations) != scored,
        "expected exactly one refusal reason",
    )
    actual = attempt.get("actual")
    if actual is None:
        require(violations == ["atlas_too_small"], "missing resource costs")
        return
    # Archived rows are audited separately against their original policy.
    if limits is None:
        return
    require(
        isinstance(actual, dict) and actual.keys() == limits.keys(),
        "unexpected cost fields",
    )
    exceeded = set()
    for field in ("triangles", "mesh_parts", "texture_rgba_bytes", "packet_bytes"):
        cost = actual[field]
        if (
            cost is None
            and exceeded
            and field in ("texture_rgba_bytes", "packet_bytes")
        ):
            continue
        require(type(cost) is int and cost > 0, "invalid cost for " + field)
        if cost > limits[field]:
            exceeded.add(field)
    require(
        len(violations) == len(exceeded) and set(violations) == exceeded,
        "incorrect resource violations",
    )


def refusal(row, result):
    attempts = row["misses"]
    scores = [m["metrics"] for m in attempts if m["metrics"] is not None]
    require(
        bool(attempts) and result["resource_passed"] is bool(scores),
        "inconsistent refusal",
    )
    for attempt in attempts:
        check_miss(attempt, result.get("limits"))
    for score in scores:
        require(
            all(
                type(score[k]) in (float, int) and 0 <= score[k] <= 1
                for k in ("iou", "color")
            )
            and (score["iou"] < 0.95 or score["color"] > 0.06),
            "invalid visual refusal",
        )
    row["status"] = "visual" if scores else "budget"
    row["violations"] = dict(
        collections.Counter(v for m in attempts for v in m["violations"])
    )


def verify_pack(model, tiers, work, dest, code, replies, coverage=False):
    require(
        len(tiers) == len(replies) and max(r["exit"] for r in replies) == code,
        "bad pack exit or length",
    )
    published = set()
    results = {}
    for tier, reply in zip(tiers, replies, strict=True):
        if reply["exit"] == 2:
            results[tier] = rejection(reply["error"])
            continue
        result = reply["result"]
        selected = result["selected"]
        require(
            result["visual"]
            == ("coverage_control" if coverage else "compiler_control"),
            "unexpected visual comparison",
        )
        row = verify_fit(
            model, tier, work, dest / (tier + ".rbxmx"), reply["exit"], result
        )
        require(
            row["source_triangles"] == model["triangles"],
            "source triangle count mismatch",
        )
        if selected:
            path = work / selected["module"]
            manifest = json.loads(path.with_name("manifest.json").read_bytes())
            if coverage:
                data = manifest["comparison"]
                require(
                    data["method"] == "coverage_control"
                    and data["brightness"] == selected["brightness"]
                    and all(
                        selected["metrics"][key] == selected["coverage"][key]
                        for key in ("iou", "color")
                    ),
                    "coverage metrics do not match selected module",
                )
                row["brightness"] = data["brightness"]
            require(path not in published, "shared output")
            published.add(path)
            row["module_bytes"] = path.stat().st_size
            row["packet_sha256"] = manifest["studio_key"].removeprefix("model/1-")
        else:
            if coverage:
                for miss, attempt in zip(
                    row["misses"], result["candidates"], strict=True
                ):
                    if miss["metrics"] is None:
                        continue
                    require(
                        all(
                            miss["metrics"][k] == miss["coverage"][k]
                            for k in ("iou", "color")
                        ),
                        "coverage mismatch on rejected candidate",
                    )
                    miss["brightness"] = attempt["brightness"]
            refusal(row, result)
        results[tier] = row
    require(set(work.rglob("Scene.rbxmx")) == published, "unexpected module")
    return results


def native(exe, model, dest, trials, index, coverage=False):
    spec = [
        dict(policy, input=str(ROOT / model["path"])) for policy in POLICIES.values()
    ]
    samples = {"cold": [], "ready": []}
    if coverage:
        for request in spec:
            request["coverage_control"] = True
    rows = None
    for i in range(trials):
        order = [("cold", invoke), ("ready", invoke_ready)]
        if (index + i) % 2:
            order.reverse()
        for mode, measure in order:
            with tempfile.TemporaryDirectory(dir=dest) as tmp:
                work = Path(tmp)
                code, result, sample = measure(
                    exe, work, spec, allow_fit_errors=True, timeout=600
                )
                observed = verify_pack(
                    model, POLICIES, work, dest, code, result["fits"], coverage
                )
                require(
                    rows is None or observed == rows,
                    "different output across trials or transports",
                )
                rows = observed
                samples[mode].append(sample)
    return rows, samples


def check_views(jobs, results, rows):
    for job, result in zip(jobs, results, strict=True):
        require("error" not in result, str(result))
        require(job["id"] == result["id"], "view id mismatch")
        row = rows[job["id"]]
        for field in ("source_sha256", "module_sha256", "packet_sha256"):
            require(result[field] == job[field], f"{field} mismatch")
        expected = row["source_triangles"]
        if result["source_triangles"] != expected:
            from production_blend import distinct_faces

            distinct = distinct_faces(Path(job["source"]))
            require(0 < distinct < expected, "unexplained source count change")
            row["view_duplicate_faces_removed"] = expected - distinct
            expected = distinct
        require(
            result["source_triangles"] == expected
            and result["module_triangles"] == row["actual"]["triangles"],
            "view triangle count mismatch",
        )
        require(
            len(result["directions"])
            == 5
            == len({tuple(d) for d in result["directions"]}),
            "expected five different views",
        )


def apply_colors(rows, results):
    for result in results:
        row = rows[result["id"]]
        colors, masks = result["colors"], result["ious"]
        require(
            result["scope"] == "opaque_base_color"
            and len(colors) == len(masks) == 5
            and all(type(v) in (float, int) and 0 <= v <= 1 for v in colors + masks)
            and result["directions"] == row["directions"],
            "invalid color evidence",
        )
        passed = max(colors) <= 0.06 and min(masks) >= 0.95
        require(result["passed"] is passed, "color gate mismatch")
        row["base_color"] = {
            k: result[k] for k in ("colors", "ious", "scope", "flags", "passed")
        }
        if row["status"] == "passed" and not passed:
            row["status"] = "color" if min(masks) >= 0.95 else "color_coverage"


def verify_geometry(blender, workspace, jobs, rows, colors=False):
    if not jobs:
        return
    results = verify_views(blender, workspace, jobs, script="production_views.py")
    check_views(jobs, results, rows)
    apply_views(rows, results)
    if colors:
        folder = workspace / "color"
        folder.mkdir()
        evidence = verify_views(blender, folder, jobs, script="production_colors.py")
        for geometry, color in zip(results, evidence, strict=True):
            require("error" not in color, str(color))
            require(
                geometry["source_triangles"] == color["source_triangles"],
                "source triangle count changed between imports",
            )
        check_views(jobs, evidence, rows)
        apply_colors(rows, evidence)


def summarize(rows, samples):
    by_tier = {}
    for tier in POLICIES:
        selected = [r for k, r in rows.items() if k.endswith("/" + tier)]
        if selected:
            by_tier[tier] = dict(collections.Counter(r["status"] for r in selected))
    times = {}
    for name, group in samples.items():
        by_model = [
            statistics.median(s["wall_ms"] for s in pack) for pack in group.values()
        ]
        times[name] = {
            "requests": sum(len(pack) for pack in group.values()),
            "models": len(group),
            "total_ms": round(sum(by_model), 3),
            "median_ms": round(statistics.median(by_model), 3),
            "p95_ms": round(sorted(by_model)[math.ceil(0.95 * len(by_model)) - 1], 3),
            "peak_bytes": max(s["peak_bytes"] for pack in group.values() for s in pack),
        }
    return {"status": by_tier, "timing": times}


def run(args, models, workspace):
    samples = collections.defaultdict(dict)
    rows = {}
    jobs = []
    for i, m in enumerate(models):
        dest = workspace / str(i)
        dest.mkdir()
        name = m["id"]
        print(f"{i + 1}/{len(models)} {name}", file=sys.stderr, flush=True)
        if args.saved_blend:
            from production_blend import saved

            results, measured = saved(args, m, dest, verify_pack)
        else:
            results, measured = native(
                args.exe, m, dest, args.trials, i, args.coverage_control
            )
        for mode, pack in measured.items():
            samples[mode][name] = pack
        print(
            "  " + " ".join(r["status"] for r in results.values()),
            file=sys.stderr,
            flush=True,
        )
        for tier, row in results.items():
            key = name + "/" + tier
            rows[key] = row
            if row["status"] == "compiled":
                jobs.append(
                    {
                        "id": key,
                        "source": str(ROOT / m["path"]),
                        "source_sha256": m["sha256"],
                        "module": str(dest / (tier + ".rbxmx")),
                        "module_sha256": row["module_sha256"],
                        "packet_sha256": row["packet_sha256"],
                    }
                )
    verify_geometry(args.blender, workspace, jobs, rows, args.colors)
    return rows, samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--trials", type=int, choices=range(1, 11), default=2)
    parser.add_argument(
        "--saved-timeout",
        type=int,
        default=1800,
        help="maximum seconds for each saved-file compilation (default 1800)",
    )
    parser.add_argument("--collection", choices=SOURCES)
    parser.add_argument(
        "--colors",
        action="store_true",
        help="also check independent five-view base color and coverage",
    )
    parser.add_argument("--only", action="append", help="exact model id, repeatable")
    parser.add_argument(
        "--saved-blend",
        action="store_true",
        help="standard policy on a saved Blender import",
    )
    parser.add_argument(
        "--coverage-control",
        action="store_true",
        help="report raster sample coverage control alongside brightness for native GLBs",
    )
    args = parser.parse_args()
    require(args.saved_timeout > 0, "saved timeout must be positive")
    require(
        not (args.saved_blend and args.coverage_control),
        "use native GLBs with coverage control",
    )
    args.exe = args.exe.resolve(strict=True)
    require(not args.output.exists(), "choose a new report path")
    args.blender = shutil.which(os.environ.get("BLENDER") or "blender")
    require(args.blender, "set BLENDER to your Blender executable")
    names = [args.collection] if args.collection else SOURCES
    manifests, models = load(names, args.only)
    binary = sha(args.exe)
    blender = sha(Path(args.blender))
    scripts = [
        "production_suite",
        "mobile_suite",
        "bench_mobile",
        "production_views",
        "mobile_views",
        "production_blend",
    ]
    if args.colors:
        scripts.append("production_colors")
    digests = {s: sha(ROOT / "scripts" / (s + ".py")) for s in scripts}
    with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
        rows, samples = run(args, models, Path(tmp))
    require(
        manifests == load(names, args.only)[0]
        and binary == sha(args.exe)
        and blender == sha(Path(args.blender))
        and all(sha(ROOT / "scripts" / (s + ".py")) == d for s, d in digests.items()),
        "inputs changed during run",
    )
    policies = {"standard": POLICIES["standard"]} if args.saved_blend else POLICIES
    require(
        set(rows) == {m["id"] + "/" + t for m in models for t in policies},
        "incomplete run",
    )
    report = {
        "system": platform.platform(),
        "binary_sha256": binary,
        "blender_sha256": blender,
        "scripts_sha256": digests,
        "manifests": manifests,
        "models": [m["id"] for m in models],
        "trials": args.trials,
        "policies": policies,
        "route": "saved-blend" if args.saved_blend else "native",
        "control_method": "coverage_control"
        if args.coverage_control
        else "compiler_control",
        "color_gate": {"scope": "opaque_base_color", "mae": 0.06, "iou": 0.95}
        if args.colors
        else None,
        "summary": summarize(rows, samples),
        "samples": samples,
        "rows": rows,
    }
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, allow_nan=False, separators=(",", ":"))
        file.write("\n")
    print(json.dumps(report["summary"], indent=2))
    return int(any(r["status"] != "passed" for r in rows.values()))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"Invalid benchmark: {exc}", file=sys.stderr)
        sys.exit(2)
