"""Run the pinned mobile budget matrix, verify packet bytes, then compare five independent views."""

import argparse
import base64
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
import xml.etree.ElementTree as ET
from pathlib import Path

import mobile_assets
from compare_glb import VIEW_SLOTS, valid_directions
from bench_mobile import ROOT, invoke, invoke_ready

# Archived mobile runs predate the explicit module pin. Keep their flags intact.
LEGACY_MOBILE = ["--target", "roblox-mobile", "--brief", "--json"]
MODULE_MOBILE = [*LEGACY_MOBILE, "--format", "module"]

MANIFEST = ROOT / "assets/mobile/sources.json"
SCRATCH = ROOT / ".local/mobile"
POLICIES = {
    "compact": {
        "triangles": 1500,
        "parts": 12,
        "texture_bytes": 98304,
        "packet_bytes": 800000,
    },
    "tight": {
        "triangles": 3000,
        "parts": 12,
        "texture_bytes": 524288,
        "packet_bytes": 1600000,
    },
    "standard": {
        "triangles": 6000,
        "parts": 24,
        "texture_bytes": 1310720,
        "packet_bytes": 3200000,
    },
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def work_env(work):
    return dict(
        os.environ,
        TEMP=str(work),
        TMP=str(work),
        TMPDIR=str(work),
        BLENDER_USER_RESOURCES=str(work / "user"),
        PYTHONDONTWRITEBYTECODE="1",
    )


def valid_fraction(value):
    return type(value) in (float, int) and 0 <= value <= 1


def check_coverage(candidate, *, required=True):
    coverage = candidate.get("coverage")
    if coverage is None and not required:
        return
    require(
        isinstance(coverage, dict)
        and type(coverage.get("union_samples")) is int
        and 0 < coverage["union_samples"] <= 4 * 256**2
        and all(valid_fraction(coverage.get(k)) for k in ("iou", "color")),
        "invalid sample coverage",
    )
    if required:
        require(
            all(
                valid_fraction(candidate["metrics"][k])
                and candidate["metrics"][k] == coverage[k]
                for k in ("iou", "color")
            ),
            "coverage metrics mismatch",
        )


def read_packet(module, *, require_maps=True):
    xml = ET.parse(module)
    (script,) = xml.findall("./Item[@class='ModuleScript']")
    (first,) = script.findall("./Item[@class='StringValue']")
    name = "Properties/string[@name='Name']"
    value = "Properties/string[@name='Value']"
    rest = first.findall("Item[@class='StringValue']")
    chunks = {chunk.findtext(name): chunk.findtext(value) for chunk in rest}
    numbers = [str(i) for i in range(1, len(rest) + 1)]
    require(chunks.keys() == set(numbers), "missing or duplicate packet chunk")
    raw = (first.findtext(value) + "".join(chunks[i] for i in numbers)).encode()
    key = hashlib.sha256(raw).hexdigest()
    require(first.findtext(name) == "model/1-" + key, "packet digest mismatch")
    packet = json.loads(raw)
    require(packet["parts"] and (not require_maps or packet["maps"]), "empty module")
    return raw, packet, key


def packet_cost(module):
    raw, packet, key = read_packet(module)
    triangles = parts = maps = 0
    for part in packet["parts"]:
        (indices,) = part["levels"]
        require(indices and len(indices) % 3 == 0, "invalid triangle data")
        triangles += len(indices) // 3
        parts += (len(indices) + 47999) // 48000
    for item in packet["maps"].values():
        size = item["size"]
        require(type(size) is int and 0 < size <= 256, "bad map dimensions")
        payload = base64.b64decode(item["rgba"], validate=True)
        require(len(payload) == size * size * 4, "bad map size")
        maps += len(payload)
    return {
        "triangles": triangles,
        "mesh_parts": parts,
        "packet_bytes": len(raw),
        "texture_rgba_bytes": maps,
    }, key


def trial(exe, model, tier, work, module, measure=invoke, automatic=False):
    source = str(ROOT / model["path"])
    if automatic:
        (work / "brc.json").write_text(
            json.dumps({"version": 1, "profiles": POLICIES}), encoding="utf-8"
        )
        request = {
            "op": "optimize",
            "format": "module",
            "input": source,
            "profile": tier,
            "brief": True,
        }
    else:
        request = {"fit": {"input": source, **POLICIES[tier]}, "brief": True}
    code, result, sample = measure(exe, work, request)
    if automatic:
        require(
            result["policy"]["profile"] == tier
            and "target" not in result["policy"]
            and result["policy"]["sha256"] == sha(work / "brc.json")
            and result["visual"] == "coverage_control",
            "wrong optimization profile",
        )
    else:
        require(result["visual"] == "compiler_control", "wrong visual strategy")
    row = verify_fit(model, tier, work, module, code, result)
    require(len(list(work.rglob("Scene.rbxmx"))) == int(code == 0), "extra module")
    return row, sample


def resource_limits(policy):
    return {
        "triangles": policy["triangles"],
        "mesh_parts": policy["parts"],
        "texture_rgba_bytes": policy["texture_bytes"],
        "packet_bytes": policy["packet_bytes"],
    }


def verify_fit(model, tier, work, module, code, result, *, limits=None):
    expected = resource_limits(POLICIES[tier] if limits is None else limits)
    require(
        result["limits"] == expected
        and all(type(n) is int for n in result["limits"].values()),
        "fit limits mismatch",
    )
    selected = result["selected"]
    require(code in (0, 1) and (code == 0) == (selected is not None), "bad selection")
    require(result["input"] == str(ROOT / model["path"]), "incorrect source")
    control = result["control"]
    row = {
        "source_triangles": control["source_triangles"],
        "control_map_bytes": control["texture_rgba_bytes"],
        "control_rgb": control["rgb_sha256"],
        "attempts": len(result["candidates"]) + int(code == 0),
    }
    coverage_control = result["visual"] == "coverage_control"
    if code:
        require(
            isinstance(result["candidates"], list)
            and result["candidates"]
            and (result["gate_passed"] is False or result["resource_passed"] is False),
            "missing refusal",
        )
        for candidate in result["candidates"]:
            if candidate.get("metrics") is not None:
                check_coverage(candidate, required=coverage_control)
            else:
                require(candidate.get("coverage") is None, "unexpected coverage on budget refusal")
        row.update(
            status="refused",
            misses=[
                {
                    k: c.get(k)
                    for k in (
                        "budget",
                        "atlas_size",
                        "violations",
                        "actual",
                        "metrics",
                        "coverage",
                    )
                }
                for c in result["candidates"]
            ],
        )
        return row
    src = work / selected["module"]
    require(src.resolve().is_relative_to(work.resolve()), "unexpected output path")
    manifest = json.loads(src.with_name("manifest.json").read_bytes())
    actual, key = packet_cost(src)
    require(
        manifest["studio_key"] == "model/1-" + key
        and manifest["source_sha256"] == model["sha256"],
        "source or packet hash mismatch",
    )
    require(
        actual == manifest["resources"]["actual"] == selected["actual"],
        "resource accounting mismatch",
    )
    for field, limit in expected.items():
        require(0 < actual[field] <= limit, f"over {field}")
    score = selected["metrics"]
    coverage = selected.get("coverage")
    require(
        coverage == manifest["comparison"].get("coverage"),
        "invalid sample coverage",
    )
    check_coverage(selected, required=coverage_control)
    if coverage_control:
        require(
            manifest["comparison"].get("method") == "coverage_control",
            "wrong coverage method",
        )
    require(
        manifest["gate_passed"]
        and result["gate_passed"]
        and result["resource_passed"]
        and selected["visual_passed"]
        and not selected["violations"],
        "unverified selection",
    )
    require(
        score == manifest["comparison"]["metrics"]
        and valid_fraction(score["iou"])
        and score["iou"] >= 0.95
        and valid_fraction(score["color"])
        and score["color"] <= 0.06,
        "bad metrics",
    )
    row.update(
        status="compiled",
        atlas=selected["atlas_size"],
        actual=actual,
        iou=score["iou"],
        color=score["color"],
        coverage=coverage,
        issues=selected["issue_counts"],
        module_sha256=sha(src),
    )
    if not module.exists():
        shutil.copyfile(src, module)
    return row


def verify_views(blender, workspace, jobs, *, script="mobile_views.py"):
    src = workspace / "jobs.json"
    dest = workspace / "views.json"
    src.write_text(json.dumps(jobs), encoding="utf-8")
    cmd = [
        blender,
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        "--python",
        str(ROOT / "scripts" / script),
        "--",
        str(src),
        str(dest),
    ]
    proc = subprocess.run(
        cmd, cwd=workspace, capture_output=True, check=False, timeout=1200
    )
    if proc.returncode:
        raise RuntimeError((proc.stdout + proc.stderr)[-1800:])
    scores = json.loads(dest.read_bytes())
    require(
        [r["id"] for r in scores] == [r["id"] for r in jobs],
        "missing or reordered comparisons",
    )
    return scores


def silhouette_passed(score):
    if "error" in score:
        require(score["passed"] is False, "silhouette gate mismatch")
        return False
    values = score["ious"]
    require(
        len(values) == len(VIEW_SLOTS)
        and all(map(valid_fraction, values))
        and valid_directions(score["directions"]),
        "invalid silhouette data",
    )
    passed = min(values) >= 0.95
    require(passed is score["passed"], "silhouette gate mismatch")
    return passed


def apply_views(rows, scores):
    for score in scores:
        row = rows[score["id"]]
        passed = silhouette_passed(score)
        if "error" in score:
            row.update(status="invalid", error=score["error"])
            continue
        row.update(
            status="passed" if passed else "silhouette",
            views=score["ious"],
            directions=score["directions"],
        )


def run_packs(args, tasks, workspace):
    rows, jobs = {}, []
    for start in range(0, len(tasks), args.pack_size):
        group = tasks[start : start + args.pack_size]
        specs = [
            {"input": str(ROOT / model["path"]), **POLICIES[tier]}
            for model, tier in group
        ]
        keys = [m["id"] + "/" + t for m, t in group]
        print(f"Fitting pack {start + 1}/{len(tasks)}", file=sys.stderr, flush=True)
        for n in range(args.trials):
            with tempfile.TemporaryDirectory(dir=workspace) as tmp:
                work = Path(tmp)
                code, result, sample = args.measure(args.exe, work, specs)
                replies = result["fits"]
                require(max(r["exit"] for r in replies) == code, "bad pack exit")
                published = set()
                for i, (key, (model, tier), reply) in enumerate(
                    zip(keys, group, replies, strict=True)
                ):
                    module = workspace / f"{start + i}.rbxmx"
                    fit = reply["result"]
                    require(
                        fit["visual"] == "compiler_control", "wrong visual strategy"
                    )
                    row = verify_fit(model, tier, work, module, reply["exit"], fit)
                    require(not n or rows[key] == row, "unstable packed fit")
                    rows[key] = row
                    if reply["exit"] == 0:
                        src = work / fit["selected"]["module"]
                        require(src not in published, "shared output path")
                        published.add(src)
                        if not n:
                            jobs.append(
                                {
                                    "id": key,
                                    "source": fit["input"],
                                    "module": str(module),
                                }
                            )
                require(
                    set(work.rglob("Scene.rbxmx")) == published, "unexpected modules"
                )
                args.packs.append(dict(keys=keys, trial=n, **sample))
    return rows, jobs


def run(args, models, workspace):
    rows = {}
    jobs = []
    tasks = []
    for i, model in enumerate(models):
        if not args.pack_size and i % 20 == 0:
            print(f"Fitting {i + 1}/{len(models)}", file=sys.stderr, flush=True)
        tiers = list(POLICIES)
        for tier in tiers[i % len(tiers) :] + tiers[: i % len(tiers)]:
            if args.pack_size:
                tasks.append((model, tier))
                continue
            key = model["id"] + "/" + tier
            module = workspace / f"{len(rows)}.rbxmx"
            samples = []
            try:
                for _ in range(args.trials):
                    with tempfile.TemporaryDirectory(dir=workspace) as work:
                        row, sample = trial(
                            args.exe,
                            model,
                            tier,
                            Path(work),
                            module,
                            args.measure,
                            args.automatic,
                        )
                    require(
                        not samples or rows[key] == row, "unstable output across trials"
                    )
                    rows[key] = row
                    samples.append(sample)
                row["samples"] = samples
                if row["status"] == "compiled":
                    jobs.append(
                        {
                            "id": key,
                            "source": str(ROOT / model["path"]),
                            "module": str(module),
                        }
                    )
            except (
                ValueError,
                TypeError,
                KeyError,
                OSError,
                ET.ParseError,
                subprocess.TimeoutExpired,
            ) as e:
                rows[key] = {
                    "status": "invalid",
                    "error": str(e).replace(str(ROOT), "<root>")[:500],
                }
    if args.pack_size:
        rows, jobs = run_packs(args, tasks, workspace)
    if jobs and not args.compile_only:
        print(
            f"Comparing {len(jobs)} modules against Blender imports",
            file=sys.stderr,
            flush=True,
        )
        apply_views(rows, verify_views(args.blender, workspace, jobs))
    return rows


def summarize(rows):
    out = {}
    for tier in POLICIES:
        group = [v for k, v in rows.items() if k.endswith("/" + tier)]
        times = [s for r in group for s in r.get("samples", [])]
        report = {"status": dict(collections.Counter(r["status"] for r in group))}
        if times:
            walls = sorted(s["wall_ms"] for s in times)
            report.update(
                median_ms=statistics.median(walls),
                p95_ms=walls[math.ceil(0.95 * len(walls)) - 1],
                peak_bytes=max(s["peak_bytes"] for s in times),
            )
        out[tier] = report
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--trials", type=int, choices=range(1, 11), default=1)
    parser.add_argument(
        "--split", choices=["all", "development", "holdout"], default="all"
    )
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--pack-size",
        type=int,
        default=0,
        metavar="N",
        help="Measure one process per N fits (1..64), default separate invocations",
    )
    parser.add_argument(
        "--ready-worker",
        action="store_true",
        help="Time one request per worker after a capabilities handshake",
    )
    parser.add_argument("--compile-only", action="store_true")
    parser.add_argument(
        "--automatic",
        action="store_true",
        help="Exercise optimize with all three project profiles",
    )
    parser.add_argument("--blender", default=os.getenv("BLENDER") or "blender")
    args = parser.parse_args()
    if args.automatic and args.pack_size:
        parser.error("automatic strategy requires individual jobs")
    if not 0 <= args.pack_size <= 64:
        parser.error("pack size must be 0..64")
    args.packs = []
    args.measure = invoke_ready if args.ready_worker else invoke
    args.exe = args.exe.resolve(strict=True)
    if args.output.exists():
        parser.error("choose a fresh report path")
    if not args.compile_only:
        blender = shutil.which(args.blender)
        if not blender:
            parser.error("set BLENDER or --blender")
        args.blender = str(Path(blender).resolve())
    catalog = MANIFEST.read_bytes()
    manifest_digest = hashlib.sha256(catalog).hexdigest()
    sources, models = mobile_assets.catalog(json.loads(catalog))
    if args.split != "all":
        models = [
            m
            for m in models
            if (int(m["sha256"][:8], 16) % 5 == 0) == (args.split == "holdout")
        ]
    if args.limit is not None:
        if args.limit < 1:
            parser.error("--limit must be positive")
        models = models[: args.limit]
    require(models, "no inputs")
    mobile_assets.verify(sources, models)
    require(sha(MANIFEST) == manifest_digest, "mobile manifest changed")
    SCRATCH.mkdir(parents=True, exist_ok=True)
    exe_digest = sha(args.exe)
    blender_digest = None if args.compile_only else sha(Path(args.blender))
    views = ROOT / "scripts/mobile_views.py"
    views_digest = sha(views)
    with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
        rows = run(args, models, Path(tmp))
    require(
        sha(args.exe) == exe_digest and len(rows) == len(models) * len(POLICIES),
        "incomplete or changed run",
    )
    mobile_assets.verify(sources, models)
    require(sha(MANIFEST) == manifest_digest, "mobile manifest changed")
    if not args.compile_only:
        require(
            sha(Path(args.blender)) == blender_digest and sha(views) == views_digest,
            "Blender or view script changed",
        )
    summary = summarize(rows)
    report = {
        "system": platform.platform(),
        "transport": "ready-worker" if args.ready_worker else "fresh-process",
        "binary_sha256": exe_digest,
        "blender_sha256": blender_digest,
        "coverage": "compiler-only"
        if args.compile_only
        else "compiler-and-blender-geometry",
        "manifest_sha256": manifest_digest,
        "views_sha256": views_digest,
        "split": args.split,
        "models": len(models),
        "trials": args.trials,
        "policies": POLICIES,
        "summary": summary,
        "rows": rows,
    }
    if args.automatic:
        report["automatic"] = True
    if args.pack_size:
        report["pack_size"] = args.pack_size
        report["packs"] = args.packs
        report["pack_totals"] = {
            "wall_ms": sum(p["wall_ms"] for p in args.packs),
            "peak_bytes": max(p["peak_bytes"] for p in args.packs),
        }
        print(json.dumps(report["pack_totals"]))
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(report, f, allow_nan=False, separators=(",", ":"))
        f.write("\n")
    print(json.dumps(summary, indent=2))
    if any(r["status"] == "invalid" for r in rows.values()):
        return 2
    return int(
        any(
            r["status"] != ("compiled" if args.compile_only else "passed")
            for r in rows.values()
        )
    )


if __name__ == "__main__":
    sys.exit(main())
