"""Run the independently pinned prop set with the default mobile optimizer."""

import argparse
import json
import os
import subprocess
from collections import Counter
from pathlib import Path

from check_visual_release import CAPS, check_views, validate
from edge_suite import check_strategy, compare_models, run_fit
from mobile_suite import LEGACY_MOBILE, MODULE_MOBILE, ROOT, packet_cost, require, sha, valid_fraction, verify_fit
from production_polyhaven import verify
from production_suite import check_miss
from quality_fit import render_job

PINS = ROOT / "assets/production/unseen.json"


def models(fetch):
    source = json.loads(PINS.read_bytes())["models"]
    previous = {
        file: json.loads((ROOT / "assets" / (file + ".json")).read_bytes())["models"]
        for file in (
            "edge/sources",
            "production/khronos",
            "production/polyhaven",
            "mobile/sources",
        )
    }
    known = {m["sha256"] for group in previous.values() for m in group}
    assets = {m["asset"] for m in previous["production/polyhaven"]}
    assets.update(m["id"] for m in previous["edge/sources"])
    require(
        len(source) == 30
        and all(len({m[k] for m in source}) == 30 for k in ("asset", "sha256", "id")),
        "expected 30 distinct props",
    )
    for m in source:
        require(
            m["sha256"] not in known
            and m["asset"] not in assets
            and m["id"] == "ph-" + m["asset"].replace("_", "-"),
            "overlap or unexpected ID",
        )
    for m in source:
        verify(m, fetch)
    return source


def packet_refit(previous, miss):
    """Match the single conditional retry in src/scene/search/refine.rs."""
    if (
        previous["violations"] != ["packet_bytes"]
        or previous["atlas_size"] not in (128, 256)
        or miss["atlas_size"] != previous["atlas_size"]
    ):
        return False
    costs = previous["actual"]
    triangles = costs["triangles"]
    texture = costs["texture_rgba_bytes"]
    payload = (4 * texture + 2) // 3
    cap = CAPS["packet_bytes"]
    if triangles < 64 or texture < 65536 or payload >= cap:
        return False
    target = triangles * (cap - payload) * 97 // ((costs["packet_bytes"] - payload) * 100)
    # Directional strips retry with compact UVs at the original budget.
    return target * 4 >= triangles * 3 and miss["budget"] in (target, previous["budget"])


