"""Rebuild the six stress cases and three showcase assets. Retain refusals."""

import argparse
import json
import os
import subprocess
from pathlib import Path

from edge_assets import verify
from mobile_suite import packet_cost, require, sha, verify_fit
from production_suite import verify_geometry
from quality_fit import STANDARD, compile_fit, score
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


def check_strategy(result, automatic, adaptive=False, bake_normals=False):
    require(
        result["visual"] == "coverage_control"
        and result.get("adaptive", False) is (adaptive or automatic)
        and result.get("bake_normals", False) is (bake_normals or automatic),
        "fit strategy mismatch",
    )
    if automatic:
        require(
            result["policy"]
            == {"source": "builtin", "target": "roblox-mobile", "profile": "standard"},
            "wrong optimization policy",
        )


def run(
    exe,
    work,
    blender,
    adaptive=False,
    bake_normals=False,
    automatic=False,
    production=False,
):
    require(not bake_normals or adaptive, "normal transfer requires adaptive fitting")
    options = OPTIONS + (["--adaptive"] if adaptive else [])
    if bake_normals:
        options.append("--bake-normals")
    if automatic:
        require(not adaptive, "automatic mode selects its own strategies")
        options = ["--target", "roblox-mobile", "--brief", "--json"]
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
            if production or m["id"] in wanted
        )
    require(len(models) == (30 if production else 9), "incomplete collection")
    rows = {}
    jobs = []
    binary = sha(exe)
    work.mkdir(parents=True)
    for model in models:
        key = model["id"]
        src = ROOT / model["path"]
        require(sha(src) == model["sha256"], "source changed")
        folder = work / key
        folder.mkdir()
        proc = subprocess.run(
            [exe, "optimize" if automatic else "fit", src, *options],
            cwd=folder,
            stdout=subprocess.PIPE,
            check=False,
        )
        (folder / "reply.json").write_bytes(proc.stdout)
        reply = json.loads(proc.stdout)
        require(proc.returncode == reply["exit"], "inconsistent exit")
        require(proc.returncode in (0, 1), reply.get("error", "invalid fit"))
        check_strategy(reply["result"], automatic, adaptive, bake_normals)
        require(sha(src) == model["sha256"], "source changed during fit")
        path = folder / "selected.rbxmx"
        row = verify_fit(
            model, "standard", folder, path, proc.returncode, reply["result"]
        )
        rows[key] = row
        if automatic and not proc.returncode:
            row["decisions"] = reply["result"]["selected"]["decisions"]
        print(key, row["status"], flush=True)
        row["source_sha256"] = model["sha256"]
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
    compare_models(blender, work, jobs, rows)
    # The standard layout can retain a silhouette or a material response lost
    # to adaptive reduction. Check it independently before suggesting a retry.
    fallback_rows = {}
    if automatic:
        fallback = work / "fallback"
        fallback.mkdir()
        retry = []
        for model in models:
            key = model["id"]
            if rows[key]["status"] == "passed":
                continue
            row = fallback_rows[key] = {}
            job = compile_fit(
                exe,
                {**model, "path": str(ROOT / model["path"])},
                fallback / key,
                "standard",
                STANDARD,
                row,
            )
            if job:
                retry.append({**job, "id": key})
        if retry:
            compare_models(blender, fallback, retry, fallback_rows)
    require(sha(exe) == binary, "compiler changed during edge suite")
    report = {
        "binary_sha256": binary,
        "options": options,
        "manifests": {k: sha(ROOT / p) for k, p in sources.items()},
        "rows": rows,
    }
    if automatic:
        report["standard_retry"] = fallback_rows
        report["verified"] = {
            k: "automatic"
            if r["status"] == "passed"
            else "standard"
            if fallback_rows[k]["status"] == "passed"
            else None
            for k, r in rows.items()
        }
    (work / "report.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print({k: v["status"] for k, v in rows.items()})
    if automatic:
        print("Independent selection", report["verified"])
        return all(report["verified"].values())
    return all(r["status"] == "passed" for r in rows.values())


def compare_models(blender, work, jobs, rows):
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
        score(row, json.loads((work / key / "lighting.json").read_bytes()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--blender", default=os.getenv("BLENDER") or "blender")
    parser.add_argument("--require-all", action="store_true")
    parser.add_argument("--adaptive", action="store_true")
    parser.add_argument("--bake-normals", action="store_true")
    parser.add_argument("--automatic", action="store_true")
    parser.add_argument(
        "--production", action="store_true", help="Include all 24 production assets"
    )
    args = parser.parse_args()
    if args.bake_normals and not args.adaptive:
        parser.error("--bake-normals requires --adaptive")
    passed = run(
        args.exe.resolve(strict=True),
        args.work.resolve(),
        args.blender,
        args.adaptive,
        args.bake_normals,
        args.automatic,
        args.production,
    )
    if args.require_all and not passed:
        raise SystemExit(1)
