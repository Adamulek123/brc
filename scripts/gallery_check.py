"""Audit an existing gallery offline. Requires Python 3.11+, Pillow and NumPy."""

import argparse
import json
from pathlib import Path

from gallery import (
    COLUMNS,
    LABELS,
    METHODS,
    ROOT,
    heatmap,
    page,
    require,
    sha,
    verify_row,
)
from PIL import Image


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
