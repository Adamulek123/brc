"""Refresh the offline viewer and export its comparison figure for GitHub."""

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "docs/showcase"


def generate(check=False):
    data = json.loads((FOLDER / "data.json").read_bytes())
    rows = json.loads((ROOT / data["reports"][1]).read_bytes())["rows"]
    models = sorted(
        data["cases"], key=lambda c: ["helmet", "drill", "lamp"].index(c["id"])
    )
    for case in models:
        evidence = rows[case["model_id"]]
        for k in ("source", "module"):
            path = FOLDER / case[k]["image"]
            if path.parent != FOLDER / "images" or not path.is_file():
                raise ValueError(f"Missing local render {path}")
        if (
            case["module"]["sha256"] != evidence["module_sha256"]
            or case["module"]["triangles"] != evidence["actual"]["triangles"]
            or case["module"]["texture_rgba_bytes"]
            != evidence["actual"]["texture_rgba_bytes"]
            or case["source"]["triangles"] != evidence["source_triangles"]
            or case["v4"]["cycles"] != evidence["cycles"]
            or (case["v4"]["status"] == "passed")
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
        flags=re.S,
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
