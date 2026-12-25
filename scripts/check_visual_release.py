"""Check release coverage. Known unsupported cases remain explicit failures."""

import argparse
import json
import math
import re
from pathlib import Path

from mobile_suite import ROOT, require, sha
from quality_fit import STANDARD, score

PIN = ROOT / "docs/measurements/automatic-production-windows.json"
# Keep the original baseline for comparisons. These subsequent repairs
# must also pass the first conversion, even if a retry would succeed.
REPAIRED = {
    "khronos-mosquitoinamber",
    "khronos-abeautifulgame",
    "ph-spinning-wheel-01",
    "khronos-glassbrokenwindow",
    "khronos-sheencloth",
}
REPAIRED_DETAILS = {
    "khronos-stainedglasslamp": {"foot-engraving", "lattice", "glass-pattern"}
}
CAPS = {
    "triangles": STANDARD["triangles"],
    "mesh_parts": STANDARD["parts"],
    "texture_rgba_bytes": STANDARD["texture_bytes"],
    "packet_bytes": STANDARD["packet_bytes"],
}


def validate(row, expected_directions=None):
    base = row["base_color"]
    directions = row.get("directions", [])
    require(
        len(row["views"]) == len(base["ious"]) == len(base["colors"]) == 5
        and isinstance(directions, list)
        and len(directions) == 5
        and all(
            isinstance(d, list)
            and len(d) == 3
            and all(type(x) in (float, int) and math.isfinite(x) for x in d)
            and any(d)
            for d in directions
        )
        and len({tuple(d) for d in directions}) == 5
        and (expected_directions is None or directions == expected_directions)
        and base.get("scope") == "opaque_base_color",
        "incomplete independent views",
    )
    for field in ("module_sha256", "packet_sha256"):
        digest = row.get(field)
        require(
            isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest),
            f"invalid {field}",
        )
    status = "passed"
    if min(row["views"]) < 0.95:
        status = "silhouette"
    elif min(base["ious"]) < 0.95:
        status = "color_coverage"
    elif max(base["colors"]) > 0.06:
        status = "color"
    checked = dict(row, status=status)
    score(checked, row["cycles"])
    require(checked["status"] == row["status"], "inconsistent visual result")
    require(
        base["passed"] is (min(base["ious"]) >= 0.95 and max(base["colors"]) <= 0.06)
        and all(
            row.get(k) == checked[k]
            for k in ("worst_color", "worst_iou", "independent_only", "worst_fraction")
        ),
        "inconsistent view summary",
    )
    require(
        all(
            type(row["actual"].get(k)) is int and 0 < row["actual"][k] <= cap
            for k, cap in CAPS.items()
        ),
        "invalid mobile resource counts",
    )


