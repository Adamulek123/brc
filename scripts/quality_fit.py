"""Choose between mobile fits using independent Blender checks.

python scripts/quality_fit.py target/release/brc model.glb .local/quality/run1
    [--blender PATH] [--sha256 EXPECTED] [--triangles 3000] [--parts 12]
    [--texture-bytes 524288] [--packet-bytes 1600000] [--no-bake-normals]

Provide a trusted, standalone static GLB and a fresh work directory. Limits may
only tighten the standard mobile budget. All fits use coverage control. Each
compiled module must pass packet verification, five silhouette and opaque RGB
views, and six straight-alpha Cycles views. These are Blender checks, not Studio
captures. The winner minimizes the worst fraction of any independent error
limit consumed. Ties prefer smaller packets, then the original allocation.

Read the JSON line on stdout. Exit 0 selects a verified module in its evidence
directory, 1 means all strategies missed and 2 means invalid input or evidence.
Keep the directory for report.json, compiler replies, failed trials and renders.
"""

import argparse
import json
import os
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from mobile_suite import POLICIES, ROOT, packet_cost, require, sha, verify_fit
from production_suite import refusal, verify_geometry

STANDARD = POLICIES["standard"]
VIEWS = {(p, y, s) for p, y in ((-15, 20), (35, 115), (60, 230)) for s in (0.25, 1.0)}


def source_digest(src, expected):
    require(src.suffix.lower() == ".glb", "expected a standalone .glb")
    with src.open("rb") as file:
        magic, version, length, size, kind = struct.unpack("<4sIII4s", file.read(20))
        require(
            magic == b"glTF"
            and version == 2
            and kind == b"JSON"
            and 20 + size <= length <= src.stat().st_size,
            "invalid GLB header",
        )
        doc = json.loads(file.read(size))
    for group in ("buffers", "images"):
        for item in doc.get(group, []):
            require(
                "uri" not in item or item["uri"].startswith("data:"),
                "embed external images and buffers before quality fitting",
            )
    digest = sha(src)
    require(expected is None or expected.lower() == digest, "source SHA-256 mismatch")
    return digest


def brc(folder, args, log):
    proc = subprocess.run(
        [*args, "--json"], check=False, cwd=folder, capture_output=True, timeout=600
    )
    (folder / log).write_bytes(proc.stdout)
    reply = json.loads(proc.stdout)
    require(
        proc.returncode == reply["exit"] and proc.returncode in (0, 1),
        reply.get("error", "invalid compiler response"),
    )
    return proc.returncode, reply["result"]


def limit_args(limits):
    for field, value in limits.items():
        yield "--" + field.replace("_", "-")
        yield str(value)


def compile_fit(exe, model, folder, key, limits, row):
    folder.mkdir()
    options = ["--coverage-control", "--brief", *limit_args(limits)]
    if key in {"adaptive", "baked"}:
        options.append("--adaptive")
    if key == "baked":
        options.append("--bake-normals")
    code, result = brc(folder, [exe, "fit", model["path"], *options], "reply.json")
    require(
        result["visual"] == "coverage_control"
        and result.get("adaptive", False) is (key in {"adaptive", "baked"})
        and result.get("bake_normals", False) is (key == "baked"),
        "fit policy mismatch",
    )
    path = folder / "candidate.rbxmx"
    require(sha(Path(model["path"])) == model["sha256"], "source changed during fit")
    row.update(verify_fit(model, "standard", folder, path, code, result, limits=limits))
    row["source_sha256"] = model["sha256"]
    if code:
        refusal(row, result)
        return None
    row["packet_sha256"] = packet_cost(path)[1]
    code, checked = brc(
        folder, [exe, "verify", path, "--sha256", row["module_sha256"]], "verify.json"
    )
    require(
        code == 0
        and checked["packet_valid"] is True
        and checked["gate_passed"] is True
        and all(checked[f] == row[f] for f in ("packet_sha256", "module_sha256")),
        "module verification failed",
    )
    return render_job(key, model["path"], path, row)


def render_job(key, source, path, row):
    return {
        "id": key,
        "source": str(source),
        "module": str(path),
        **{k: row[k] for k in ("source_sha256", "module_sha256", "packet_sha256")},
    }


def render_lighting(
    blender, work, jobs, *, straight_alpha, share_quality_renders=False, **options
):
    if not jobs:
        return
    (work / "lights.json").write_text(json.dumps(jobs), encoding="utf-8")
    command = [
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
    ]
    if straight_alpha:
        command.append("--straight-alpha")
    if share_quality_renders:
        command.append("--share-quality-renders")
    subprocess.run(command, check=True, **options)


def score(row, light):
    views = light["views"]
    require(
        light["scope"] == "cycles_agx_straight_alpha"
        and light["samples"] == 16
        and len(views) == 6
        and all(type(v["light_scale"]) in (int, float) for v in views)
        and {(v["pitch"], v["yaw"], v["light_scale"]) for v in views} == VIEWS,
        "missing or unexpected lighting view",
    )
    masks = row["views"] + row["base_color"]["ious"]
    colors = row["base_color"]["colors"].copy()
    for v in views:
        masks.append(v["iou"])
        colors.append(v["color"])
        require(
            v["passed"] is (v["iou"] >= 0.95 and v["color"] <= 0.06),
            "lighting gate mismatch",
        )
    require(
        all(type(x) in (float, int) and 0 <= x <= 1 for x in masks + colors)
        and light["passed"] is all(v["passed"] for v in views),
        "invalid independent score",
    )
    row["cycles"] = light
    row["independent_only"] = row["status"]
    if row["status"] == "passed" and not light["passed"]:
        row["status"] = "lighting"
    row["worst_iou"] = min(masks)
    row["worst_color"] = max(colors)
    row["worst_fraction"] = max(
        (1 - row["worst_iou"]) / 0.05, row["worst_color"] / 0.06
    )


