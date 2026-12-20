"""Rebuild the six stress cases and three showcase assets. Retain refusals."""

import argparse
import json
import os
import subprocess
from pathlib import Path

from edge_assets import verify
from mobile_suite import packet_cost, require, sha, verify_fit
from production_suite import verify_geometry
from showcase_render import CASES, ROOT

OPTIONS = [
    "--triangles",
    "6000",
    "--parts",
    "24",
    "--texture-bytes",
    "1310720",
    "--packet-bytes",
    "3200000",
    "--coverage-control",
    "--brief",
    "--json",
]


def run(exe, work, blender, adaptive=False, bake_normals=False):
    require(not bake_normals or adaptive, "normal transfer requires adaptive fitting")
    options = OPTIONS + (["--adaptive"] if adaptive else [])
    if bake_normals:
        options.append("--bake-normals")
    sources = {
        "edge": "assets/edge/sources.json",
        **{k: f"assets/production/{k}.json" for k in ("khronos", "polyhaven")},
    }
    wanted = {v[0] for v in CASES.values()}
    models = verify()
    for name in ("khronos", "polyhaven"):
        models.extend(
            m
            for m in json.loads((ROOT / sources[name]).read_bytes())["models"]
            if m["id"] in wanted
        )
    require(len(models) == 9, "incomplete collection")
    rows = {}
    jobs = []
    work.mkdir(parents=True)
    for model in models:
        key = model["id"]
        src = ROOT / model["path"]
        require(sha(src) == model["sha256"], "source changed")
        folder = work / key
        folder.mkdir()
        proc = subprocess.run(
            [exe, "fit", src, *options], cwd=folder, stdout=subprocess.PIPE, check=False
        )
        (folder / "reply.json").write_bytes(proc.stdout)
        reply = json.loads(proc.stdout)
        require(proc.returncode == reply["exit"], "inconsistent exit")
        require(proc.returncode in (0, 1), reply.get("error", "invalid fit"))
        require(
            reply["result"].get("adaptive", False) is adaptive
            and reply["result"].get("bake_normals", False) is bake_normals,
            "fit strategy mismatch",
        )
        path = folder / "selected.rbxmx"
        row = verify_fit(
            model, "standard", folder, path, proc.returncode, reply["result"]
        )
        rows[key] = row
        row["source_sha256"] = sha(src)
        if proc.returncode:
            continue
        subprocess.run(
            [exe, "verify", path, "--json"], check=True, stdout=subprocess.PIPE
        )
        row["packet_sha256"] = packet_cost(path)[1]
        jobs.append(
            {
                "id": key,
                "source": str(src),
                "module": str(path),
                "source_sha256": sha(src),
                "module_sha256": sha(path),
                "packet_sha256": row["packet_sha256"],
            }
        )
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
            ROOT / "scripts/verify_lighting.py",
            "--",
            work,
            "--straight-alpha",
        ],
        check=True,
    )
    verify_geometry(blender, work, jobs, rows, colors=True)
    for job in jobs:
        key = job["id"]
        row = rows[key]
        for kind in ["source", "module"]:
            require(sha(Path(job[kind])) == row[kind + "_sha256"], "changed input")
        row["independent_only"] = row.pop("status")
        light = json.loads((work / key / "lighting.json").read_bytes())
        require(
            light["scope"] == "cycles_agx_straight_alpha"
            and len(light["views"]) == 6
            and light["passed"]
            == all(v["iou"] >= 0.95 and v["color"] <= 0.06 for v in light["views"]),
            "invalid lighting",
        )
        row["cycles"] = light
        row["status"] = (
            row["independent_only"]
            if row["independent_only"] != "passed" or light["passed"]
            else "lighting"
        )
    report = {
        "binary_sha256": sha(exe),
        "options": options,
        "manifests": {k: sha(ROOT / p) for k, p in sources.items()},
        "rows": rows,
    }
    (work / "report.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print({k: v["status"] for k, v in rows.items()})
    return all(r["status"] == "passed" for r in rows.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--blender", default=os.getenv("BLENDER") or "blender")
    parser.add_argument("--require-all", action="store_true")
    parser.add_argument("--adaptive", action="store_true")
    parser.add_argument("--bake-normals", action="store_true")
    args = parser.parse_args()
    if args.bake_normals and not args.adaptive:
        parser.error("--bake-normals requires --adaptive")
    passed = run(
        args.exe.resolve(strict=True),
        args.work.resolve(),
        args.blender,
        args.adaptive,
        args.bake_normals,
    )
    if args.require_all and not passed:
        raise SystemExit(1)
