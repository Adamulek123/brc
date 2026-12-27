"""Find local visual defects in paired Cycles renders. Requires Pillow and NumPy."""

import argparse
import hashlib
import io
import json
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image


def read(path):
    with Image.open(path) as image:
        if image.mode != "RGBA" or image.format != "PNG":
            raise ValueError(f"Expected RGBA PNG: {path}")
        return np.asarray(image, dtype=np.float64) / 255


def gradient(frame, axis, background):
    # Smooth perpendicular to the derivative to suppress isolated render noise.
    # Adjacent samples along the derivative retain one-pixel strokes.
    visible = (frame[:, :, :3] - background) * frame[:, :, 3:]
    delta = np.diff(visible.swapaxes(0, axis), axis=0)
    delta = (delta[:, :-2] + 2 * delta[:, 1:-1] + delta[:, 2:]) / 4
    return np.sign(delta) * np.maximum(np.abs(delta) - 3 / 255, 0)


def edge_metrics(a, b):
    """Signed, contrast-weighted edge overlap in registered RGBA crops."""
    source = candidate = matched = 0.0
    for axis in (0, 1):
        # A black-only comparison would miss a black wire on transparency.
        for background in (0, 1):
            x = gradient(a, axis, background)
            y = gradient(b, axis, background)
            source += np.abs(x).sum()
            candidate += np.abs(y).sum()
            matched += np.where(x * y > 0, np.minimum(np.abs(x), np.abs(y)), 0).sum()
    if source == 0:
        return None
    return {
        "edge_recall": float(matched / source),
        "edge_precision": float(matched / candidate) if candidate else 0.0,
        "edge_f1": float(2 * matched / (source + candidate)),
    }


def measure(a, b, regions=None, *, edges=False):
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

    def metrics(x, y, w, h, *, exact=False, area=None):
        r = np.s_[y : y + h, x : x + w]
        if exact and left[r].sum() < 1:
            raise ValueError("Region misses the source")
        if area is None:
            area = union[r].sum()
        iou = float(overlap[r].sum() / area)
        color = float(error[r].sum() / area)
        return {
            "iou": iou if exact else round(iou, 6),
            "color": color if exact else round(color, 6),
        }

    def starts(n):
        return sorted(set(range(0, n - side + 1, stride)) | {n - side})

    windows = []
    columns = starts(width)
    for y in starts(height):
        for x in columns:
            area = union[y : y + side, x : x + side].sum()
            if area >= side * side / 4:
                values = metrics(x, y, side, side, area=area)
                windows.append(dict(x=x, y=y, size=side, **values))
    result = {
        "frame": metrics(0, 0, width, height),
        "worst_color": max(windows, key=lambda r: r["color"], default=None),
        "worst_coverage": min(windows, key=lambda r: r["iou"], default=None),
    }
    if edges:
        scored = []
        for window in windows:
            x, y = window["x"], window["y"]
            box = np.s_[y : y + side, x : x + side]
            detail = edge_metrics(a[box], b[box])
            if detail is not None:
                scored.append({**window, **detail})
        result["worst_detail"] = min(scored, key=lambda r: r["edge_f1"], default=None)
    if regions is not None:
        if not isinstance(regions, dict) or not regions:
            raise ValueError("Expected named regions")
        scores = {}
        for name, spec in regions.items():
            keys = {"xywh", "min_iou", "max_color"}
            if (
                not name
                or not isinstance(spec, dict)
                or set(spec) not in (keys, keys | {"min_edge_f1"})
                or not isinstance(spec["xywh"], list)
                or len(spec["xywh"]) != 4
                or not all(type(v) is int for v in spec["xywh"])
                or not all(
                    type(v) in (float, int) and 0 <= v <= 1
                    for k, v in spec.items()
                    if k != "xywh"
                )
            ):
                raise ValueError("Invalid region policy")
            x, y, w, h = spec["xywh"]
            if min(x, y) < 0 or min(w, h) < 1 or x + w > width or y + h > height:
                raise ValueError("Region out of bounds")
            values = metrics(x, y, w, h, exact=True)
            if edges or "min_edge_f1" in spec:
                box = np.s_[y : y + h, x : x + w]
                detail = edge_metrics(a[box], b[box])
                if detail is None and "min_edge_f1" in spec:
                    raise ValueError(f"{name}: no measurable source edges")
                values.update(detail or {"edge_f1": None})
            failures = []
            if values["iou"] < spec["min_iou"]:
                failures.append("iou")
            if values["color"] > spec["max_color"]:
                failures.append("color")
            if "min_edge_f1" in spec and values["edge_f1"] < spec["min_edge_f1"]:
                failures.append("edge_f1")
            scores[name] = dict(
                **spec, **values, failed_checks=failures, passed=not failures
            )
        result.update(
            regions=scores, regions_passed=all(s["passed"] for s in scores.values())
        )
    return result


