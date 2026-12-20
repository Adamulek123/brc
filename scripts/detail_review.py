"""Find local visual defects in paired Cycles renders. Requires Pillow and NumPy."""

import argparse
import hashlib
import json
import re
from pathlib import Path

import numpy as np
from PIL import Image


def read(path):
    with Image.open(path) as image:
        if image.mode != "RGBA" or image.format != "PNG":
            raise ValueError(f"Expected RGBA PNG: {path}")
        return np.asarray(image, dtype=np.float64) / 255


def measure(a, b, regions=None):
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

    def metrics(x, y, w, h, exact=False):
        r = np.s_[y : y + h, x : x + w]
        area = union[r].sum()
        if exact:
            if left[r].sum() < 1:
                raise ValueError("Region misses the source")
            return {
                "iou": float(overlap[r].sum() / area),
                "color": float(error[r].sum() / area),
            }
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
    result = {
        "frame": metrics(0, 0, width, height),
        "worst_color": max(windows, key=lambda r: r["color"], default=None),
        "worst_coverage": min(windows, key=lambda r: r["iou"], default=None),
    }
    if regions is not None:
        if not isinstance(regions, dict) or not regions:
            raise ValueError("Expected named regions")
        scores = {}
        for name, spec in regions.items():
            if (
                not name
                or not isinstance(spec, dict)
                or set(spec) != {"xywh", "min_iou", "max_color"}
                or not isinstance(spec["xywh"], list)
                or len(spec["xywh"]) != 4
                or not all(type(v) is int for v in spec["xywh"])
                or not all(
                    type(v) in (float, int) and 0 <= v <= 1
                    for v in (spec["min_iou"], spec["max_color"])
                )
            ):
                raise ValueError("Invalid region policy")
            x, y, w, h = spec["xywh"]
            if min(x, y) < 0 or min(w, h) < 1 or x + w > width or y + h > height:
                raise ValueError("Region out of bounds")
            values = metrics(x, y, w, h, exact=True)
            scores[name] = dict(
                **spec,
                **values,
                passed=values["iou"] >= spec["min_iou"]
                and values["color"] <= spec["max_color"],
            )
        result.update(
            regions=scores, regions_passed=all(s["passed"] for s in scores.values())
        )
    return result


def review(work, policy=None, reference_dir=None):
    data = json.loads((work / "data.json").read_bytes())
    rows = {}
    if policy is not None and (not isinstance(policy, dict) or not policy):
        raise ValueError("Expected case policies")
    if reference_dir is not None and not policy:
        raise ValueError("Pinned images require region policies")
    for case in data["cases"]:
        key = case["id"]
        if key in rows:
            raise ValueError("Duplicate case")

        def load(label, case=case, name=key):
            row = case[label]
            image = work / row["image"]
            if label == "source" and reference_dir is not None and name in policy:
                # PNG metadata contains render time. Compare against the actual
                # pinned pixels when a fresh render cannot match the file hash.
                if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
                    raise ValueError("Invalid reference name")
                image = reference_dir / f"{name}-source.png"
            return read(image), hashlib.sha256(image.read_bytes()).hexdigest()

        a, source = load("source")
        b, module = load("module")
        regions = None
        if policy is not None and key in policy:
            entry = policy[key]
            if (
                not isinstance(entry, dict)
                or set(entry) != {"source_png", "regions"}
                or entry["source_png"] != source
                or entry["regions"] is None
            ):
                raise ValueError("Expected regions and exact reference image digest")
            regions = entry["regions"]
        rows[key] = dict(
            source_png=source,
            module_png=module,
            source_sha256=case["source"]["sha256"],
            module_sha256=case["module"]["sha256"],
            pitch=case["pitch"],
            yaw=case["yaw"],
            **measure(a, b, regions),
        )
    if not rows:
        raise ValueError("No pairs")
    result = {"render": data["render"], "cases": rows}
    if policy is not None:
        if policy.keys() - rows.keys():
            raise ValueError("Region policy names an absent case")
        result["regions_passed"] = all(rows[k]["regions_passed"] for k in policy)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    p.add_argument("report", type=Path)
    p.add_argument(
        "--regions", type=Path, help="JSON region policies bound to source PNG hashes"
    )
    p.add_argument(
        "--reference-dir",
        type=Path,
        help="For cases in --regions, load the pinned NAME-source.png from this folder",
    )
    args = p.parse_args()
    policy = None
    if args.regions:
        policy = json.loads(args.regions.read_bytes())
        if policy is None:
            p.error("Expected an object for region policies")
    result = review(args.work, policy, args.reference_dir)
    with args.report.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
    if result.get("regions_passed") is False:
        raise SystemExit(1)