def check(report, *, require_repairs=True):
    sources = {
        "edge": ROOT / "assets/edge/sources.json",
        **{k: ROOT / f"assets/production/{k}.json" for k in ("polyhaven", "khronos")},
    }
    require(
        report["manifests"] == {k: sha(p) for k, p in sources.items()},
        "changed source list",
    )
    expected = {
        m["id"]: m["sha256"]
        for p in sources.values()
        for m in json.loads(p.read_bytes())["models"]
    }
    rows = report["rows"]
    require(
        len(expected) == 30
        and rows.keys() == expected.keys() == report["verified"].keys(),
        "missing production model",
    )
    pin = json.loads(PIN.read_bytes())
    require(
        pin["manifests"] == report["manifests"] and pin["options"] == report["options"],
        "unreviewed corpus or policy",
    )
    failures = {}
    require(
        report["standard_retry"].keys()
        == {key for key, row in rows.items() if row["status"] != "passed"},
        "retry coverage mismatch",
    )
    for key, row in rows.items():
        method = "automatic"
        validate(row, pin["rows"][key]["directions"])
        require(row["source_sha256"] == expected[key] and "decisions" in row, key)
        if row["status"] != "passed":
            require(
                row["status"] in {"lighting", "color", "silhouette", "color_coverage"}
                and row["status"] == pin["rows"][key]["status"],
                f"new automatic miss on {key}",
            )
            method = "standard"
            row = report["standard_retry"][key]
            validate(row, pin["standard_retry"][key]["directions"])
            require(row["source_sha256"] == expected[key], key)
        if row["status"] != "passed":
            method = None
            failures[key] = row["status"]
            print(f"::warning::{key} failed {row['status']}. No verified module.")
            for label, attempt in (("automatic", rows[key]), ("standard", row)):
                for v in attempt["cycles"]["views"]:
                    if not v["passed"]:
                        print(
                            f"  {label} pitch={v['pitch']} yaw={v['yaw']} "
                            f"light={v['light_scale']} color={v['color']:.6f} "
                            f"iou={v['iou']:.6f}"
                        )
        require(report["verified"][key] == method, f"inconsistent selection for {key}")
    print(f"{len(rows) - len(failures)}/{len(rows)} independently verified")
    lights = [v for r in rows.values() for v in r["cycles"]["views"]]
    print(
        f"{sum(v['passed'] for v in lights)}/{len(lights)} automatic lighting views passed"
    )
    unexpected = {
        k: v
        for k, v in failures.items()
        if pin["verified"][k] is not None or pin["standard_retry"][k]["status"] != v
    }
    require(not unexpected, f"production regressions: {unexpected}")
    retry_pins = [pin]
    if require_repairs:
        regressions = sorted(
            k for k in REPAIRED if report["verified"][k] != "automatic"
        )
        require(not regressions, f"lost automatic visual repairs: {regressions}")
        previous = json.loads(
            PIN.with_name("visual-reflections-windows.json").read_bytes()
        )
        for key, row in rows.items():
            check_decisions(key, row)
            if key == "khronos-glassvaseflowers":
                require(
                    all(
                        view["passed"]
                        for view in row["cycles"]["views"]
                        if view["light_scale"] == 0.25
                    ),
                    "lost dim vase view",
                )
            check_views(key, row, previous["rows"][key])
            if key == "khronos-stainedglasslamp":
                for view in row["cycles"]["views"]:
                    if view["light_scale"] == 1.0 and view["pitch"] > 0:
                        require(
                            view["passed"],
                            f"lost upper lamp view at {view['pitch']} degrees",
                        )
        # Protect partial repairs independently of overall pass counts.
        # Check the earlier diagnostics first, preserving their messages.
        recovered = json.loads(
            PIN.with_name("visual-fittings-windows.json").read_bytes()
        )
        for key, row in rows.items():
            check_views(key, row, recovered["rows"][key])
        retry_pins.extend((previous, recovered))
    for key, row in report["standard_retry"].items():
        for earlier in retry_pins:
            if key in earlier["standard_retry"]:
                check_views(key, row, earlier["standard_retry"][key])
    return not failures


def check_views(key, row, previous):
    """Keep each passing metric even when the asset still fails another view."""
    for label, before, after, limit in (
        ("silhouette", previous["views"], row["views"], 0.95),
        ("coverage", previous["base_color"]["ious"], row["base_color"]["ious"], 0.95),
        ("color", previous["base_color"]["colors"], row["base_color"]["colors"], 0.06),
    ):
        for direction, old, new in zip(row["directions"], before, after, strict=True):
            lost = old <= limit < new if label == "color" else old >= limit > new
            require(not lost, f"lost {label} on {key} {direction}")

    def angles(result):
        return {
            (v["pitch"], v["yaw"], v["light_scale"]): v
            for v in result["cycles"]["views"]
        }

    current = angles(row)
    for angle, before in angles(previous).items():
        after = current[angle]
        require(
            before["iou"] < 0.95 or after["iou"] >= 0.95,
            f"lost lighting coverage on {key} {angle}",
        )
        require(
            before["color"] > 0.06 or after["color"] <= 0.06,
            f"lost lighting color on {key} {angle}",
        )


