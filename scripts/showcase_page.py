"""Refresh the offline viewer and export its comparison figure for GitHub."""

import argparse
import json
import math
import re
import statistics

from mobile_suite import POLICIES, sha
from production_suite import resource_limits
from showcase_render import CASES, EDGE, ROOT

FOLDER = ROOT / "docs/showcase"


def validate(data, rows, showcase):
    if data["reports"] != [EDGE] or data["render"] != showcase["render"]:
        raise ValueError("Unexpected showcase report or render settings")
    if sorted(c["id"] for c in data["cases"]) != sorted(CASES):
        raise ValueError("Expected one of each showcase model")
    limits = resource_limits(POLICIES["standard"])
    for case in data["cases"]:
        key = case["id"]
        model_id = CASES[key][0]
        evidence = rows[model_id]
        detail = showcase["cases"][key]
        if case["model_id"] != model_id or any(
            case[k] != detail[k] for k in ("pitch", "yaw")
        ):
            raise ValueError(f"Wrong model or view for {key}")
        trials = case["trials_ms"]
        if (
            not isinstance(trials, list)
            or len(trials) != 3
            or not all(
                type(t) in (int, float) and math.isfinite(t) and t > 0 for t in trials
            )
            or type(case["median_ms"]) not in (int, float)
            or case["median_ms"] != statistics.median(trials)
        ):
            raise ValueError(f"Invalid build times for {key}")
        for k in ("source", "module"):
            if (
                case[k]["image"] != f"images/{key}-{k}.png"
                or detail[k + "_sha256"] != case[k]["sha256"]
                or detail[k + "_png"] != case[k].get("png_sha256")
            ):
                raise ValueError(f"Wrong {k} render for {key}")
        module = case["module"]
        if (
            module["sha256"] != evidence["module_sha256"]
            or module["packet_sha256"] != evidence["packet_sha256"]
            or evidence["actual"].keys() != limits.keys()
            or any(
                type(module.get(k)) is not int
                or type(evidence["actual"][k]) is not int
                or not 0 < module[k] <= cap
                or module[k] != evidence["actual"][k]
                for k, cap in limits.items()
            )
            or any(
                type(case["source"][k]) is not int or case["source"][k] <= 0
                for k in ("triangles", "texture_rgba_bytes", "images")
            )
            or case["source"]["triangles"] != evidence["source_triangles"]
            or case["source"]["sha256"] != evidence["source_sha256"]
        ):
            raise ValueError(f"Evidence mismatch for {key}")
        review = case["review"]
        cycles = evidence["cycles"]
        fields = ("cycles", "base_color", "views", "directions", "issues")
        if (
            evidence["independent_only"] != "passed"
            or review["status"] != ("passed" if cycles["passed"] else "lighting_failed")
            or any(review[k] != evidence[k] for k in fields)
            or review["min_iou"] != min(evidence["views"])
            or review["max_color_mae"] != max(evidence["base_color"]["colors"])
            or review["max_lit_mae"] != max(v["color"] for v in cycles["views"])
        ):
            raise ValueError(f"Review mismatch for {key}")


def check_figures(docs, details):
    expected = json.loads((docs / "measurements/figure-sha256.json").read_bytes())
    edge = json.loads((docs / "edge/data.json").read_bytes())
    for case in edge["cases"]:
        for label in ("source", "module"):
            frame = case[label]
            expected["edge/" + frame["image"]] = frame["png_sha256"]
    for group, folder in (("front", "edge"), ("showcase", "showcase/images")):
        for key, row in details[group]["cases"].items():
            for label in ("source", "module"):
                expected[f"{folder}/{key}-{label}.png"] = row[label + "_png"]
    for folder in ("edge", "showcase"):
        for image in (docs / folder).rglob("*.png"):
            name = image.relative_to(docs).as_posix()
            if sha(image) != expected.pop(name, None):
                raise ValueError(f"Stale or unpinned figure {name}")
    if expected:
        raise ValueError(f"Missing figures: {sorted(expected)}")


def generate(check=False):
    data = json.loads((FOLDER / "data.json").read_bytes())
    rows = json.loads((ROOT / EDGE).read_bytes())["rows"]
    details = json.loads((ROOT / "docs/measurements/edge-detail.json").read_bytes())
    check_figures(ROOT / "docs", details)
    for key, row in details["front"]["cases"].items():
        if any(rows[key][k] != row[k] for k in ("source_sha256", "module_sha256")):
            raise ValueError(f"Stale stress case {key}")
    validate(data, rows, details["showcase"])
    models = sorted(
        data["cases"], key=lambda c: ["helmet", "drill", "lamp"].index(c["id"])
    )
    payload = json.dumps(models, ensure_ascii=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    page = FOLDER / "index.html"
    raw = page.read_text(encoding="utf-8")
    report = (ROOT / EDGE).relative_to(FOLDER.parent).as_posix()
    if f'<a id="report" href="../{report}">' not in raw:
        raise ValueError("Wrong independent results link")
    text, count = re.subn(
        '(<script id="data" type="application/json">).*?</script>',
        lambda match: match[1] + payload + "</script>",
        raw,
        flags=re.DOTALL,
    )
    if count != 1 or (check and raw != text):
        raise ValueError("Missing or stale comparison data")
    if not check:
        page.write_text(text, encoding="utf-8", newline="\n")
    return page


def export(page, channel):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel)
        tab = browser.new_page(
            viewport={"width": 1200, "height": 1200}, device_scale_factor=1.5
        )
        tab.goto(page.as_uri())
        tab.wait_for_function(
            """() => document.images.length === 4 && Array.from(document.images).every(
                img => img.complete && img.naturalWidth === 1024 && img.naturalHeight === 1024
            )"""
        )
        tab.locator("#comparison").screenshot(path=FOLDER / "comparison.png")
        browser.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--export", action="store_true")
    p.add_argument("--channel", help="Playwright browser channel, for example msedge")
    args = p.parse_args()
    page = generate(args.check)
    if args.export:
        export(page, args.channel)
