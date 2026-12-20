"""Find local visual defects in paired Cycles renders. Requires Pillow and NumPy."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image


def read(path):
    with Image.open(path) as image:
        if image.mode != "RGBA" or image.format != "PNG":
            raise ValueError(f"Expected RGBA PNG: {path}")
        return np.asarray(image, dtype=np.float64) / 255


def measure(a, b):
    if a.shape != b.shape or min(a.shape[:2]) < 32:
        raise ValueError("Mismatched or tiny frames")
    left, right = a[:, :, 3], b[:, :, 3]
    if left.sum() < 1:
        raise ValueError("Empty reference")
    # Compare coverage and visible RGB, ignoring hidden transparent RGB.
    union = np.maximum(left, right)
    overlap = np.minimum(left, right)
    rgb = a[:, :, :3] * left[:, :, None] - b[:, :, :3] * right[:, :, None]
    error = np.abs(rgb).mean(axis=2)
    height, width = left.shape
    side = min(height, width) // 8
    stride = side // 2

    def metrics(x, y, w, h):
        r = np.s_[y : y + h, x : x + w]
        area = union[r].sum()
        return {
            "iou": round(float(overlap[r].sum() / area), 6),
            "color": round(float(error[r].sum() / area), 6),
        }

    def starts(n):
        return sorted(set(range(0, n - side + 1, stride)) | {n - side})

    windows = []
    for y in starts(height):
        for x in starts(width):
            if union[y : y + side, x : x + side].sum() >= side * side / 4:
                windows.append(dict(x=x, y=y, size=side, **metrics(x, y, side, side)))
    return {
        "frame": metrics(0, 0, width, height),
        "worst_color": max(windows, key=lambda r: r["color"], default=None),
        "worst_coverage": min(windows, key=lambda r: r["iou"], default=None),
    }


def review(work):
    data = json.loads((work / "data.json").read_bytes())
    rows = {}
    for case in data["cases"]:
        key = case["id"]
        if key in rows:
            raise ValueError("Duplicate case")

        def load(label, case=case):
            row = case[label]
            image = work / row["image"]
            return read(image), hashlib.sha256(image.read_bytes()).hexdigest()

        a, source = load("source")
        b, module = load("module")
        rows[key] = dict(
            source_png=source,
            module_png=module,
            source_sha256=case["source"]["sha256"],
            module_sha256=case["module"]["sha256"],
            pitch=case["pitch"],
            yaw=case["yaw"],
            **measure(a, b),
        )
    if not rows:
        raise ValueError("No pairs")
    return {"render": data["render"], "cases": rows}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    p.add_argument("report", type=Path)
    args = p.parse_args()
    result = review(args.work)
    with args.report.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
