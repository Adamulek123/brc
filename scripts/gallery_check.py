"""Audit an existing gallery offline. Requires Python 3.11+, Pillow and NumPy."""

import argparse
import json
import statistics
from pathlib import Path

from gallery import COLUMNS, LABELS, METHODS, ROOT, heatmap, page, require, sha
from PIL import Image


def verify_row(row, method, model):
    info, color, shape = row["evidence"], row["color"], row["silhouettes"]
    require(
        model["sha256"] == color["source_sha256"]
        and row["source_triangles"] == color["source_triangles"]
        and info["module_sha256"] == color["module_sha256"]
        and info["module_triangles"] == color["module_triangles"]
        and color["directions"] == shape["directions"]
        and row["status"] == "ok"
        and info["texture_rgba_bytes"] > 0,
        "inconsistent geometry or identity",
    )
    for array in (shape["ious"], color["ious"], color["colors"]):
        require(
            len(array) == 5 and all(0 <= x <= 1 for x in array), "expected five scores"
        )
    visual = min(color["ious"]) >= 0.95 and max(color["colors"]) <= 0.06
    geometry = min(shape["ious"]) >= 0.95 and info["module_triangles"] <= 3000
    if method != "brc":
        geometry = geometry and info["glb_triangles"] == info["module_triangles"]
    require(
        row["geometry_passed"] == geometry
        and color["passed"] == visual
        and row["passed"] == (geometry and visual),
        "inconsistent pass/fail verdict",
    )
    samples = row["samples"]
    stages = {"module"} if method == "brc" else {"module", "reduce"}
    require(
        len(samples) == 3 and all(set(s) == stages for s in samples),
        "expected three complete trials",
    )
    for stage in stages:
        require(
            all(s[stage]["exit"] == 0 for s in samples)
            and statistics.median(s[stage]["wall_ms"] for s in samples)
            == row[stage]["median_ms"]
            and max(s[stage]["peak_bytes"] for s in samples)
            == row[stage]["max_peak_bytes"],
            "invalid timing or memory summary",
        )
    totals = [sum(x["wall_ms"] for x in trial.values()) for trial in samples]
    require(
        round(statistics.median(totals), 3) == row["median_pipeline_ms"],
        "invalid pipeline median",
    )


def check(folder):
    pins = json.loads((ROOT / "assets/library/sources.json").read_bytes())
    models = {v["name"]: v for v in pins["models"].values()}
    report = json.loads((folder / "measurements.json").read_bytes())
    require(
        report["source_revision"] == pins["revision"]
        and report["trials"] == 3
        and report["target"] == 3000
        and len(report["results"]) == 12
        and sha(folder / "overview.png") == report["overview_sha256"],
        "inconsistent source, workload or overview",
    )
    observed = {}
    for name in LABELS:
        for method in METHODS:
            verify_row(report["results"][name + "_" + method], method, models[name])
        panels = {}
        for tag in [*COLUMNS, "blender_raw", "gltfpack_raw"]:
            path = folder / "images" / (name + "_" + tag + ".png")
            observed[path.name] = sha(path)
            with Image.open(path) as im:
                require(
                    im.size == (448, 448) and im.mode == "RGB",
                    "unexpected image format",
                )
                panels[tag] = im.copy()
        delta = heatmap(panels["original"], panels["brc"])
        require(delta.tobytes() == panels["error"].tobytes(), "heatmap mismatch")
    require(observed == report["image_sha256"], "changed render or heatmap")
    require(
        page(report, LABELS, METHODS)
        == (folder / "index.html").read_text(encoding="utf-8"),
        "HTML and data disagree",
    )
    print(
        f"Verified {len(observed)} images, overview, 12 results, 36 trials and the HTML report"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=ROOT / "docs/gallery")
    check(parser.parse_args().folder)