def check_decisions(key, row):
    hollow = row["issues"].get("hollow_glass_proxy", 0) > 0
    require(
        row["decisions"].get("hollow_glass") is hollow
        and (not hollow or row["decisions"].get("review_transparency") is True),
        f"inconsistent hollow glass disclosure on {key}",
    )
    for flag in (
        "periodic_texture",
        "periodic_surface_fit",
        "sheen_roughness_only",
        "ignored_occlusion",
        "reflective_cutout",
    ):
        require(
            row["decisions"].get(flag) is (row["issues"].get(flag, 0) > 0),
            f"inconsistent {flag} disclosure on {key}",
        )
    # Older, archived reports predate vertex corrections. A transfer must
    # always be disclosed, and a disclosure must correspond to an issue.
    for flag, warning in (
        ("glossy_normal_transfer", None),
        ("glazing_normals", "review_transparency"),
        ("fitting_outlines", "review_fine_detail"),
    ):
        changed = row["issues"].get(flag, 0) > 0
        require(
            row["decisions"].get(flag, False) is changed
            and (
                not changed or warning is None or row["decisions"].get(warning) is True
            ),
            f"inconsistent {flag} disclosure on {key}",
        )
    if row["decisions"]["periodic_texture"]:
        require(
            row["decisions"]["normal_transfer"] is False
            and not row["issues"].get("baked_detail_normals"),
            f"invalid periodic normal transfer on {key}",
        )


def check_details(report, details, policy):
    passed = True
    baseline = json.loads(PIN.with_name("visual-details-windows.json").read_bytes())[
        "cases"
    ]
    recent = json.loads(
        PIN.with_name("visual-fittings-details-windows.json").read_bytes()
    )["cases"]
    require(details["cases"].keys() == policy.keys(), "missing or extra close-up case")
    for key, spec in policy.items():
        case = details["cases"][key]
        for field in ("source_sha256", "module_sha256"):
            require(case[field] == report["rows"][key][field], f"stale {key} {field}")
        regions = case["regions"]
        require(regions.keys() == spec["regions"].keys(), "missing or extra region")
        for name, result in regions.items():
            if result["passed"] is True:
                continue
            passed = False
            failed = set(result["failed_checks"])
            allowed = baseline[key]["regions"][name]["failed_checks"]
            require(
                name not in REPAIRED_DETAILS.get(key, ())
                and failed
                and not failed.difference(allowed)
                and not failed.difference(
                    recent[key]["regions"][name]["failed_checks"]
                ),
                f"close-up regression on {key} {name}: {sorted(failed)}",
            )
            print(f"::warning::{key} failed close-up {name} {sorted(failed)}")
    return passed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--details", type=Path, help="edge_render.py output directory")
    parser.add_argument(
        "--require-all",
        action="store_true",
        help="Require a verified module for every model and passing close-ups",
    )
    args = parser.parse_args()
    if args.require_all and not args.details:
        parser.error("--require-all needs --details to check the pinned close-ups")
    report = json.loads(args.report.read_bytes())
    passed = check(report)
    if args.details:
        from detail_review import review, unique_fields

        refs = ROOT / "docs/edge"
        policy = json.loads(
            (refs / "detail-regions.json").read_bytes(), object_pairs_hook=unique_fields
        )
        details = review(args.details, policy, refs, edges=True)
        path = args.details / "regions.json"
        encoded = json.dumps(details, indent=2, allow_nan=False)
        if path.exists():
            require(path.read_text(encoding="utf-8") == encoded, "stale region report")
        else:
            with path.open("x", encoding="utf-8") as file:
                file.write(encoded)
        passed = check_details(report, details, policy) and passed
    if args.require_all and not passed:
        raise SystemExit(1)
