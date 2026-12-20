"""Build a local Play probe for all nine stress cases, including visual misses.

Run from the checkout with a trusted edge_suite directory. Keep this local probe
unpublished. The separate phone_probe entry point can target an approved place.
"""

import argparse
import json
import math
import shutil
import tempfile
from pathlib import Path

from client_probe import build
from mobile_suite import ROOT, packet_cost, require, sha
from runtime_probe import run
from showcase_render import CASES


def suite(work):
    rows = json.loads((work / "report.json").read_bytes())["rows"]
    models = json.loads((ROOT / "assets/edge/sources.json").read_bytes())["models"]
    names = {m["id"] for m in models} | {v[0] for v in CASES.values()}
    require(len(names) == 9 and names == rows.keys(), "unexpected suite membership")
    return rows


def assemble(work, dest, frozen, *, phone=None):
    rows = suite(work)
    manifest = {"freezeStatic": frozen, "modules": {}, "visual_misses": []}
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        modules = []
        for name in sorted(rows):
            module = Path(tmp) / name / "Scene.rbxmx"
            module.parent.mkdir()
            shutil.copyfile(work / name / "selected.rbxmx", module)
            row = rows[name]
            require(
                sha(module) == row["module_sha256"]
                and packet_cost(module)[1] == row["packet_sha256"],
                "module mismatch for " + name,
            )
            if row["status"] != "passed":
                manifest["visual_misses"].append(name)
            manifest["modules"][name] = row["module_sha256"]
            modules.append(module.parent)
        build(dest, modules, relight=True, freeze_static=frozen, phone=phone)
    if phone is not None:
        manifest["phone"] = json.loads(phone)
    manifest["place_sha256"] = sha(dest / "ClientProbe.rbxlx")
    (dest / "probe.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def score(work, dest):
    rows = suite(work)
    probe = json.loads((dest / "probe.json").read_bytes())
    frozen = probe["freezeStatic"]
    require(
        type(frozen) is bool
        and sha(dest / "ClientProbe.rbxlx") == probe["place_sha256"]
        and probe["modules"] == {k: r["module_sha256"] for k, r in rows.items()},
        "probe or module digest mismatch",
    )
    failures = []
    peaks = {}
    for preset in ("samsung_galaxy_a06", "iphone_17_pro"):
        trials = json.loads((dest / (preset + ".json")).read_bytes())
        require(
            len(trials) == len(rows) and {r["scene"] for r in trials} == rows.keys(),
            "incomplete or duplicate client measurements",
        )
        values = []
        for trial in trials:
            name, result = trial["scene"], trial["result"]
            if trial["ok"] is False:
                require(isinstance(result, str) and result, "invalid client failure")
                failures.append([preset, name, result])
                continue
            require(
                trial["ok"] is True
                and all(result[k] is True for k in ("running", "studio", "touch"))
                and result["samples"] == 120
                and result["freezeStatic"] is frozen,
                "wrong client mode or sample count",
            )
            frame = result["frameMs"]["p95"]
            require(
                type(frame) in (float, int)
                and math.isfinite(frame)
                and frame > 0
                and result["frameBudget30"] is (frame <= 1000 / 30),
                "invalid frame measurement",
            )
            values.append(frame)
            if frame > 1000 / 30:
                failures.append([preset, name, "frame budget exceeded"])
            if result["meshes"] != rows[name]["actual"]["mesh_parts"] or (
                frozen and result["opaqueMeshes"] != result["meshes"]
            ):
                failures.append([preset, name, "unexpected mesh count or storage"])
        peaks[preset] = max(values, default=None)
    return {
        "studio_runtime_passed": not failures,
        "freezeStatic": frozen,
        "worst_p95_ms": peaks,
        "failures": failures,
        "visual_misses": [k for k, v in rows.items() if v["status"] != "passed"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("dest", type=run)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--freeze-static", action="store_true")
    mode.add_argument(
        "--score", action="store_true", help="Check both saved Play trials"
    )
    args = parser.parse_args()
    try:
        if args.score:
            report = score(args.work, args.dest)
            print(json.dumps(report, allow_nan=False))
            raise SystemExit(0 if report["studio_runtime_passed"] else 1)
        print(json.dumps(assemble(args.work, args.dest, args.freeze_static)))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        parser.error(str(exc))
