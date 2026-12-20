"""Refresh the offline viewer and export its comparison figure for GitHub."""

import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "docs/showcase"


def generate(check=False):
    data = json.loads((FOLDER / "data.json").read_bytes())
    rows = json.loads((ROOT / data["reports"][0]).read_bytes())["rows"]
    details = json.loads((ROOT / "docs/measurements/edge-detail.json").read_bytes())
    for group, folder in (
        ("front", ROOT / "docs/edge"),
        ("showcase", FOLDER / "images"),
    ):
        for key, row in details[group]["cases"].items():
            for label in ("source", "module"):
                image = folder / f"{key}-{label}.png"
                if (
                    hashlib.sha256(image.read_bytes()).hexdigest()
                    != row[label + "_png"]
                ):
                    raise ValueError(f"Stale {label} image for {key}")
            if group == "front" and any(
                rows[key][k] != row[k] for k in ("source_sha256", "module_sha256")
            ):
                raise ValueError(f"Stale stress case {key}")
    models = sorted(
        data["cases"], key=lambda c: ["helmet", "drill", "lamp"].index(c["id"])
    )
    for case in models:
        evidence = rows[case["model_id"]]
        detail = details["showcase"]["cases"][case["id"]]
        for k in ("source", "module"):
            path = FOLDER / case[k]["image"]
            if (
                path != FOLDER / "images" / f"{case['id']}-{k}.png"
                or not path.is_file()
                or detail[k + "_sha256"] != case[k]["sha256"]
            ):
                raise ValueError(f"Missing local render {path}")
        if (
            case["module"]["sha256"] != evidence["module_sha256"]
            or case["module"]["packet_sha256"] != evidence["packet_sha256"]
            or case["module"]["triangles"] != evidence["actual"]["triangles"]
            or case["module"]["texture_rgba_bytes"]
            != evidence["actual"]["texture_rgba_bytes"]
            or case["source"]["triangles"] != evidence["source_triangles"]
            or case["review"]["cycles"] != evidence["cycles"]
            or case["review"]["base_color"] != evidence["base_color"]
            or case["review"]["views"] != evidence["views"]
            or case["source"]["sha256"] != evidence["source_sha256"]
            or (case["review"]["status"] == "passed")
            != (
                evidence["independent_only"] == "passed"
                and evidence["cycles"]["passed"]
            )
        ):
            raise ValueError(f"Evidence mismatch for {case['id']}")
    payload = json.dumps(models, ensure_ascii=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    page = FOLDER / "index.html"
    raw = page.read_text(encoding="utf-8")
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
            "Array.from(document.images).every(img=>img.complete && img.naturalWidth===1024)"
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
