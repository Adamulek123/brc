"""Rebuild verified mobile winners for a disposable, unpublished Studio client."""

import argparse
import json
import shutil
import tempfile
from pathlib import Path

from bench_mobile import ROOT, invoke
from client_probe import build
from production_suite import (
    POLICIES,
    SCRATCH,
    SOURCES,
    apply_colors,
    load,
    require,
    sha,
    verify_pack,
)
from runtime_probe import run


def prepare(exe, report, dest, names, tier):
    require(not dest.exists(), "choose a fresh run")
    manifests, models = load(SOURCES)
    data = json.loads(report.read_bytes())
    method = data.get("control_method", "compiler_control")
    require(method in ("compiler_control", "coverage_control"), "unknown control")
    coverage = method == "coverage_control"
    require(
        data["route"] == "native"
        and data["color_gate"]
        == {"scope": "opaque_base_color", "iou": 0.95, "mae": 0.06}
        and data["manifests"] == manifests
        and data["policies"][tier] == POLICIES[tier]
        and data["binary_sha256"] == sha(exe),
        "use a native report from this build and corpus",
    )
    by_name = {m["id"]: m for m in models}
    require(
        len(names) == len(set(names)) and all(n in by_name for n in names),
        "unexpected or repeated asset",
    )
    sources = {}
    with tempfile.TemporaryDirectory(dir=SCRATCH) as tmp:
        folder = Path(tmp)
        modules = []
        for name in sorted(names):
            model = by_name[name]
            expected = data["rows"][name + "/" + tier]
            directions = expected["directions"]
            checked = {"status": "passed", "directions": directions}
            apply_colors(
                {name: checked},
                [dict(expected["base_color"], id=name, directions=directions)],
            )
            require(
                expected["status"] == checked["status"] == "passed"
                and len(expected["views"])
                == len(set(map(tuple, directions)))
                == len(directions)
                == 5
                and all(0.95 <= v <= 1 for v in expected["views"]),
                "need a passing --colors report for " + name,
            )
            job = dict(POLICIES[tier], input=str(ROOT / model["path"]))
            if coverage:
                job["coverage_control"] = True
            module = folder / name
            module.mkdir()
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                work = Path(temp)
                code, response, _ = invoke(exe, work, [job], timeout=600)
                result = verify_pack(
                    model, [tier], work, module, code, response["fits"], coverage
                )[tier]
            require(
                result["status"] == "compiled"
                and result.get("brightness") == expected.get("brightness"),
                "replay control mismatch for " + name,
            )
            for field in (
                "control_rgb",
                "source_triangles",
                "actual",
                "packet_sha256",
                "module_sha256",
                "iou",
                "color",
            ):
                require(
                    expected[field] == result[field],
                    "replay mismatch for " + name + " " + field,
                )
            shutil.copyfile(module / (tier + ".rbxmx"), module / "Scene.rbxmx")
            modules.append(module)
            sources[name] = {
                k: result[k] for k in ("actual", "module_sha256", "packet_sha256")
            }
        build(dest, modules, relight=True)
    identity = {
        "tier": tier,
        "report_sha256": sha(report),
        "place_sha256": sha(dest / "ClientProbe.rbxlx"),
        "sources": sources,
    }
    (dest / "sources.json").write_text(
        json.dumps(identity, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("run", type=run)
    parser.add_argument("models", nargs="+")
    parser.add_argument("--tier", choices=POLICIES, default="standard")
    args = parser.parse_args()
    prepare(
        args.exe.resolve(strict=True), args.report, args.run, args.models, args.tier
    )
