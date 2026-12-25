"""Reproduce the text-free README from a verified automatic edge_suite.py run."""

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

from mobile_suite import ROOT, require, sha
from production_suite import SOURCES, load

VIEWS = [
    ("khronos-flighthelmet", 12, 32),
    ("ph-fire-hydrant", 18, -36),
    ("ph-strawberry-chocolate-cake", 25, 30),
    ("ph-drill-press-01", 18, -32),
]


def build(suite, folder, blender):
    manifests, models = load(SOURCES)
    report = json.loads((suite / "report.json").read_bytes())
    require(
        report["options"] == ["--target", "roblox-mobile", "--brief", "--json"],
        "expected automatic optimization",
    )
    require(
        all(report["manifests"][k] == v for k, v in manifests.items()),
        "changed sources",
    )
    folder.mkdir()
    cases = []
    for key, pitch, yaw in VIEWS:
        model = next(m for m in models if m["id"] == key)
        row = report["rows"][key]
        require(
            row["status"] == "passed" and row["source_sha256"] == model["sha256"], key
        )
        src = suite / key / "selected.rbxmx"
        require(sha(src) == row["module_sha256"], "changed module")
        (folder / key).mkdir()
        shutil.copyfile(src, folder / key / "selected.rbxmx")
        cases.append(
            {
                "id": key,
                "pitch": pitch,
                "yaw": yaw,
                "source": {
                    "path": model["path"],
                    "sha256": model["sha256"],
                    "image": f"images/{key}-source.png",
                },
                "module": {
                    "sha256": row["module_sha256"],
                    "image": f"images/{key}-module.png",
                },
                "source_triangles": row["source_triangles"],
                "actual": row["actual"],
            }
        )
    (folder / "data.json").write_text(json.dumps({"cases": cases}, indent=2))
    subprocess.run(
        [
            blender,
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            ROOT / "scripts/showcase_render.py",
            "--",
            folder,
            "640",
            "48",
        ],
        check=True,
    )


def grid(folder, channel):
    from playwright.sync_api import sync_playwright

    data = json.loads((folder / "data.json").read_bytes())
    html = """<!doctype html><meta charset=utf-8><style>
    body{margin:0;background:#0d1016;padding:20px;display:grid;grid-template-columns:repeat(4,460px);gap:10px}
    img{box-sizing:border-box;width:460px;padding:13px;border-radius:14px;
        background:radial-gradient(ellipse at 50% 35%,#444954,#222731 85%)}
    </style>"""
    for layer in ("source", "module"):
        for case in data["cases"]:
            html += f'<img src="{case[layer]["image"]}" alt="{case["id"]} {layer}">'
    page = folder / "grid.html"
    page.write_text(html, encoding="utf-8")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel)
        tab = browser.new_page(viewport={"width": 1910, "height": 970})
        tab.goto(page.as_uri())
        tab.evaluate("Promise.all(Array.from(document.images, img => img.decode()))")
        tab.screenshot(path=folder / "grid.png")
        browser.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("suite", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--blender", default=os.getenv("BLENDER") or "blender")
    p.add_argument("--channel")
    p.add_argument("--layout-only", action="store_true")
    args = p.parse_args()
    if not args.layout_only:
        build(args.suite.resolve(), args.output.resolve(), args.blender)
    grid(args.output.resolve(), args.channel)