def check_refusal(row):
    misses = row.get("misses")
    require(
        isinstance(misses, list) and misses and row["attempts"] == len(misses),
        "missing refusal evidence",
    )
    attempts = Counter()
    for miss in misses:
        require(
            isinstance(miss, dict)
            and {"budget", "atlas_size", "violations", "actual", "metrics", "coverage"}
            <= miss.keys()
            and type(miss["budget"]) is int
            and type(miss["atlas_size"]) is int,
            "incomplete refusal",
        )
        attempts[miss["budget"], miss["atlas_size"]] += 1
        check_miss(miss, CAPS)
        metrics, coverage = miss["metrics"], miss["coverage"]
        if metrics is None:
            require(coverage is None, "unexpected score on budget refusal")
            continue
        require(
            isinstance(metrics, dict)
            and isinstance(coverage, dict)
            and all(
                valid_fraction(metrics.get(k)) and coverage.get(k) == metrics[k]
                for k in ("iou", "color")
            )
            and type(coverage.get("union_samples")) is int
            and 0 < coverage["union_samples"] <= 4 * 256**2
            and (metrics["iou"] < 0.95 or metrics["color"] > 0.06),
            "unexplained visual refusal",
        )
    # Each transfer may get one additional attempt without normal transfer.
    expected = {
        (CAPS["triangles"] // d, n) for d in (1, 2, 4) for n in (256, 128, 64, 32)
    }
    require(expected <= attempts.keys(), "incomplete fit search")
    extra = attempts - Counter({pair: 2 for pair in expected})
    if extra:
        require(extra.total() == 1, "unexpected fit retry")
        pair = next(iter(extra))
        indices = [
            i for i, miss in enumerate(misses)
            if (miss["budget"], miss["atlas_size"]) == pair
        ]
        # A compact refit is the third consecutive attempt after a normal fallback.
        i = indices[-1]
        require(
            i > 0
            and (pair not in expected or indices == [i - 2, i - 1, i])
            and packet_refit(misses[i - 1], misses[i]),
            "unexpected fit retry",
        )


def check_regressions(rows, inputs, pin):
    """Allow only explicitly recorded failures. Never count them as passes."""
    require(pin["manifest_sha256"] == sha(PINS), "unreviewed corpus")
    expected = {m["id"]: m["sha256"] for m in inputs}
    require(
        rows.keys() == pin["rows"].keys() == expected.keys(), "missing or extra models"
    )
    for key, row in rows.items():
        require(row["source_sha256"] == expected[key], "source identity mismatch")
        previous = pin["rows"][key]
        if row["status"] == "refused":
            check_refusal(row)
        else:
            validate(row, previous.get("directions"))
            if previous["status"] != "refused":
                check_views(key, row, previous)
        if row["status"] != "passed":
            require(row["status"] == previous["status"], f"new failure on {key}")
            print(f"::warning::{key} remains unapproved ({row['status']}).")


def run(exe, work, blender, fetch, regression):
    manifest = sha(PINS)
    inputs = models(fetch)
    work.mkdir(parents=True)
    jobs = []
    rows = {}
    opts = MODULE_MOBILE
    binary = sha(exe)
    for model in inputs:
        key = model["id"]
        folder = work / key
        folder.mkdir()
        src = ROOT / model["path"]
        code, reply = run_fit(folder, [exe, "optimize", src, *opts], timeout=300)
        require(sha(src) == model["sha256"], "source changed during fit")
        if code == 2:
            rows[key] = {"source_sha256": model["sha256"], "status": "error"}
            print(key, reply.get("error"), flush=True)
            continue
        r = reply["result"]
        check_strategy(r, automatic=True)
        path = folder / "selected.rbxmx"
        row = rows[key] = verify_fit(model, "standard", folder, path, code, r)
        row["source_sha256"] = model["sha256"]
        print(key, row["status"], flush=True)
        if code:
            continue
        row["packet_sha256"] = packet_cost(path)[1]
        verified = json.loads(
            subprocess.check_output(
                [exe, "verify", path, "--sha256", row["module_sha256"], "--json"]
            )
        )["result"]
        require(
            verified["packet_valid"] is True
            and verified["packet_sha256"] == row["packet_sha256"],
            "invalid verified module",
        )
        jobs.append(render_job(key, src, path, row))
    compare_models(blender, work, jobs, rows)
    require(
        sha(exe) == binary and sha(PINS) == manifest,
        "compiler or source manifest changed",
    )
    result = {
        "binary_sha256": binary,
        "manifest_sha256": sha(PINS),
        "options": opts,
        "rows": rows,
    }
    (work / "report.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    totals = Counter(r["status"] for r in rows.values())
    print(totals)
    if totals["error"]:
        return 2
    if regression:
        pin = json.loads((ROOT / "docs/measurements/unseen-windows.json").read_bytes())
        require(pin["options"] in (LEGACY_MOBILE, opts), "unexpected optimizer flags")
        check_regressions(rows, inputs, pin)
        return 0
    return int(totals["passed"] != len(inputs))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("exe", type=Path)
    p.add_argument("work", type=Path)
    p.add_argument(
        "--regression",
        action="store_true",
        help="fail on new misses, warn about pinned failures",
    )
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--blender", default=os.getenv("BLENDER") or "blender")
    a = p.parse_args()
    raise SystemExit(
        run(
            a.exe.resolve(strict=True),
            a.work.resolve(),
            a.blender,
            a.fetch,
            a.regression,
        )
    )
