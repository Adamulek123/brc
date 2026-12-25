"""Rebuild verified mobile winners for a disposable, unpublished Studio client."""

import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

from bench_mobile import ROOT, invoke
from client_probe import build
from production_diagnostic import check_lighting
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


def require_lighting(data, diagnostic, names, tier):
    policy = POLICIES["standard"]
    require(
        tier == "standard"
        and diagnostic["diagnostic_only"] is True
        and diagnostic["limits"]
        == {
            "triangles": policy["triangles"],
            "mesh_parts": policy["parts"],
            "texture_rgba_bytes": policy["texture_bytes"],
            "packet_bytes": policy["packet_bytes"],
        }
        and diagnostic["binary_sha256"] == data["binary_sha256"]
        and diagnostic["manifests"] == data["manifests"]
        and diagnostic["cycles_blender_sha256"] == data["blender_sha256"],
        "lighting report has different build, renderer, corpus or budget",
    )
    for name in names:
        verified = diagnostic["rows"][name]
        selected = data["rows"][name + "/standard"]
        check_lighting(verified["cycles"])
        require(
            verified["cycles"]["passed"]
            and verified["independent_only"] == selected["status"] == "passed"
            and all(
                verified[key] == selected[key]
                for key in (
                    "packet_sha256",
                    "module_sha256",
                    "actual",
                    "source_triangles",
                    "views",
                    "base_color",
                    "directions",
                )
            ),
            "missing matching passing independent views for " + name,
        )


def prepare(exe, report, dest, names, tier, lighting_report=None):
    require(not dest.exists(), "choose a fresh run")
    manifests, models = load(SOURCES)
    raw = report.read_bytes()
    report_digest = hashlib.sha256(raw).hexdigest()
    data = json.loads(raw)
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
    if lighting_report is not None:
        raw = lighting_report.read_bytes()
        lighting_digest = hashlib.sha256(raw).hexdigest()
        require_lighting(data, json.loads(raw), names, tier)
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
        require(sha(report) == report_digest, "production report changed")
        if lighting_report is not None:
            require(sha(lighting_report) == lighting_digest, "lighting report changed")
        build(dest, modules, relight=True)
    identity = {
        "tier": tier,
        "report_sha256": report_digest,
        "place_sha256": sha(dest / "ClientProbe.rbxlx"),
        "sources": sources,
    }
    if lighting_report is not None:
        identity["lighting_report_sha256"] = lighting_digest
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
    parser.add_argument(
        "--lighting-report",
        type=Path,
        help="require the same standard modules to pass six independent Cycles views",
    )
    args = parser.parse_args()
    prepare(
        args.exe.resolve(strict=True),
        args.report,
        args.run,
        args.models,
        args.tier,
        args.lighting_report,
    )
