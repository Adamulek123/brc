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
    load,
    require,
    sha,
    verify_geometry,
)


def inspect(exe, blender, work, lit=False):
    pins, models = load(SOURCES)
    policy = POLICIES["standard"]
    limits = {
        "triangles": policy["triangles"],
        "mesh_parts": policy["parts"],
        "packet_bytes": policy["packet_bytes"],
        "texture_rgba_bytes": policy["texture_bytes"],
    }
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
            and (code == 0) == bool(selected)
            and result["input"] == str(source),
            "invalid diagnostic response",
        )
        row = rows[name] = {"source_triangles": model["triangles"]}
        if not selected:
            require(
                result["resource_passed"] is False
                and not list(folder.rglob("Scene.rbxmx")),
                "unexpected refusal",
            )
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
    if lit:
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
        **(
            {"cycles_blender_sha256": sha(Path(shutil.which(blender) or blender))}
            if lit
            else {}
        ),
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--lit", action="store_true", help="include six extra Cycles views per source"
    )
    parser.add_argument(
        "--blender", default=os.getenv("BLENDER") or shutil.which("blender")
    )
    args = parser.parse_args()
    require(
        args.blender and not args.output.exists(), "need Blender and a fresh output"
    )
    with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
        report = inspect(
            args.exe.resolve(strict=True), args.blender, Path(tmp).resolve(), args.lit
        )
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, allow_nan=False, separators=(",", ":"))
        handle.write("\n")