def choose(rows, bake_normals=False):
    expected = {"standard", "adaptive"}
    if bake_normals:
        expected.add("baked")
    require(set(rows) == expected, "incomplete search")
    rank = []
    for key, row in rows.items():
        require(
            row["status"]
            in {
                "passed",
                "budget",
                "visual",
                "color",
                "color_coverage",
                "silhouette",
                "lighting",
            },
            "invalid comparison",
        )
        if row["status"] == "passed":
            require(
                row["worst_iou"] >= 0.95
                and row["worst_color"] <= 0.06
                and row["cycles"]["passed"]
                and row["base_color"]["passed"],
                "unverified candidate",
            )
            rank.append(
                (
                    row["worst_fraction"],
                    row["actual"]["packet_bytes"],
                    key != "standard",
                    key,
                )
            )
    return min(rank)[-1] if rank else None


def search(exe, model, work, blender, report):
    jobs = []
    rows = report["rows"]
    bake_normals = report.get("bake_normals", False)
    for key in (
        ("standard", "adaptive", "baked") if bake_normals else ("standard", "adaptive")
    ):
        rows[key] = {}
        try:
            job = compile_fit(exe, model, work / key, key, report["limits"], rows[key])
            if job:
                jobs.append(job)
        except (
            ValueError,
            KeyError,
            TypeError,
            OSError,
            subprocess.SubprocessError,
        ) as exc:
            rows[key].update(status="invalid", error=str(exc))
    if jobs:
        verify_geometry(blender, work, jobs, rows, colors=True)
        with (work / "blender.log").open("wb") as log:
            render_lighting(
                blender,
                work,
                jobs,
                straight_alpha=True,
                share_quality_renders=True,
                cwd=work,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=2400,
            )
        origins = {}
        for job in jobs:
            key = job["id"]
            require(
                sha(Path(job["module"])) == job["module_sha256"],
                "module changed during checks",
            )
            light = json.loads((work / key / "lighting.json").read_bytes())
            expected = {}
            for label in ("source", "module"):
                origin = origins.setdefault((label, job[label + "_sha256"]), key)
                if origin != key:
                    expected[label] = origin
            require(
                light.get("renders_from", {}) == expected,
                f"{key} lighting render provenance mismatch",
            )
            score(rows[key], light)
    require(
        sha(Path(model["path"])) == model["sha256"]
        and sha(exe) == report["binary_sha256"],
        "source or compiler changed during search",
    )
    winner = choose(rows, bake_normals)
    if winner is None:
        return 1
    row = rows[winner]
    report["selected"] = {
        "strategy": winner,
        "module": str(work / winner / "candidate.rbxmx"),
        **{k: row[k] for k in ("module_sha256", "packet_sha256", "actual")},
    }
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("exe")
    parser.add_argument("input", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--blender", default=os.getenv("BLENDER") or "blender")
    parser.add_argument("--sha256")
    parser.add_argument(
        "--bake-normals",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Include adaptive fitting with source normal transfer (default on)",
    )
    for field, limit in STANDARD.items():
        parser.add_argument("--" + field.replace("_", "-"), type=int, default=limit)
    args = parser.parse_args(argv)
    limits = {field: getattr(args, field) for field in STANDARD}
    report = {"limits": limits, "rows": {}, "selected": None, "exit": 2}
    if args.bake_normals:
        report["bake_normals"] = True
    try:
        for field, value in limits.items():
            require(
                (16 if field == "triangles" else 0) <= value <= STANDARD[field],
                f"invalid {field} limit",
            )
        src = args.input.resolve(strict=True)
        exe = Path(shutil.which(args.exe) or args.exe).resolve(strict=True)
        blender = shutil.which(args.blender) or args.blender
        if Path(blender).is_file():
            blender = str(Path(blender).resolve())
        digest = source_digest(src, args.sha256)
        work = args.work.resolve()
        work.mkdir(parents=True)
        report.update(evidence=str(work), source_sha256=digest, binary_sha256=sha(exe))
        model = {"path": str(src), "sha256": digest}
        report["exit"] = search(exe, model, work, blender, report)
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        RuntimeError,
        ET.ParseError,
        struct.error,
        subprocess.SubprocessError,
    ) as exc:
        report["error"] = str(exc)
    if "evidence" in report:
        try:
            (work / "report.json").write_text(
                json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
            )
        except (ValueError, OSError) as exc:
            report.update(exit=2, selected=None, error=str(exc))
    report["rows"] = {
        k: {
            f: v
            for f, v in row.items()
            if f in ("status", "error", "worst_iou", "worst_color", "actual")
        }
        for k, row in report["rows"].items()
    }
    print(json.dumps(report, allow_nan=False))
    return report["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