def unique_fields(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Duplicate JSON field")
    return obj


def review(work, policy=None, reference_dir=None, *, edges=False):
    data = json.loads(
        (work / "data.json").read_bytes(), object_pairs_hook=unique_fields
    )
    rows = {}
    if policy is not None and (not isinstance(policy, dict) or not policy):
        raise ValueError("Expected case policies")
    if reference_dir is not None and not policy:
        raise ValueError("Pinned images require region policies")
    for case in data["cases"]:
        key = case["id"]
        if key in rows:
            raise ValueError("Duplicate case")

        def load(label, image, row=None):
            raw = image.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if row is not None and "png_sha256" not in row:
                raise ValueError(f"Missing {label} PNG digest for {key}")
            if row is not None and row["png_sha256"] != digest:
                raise ValueError(f"Stale {label} PNG for {key}")
            try:
                return read(io.BytesIO(raw)), digest
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                raise ValueError(f"Invalid {label} PNG for {key}") from exc

        src, mod = case["source"], case["module"]
        a, source = load("source", work / src["image"], src)
        if reference_dir is not None and key in policy:
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", key):
                raise ValueError("Invalid reference name")
            if a[:, :, 3].sum() < 1:
                raise ValueError(f"Empty source render for {key}")
            # Use pinned pixels for scoring only after validating the fresh render.
            pinned, source = load("pinned source", reference_dir / f"{key}-source.png")
            if a.shape != pinned.shape:
                raise ValueError(f"Source render size mismatch for {key}")
            a = pinned
        b, module = load("module", work / mod["image"], mod)
        regions = None
        if policy is not None and key in policy:
            entry = policy[key]
            if (
                not isinstance(entry, dict)
                or set(entry) - {"view"} != {"source_png", "regions"}
                or entry["source_png"] != source
                or entry["regions"] is None
            ):
                raise ValueError("Expected regions and exact reference image digest")
            if "view" in entry and entry["view"] != {
                "source_sha256": case["source"]["sha256"],
                "pitch": case["pitch"],
                "yaw": case["yaw"],
                "samples": data["render"]["samples"],
            }:
                raise ValueError(f"Source or view mismatch for {key}")
            regions = entry["regions"]
        rows[key] = dict(
            source_png=source,
            module_png=module,
            source_sha256=case["source"]["sha256"],
            module_sha256=case["module"]["sha256"],
            pitch=case["pitch"],
            yaw=case["yaw"],
            **measure(a, b, regions, edges=edges),
        )
    if not rows:
        raise ValueError("No pairs")
    result = {"render": data["render"], "cases": rows}
    if policy is not None:
        if policy.keys() - rows.keys():
            raise ValueError("Region policy names an absent case")
        result["regions_passed"] = all(rows[k]["regions_passed"] for k in policy)
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    p.add_argument(
        "report", type=Path, nargs="?", help="Fresh report path, optional with --json"
    )
    p.add_argument(
        "--edges",
        action="store_true",
        help="Rank detail loss and measure named regions",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Emit an exit/result or exit/error envelope on stdout",
    )
    p.add_argument(
        "--regions", type=Path, help="JSON region policies bound to source PNG hashes"
    )
    p.add_argument(
        "--reference-dir",
        type=Path,
        help="For cases in --regions, load the pinned NAME-source.png from this folder",
    )
    args = p.parse_args(argv)
    try:
        if not (args.report or args.json):
            raise ValueError("Supply a report path or --json")
        policy = None
        if args.regions:
            policy = json.loads(
                args.regions.read_bytes(), object_pairs_hook=unique_fields
            )
            if policy is None:
                raise ValueError("Expected an object for region policies")
        result = review(args.work, policy, args.reference_dir, edges=args.edges)
        code = int(result.get("regions_passed") is False)
        report = json.dumps(result, indent=2, allow_nan=False)
        if args.report:
            with args.report.open("x", encoding="utf-8") as f:
                f.write(report + "\n")
        if args.json:
            print(json.dumps({"exit": code, "result": result}, allow_nan=False))
        return code
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        if args.json:
            print(json.dumps({"exit": 2, "error": str(exc)}))
        else:
            print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
