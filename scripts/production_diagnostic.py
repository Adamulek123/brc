"""Inspect a standard-budget candidate even when its lit gate would refuse it.

No module survives the run. Independent checks never grant a release verdict.
"""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from bench_mobile import invoke
from mobile_suite import packet_cost
from production_suite import (
    POLICIES,
    ROOT,
    SCRATCH,
    SOURCES,
    check_miss,
    load,
    require,
    resource_limits,
    sha,
    verify_geometry,
)


def check_lighting(evidence):
    views = evidence["views"]
    expected = [
        (pitch, yaw, power)
        for pitch, yaw in ((-15, 20), (35, 115), (60, 230))
        for power in (0.25, 1.0)
    ]
    require(
        evidence["scope"] == "cycles_agx_rgba"
        and evidence["samples"] == 16
        and [(v["pitch"], v["yaw"], v["light_scale"]) for v in views] == expected,
        "invalid lighting trials",
    )
    for v in views:
        require(
            all(type(v[k]) in (float, int) and 0 <= v[k] <= 1 for k in ("color", "iou"))
            and v["passed"] is (v["color"] <= 0.06 and v["iou"] >= 0.95),
            "invalid lighting verdict",
        )
    require(
        evidence["passed"] is all(v["passed"] for v in views),
        "lighting aggregate mismatch",
    )


def failures(report):
    missed = {}
    for name, row in report["rows"].items():
        reasons = []
        if row["independent_only"] != "passed":
            reasons.append(row["independent_only"])
        if "cycles" in row:
            check_lighting(row["cycles"])
            if not row["cycles"]["passed"]:
                reasons.append("cycles")
        elif "cycles_blender_sha256" in report:
            require(row["independent_only"] == "budget", "missing lighting views")
        if reasons:
            missed[name] = reasons
    return missed


def inspect(exe, blender, work, lit=False):
    pins, models = load(SOURCES)
    policy = POLICIES["standard"]
    limits = resource_limits(policy)
    digest = sha(exe)
    rows, jobs = {}, []
    for model in models:
        name = model["id"]
        print(name, flush=True)
        source = ROOT / model["path"]
        folder = work / name
        folder.mkdir()
        request = dict(policy, input=str(source), budget_only=True)
        code, reply, _ = invoke(exe, folder, [request], timeout=600)
        (item,) = reply["fits"]
        result = item["result"]
        selected = result["selected"]
        require(
            code == item["exit"]
            and code in (0, 1)
            and (code == 0) == (selected is not None)
            and result["input"] == str(source),
            "invalid diagnostic response",
        )
        row = rows[name] = {"source_triangles": model["triangles"]}
        if selected is None:
            require(
                result["resource_passed"] is False
                and result["limits"] == limits
                and result["candidates"]
                and not list(folder.rglob("Scene.rbxmx")),
                "unexpected refusal",
            )
            for attempt in result["candidates"]:
                check_miss(attempt, limits)
                require(attempt["violations"], "missing budget violation")
            row.update(
                status="budget",
                violations=[c["violations"] for c in result["candidates"]],
            )
            continue
        module = (folder / selected["module"]).resolve(strict=True)
        require(
            module.is_relative_to(folder)
            and list(folder.rglob("Scene.rbxmx")) == [module],
            "unexpected publication",
        )
        actual, packet = packet_cost(module)
        manifest = json.loads(module.with_name("manifest.json").read_bytes())
        require(
            actual == selected["actual"] == manifest["resources"]["actual"]
            and all(0 < actual[k] <= v for k, v in limits.items())
            and manifest["studio_key"] == "model/1-" + packet
            and manifest["source_sha256"] == model["sha256"],
            "diagnostic identity mismatch",
        )
        row.update(
            status="compiled",
            actual=actual,
            module_sha256=sha(module),
            packet_sha256=packet,
        )
        jobs.append(
            {
                "id": name,
                "source": str(source),
                "source_sha256": model["sha256"],
                "module": str(module),
                "module_sha256": row["module_sha256"],
                "packet_sha256": packet,
            }
        )
    blender_digest = None
    if jobs:
        require(blender, "need Blender for independent views")
        blender = Path(shutil.which(blender) or blender).absolute()
        blender_digest = sha(blender)
    if lit and jobs:
        (work / "lights.json").write_text(json.dumps(jobs), encoding="utf-8")
        subprocess.run(
            [
                blender,
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                str(ROOT / "scripts/verify_lighting.py"),
                "--",
                str(work),
            ],
            check=True,
            timeout=3600,
        )
        for job in jobs:
            name = job["id"]
            require(
                sha(Path(job["module"])) == job["module_sha256"]
                and sha(Path(job["source"])) == job["source_sha256"],
                "lit inputs changed",
            )
            rows[name]["cycles"] = json.loads(
                (work / name / "lighting.json").read_bytes()
            )
    verify_geometry(blender, work, jobs, rows, colors=True)
    if jobs:
        require(sha(blender) == blender_digest, "Blender changed during run")
    require(sha(exe) == digest, "executable changed")
    for row in rows.values():
        status = row.pop("status")
        require(
            status in ("passed", "budget", "color", "color_coverage", "silhouette"),
            "incomplete measurement",
        )
        row["independent_only"] = status
    return {
        "binary_sha256": digest,
        "manifests": pins,
        "limits": limits,
        "lit_gate_evaluated": False,
        "diagnostic_only": True,
        **({"cycles_blender_sha256": blender_digest} if lit else {}),
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--require-all",
        action="store_true",
        help="exit 1 after saving the report if any requested comparison fails",
    )
    parser.add_argument(
        "--lit", action="store_true", help="include six extra Cycles views per source"
    )
    parser.add_argument(
        "--blender", default=os.getenv("BLENDER") or shutil.which("blender")
    )
    args = parser.parse_args()
    require(not args.output.exists(), "need a fresh output")
    with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
        report = inspect(
            args.exe.resolve(strict=True), args.blender, Path(tmp).resolve(), args.lit
        )
    missed = failures(report)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, allow_nan=False, separators=(",", ":"))
        handle.write("\n")
    print(json.dumps({"tested": len(report["rows"]), "failures": missed}))
    if args.require_all and missed:
        raise SystemExit(1)
