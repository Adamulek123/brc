"""Locate small changes in five production_colors.py --images triptychs."""

import argparse
import hashlib
import io
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

SIZE = 512
WINDOW = 16
STEP = WINDOW // 2
PER_KIND = 3
MAX_PNG_BYTES = 4 * 1024 * 1024
PNG_END = b"\x00\x00\x00\x00IEND\xaeB\x60\x82"


def _bounds(image):
    """Minimum and maximum in a 3x3 neighbourhood with edge replication."""
    a = np.pad(image, ((1, 1), (1, 1), (0, 0)), mode="edge")

    def reduce(op):
        row = op(op(a[:, :-2], a[:, 1:-1]), a[:, 2:])
        return op(op(row[:-2], row[1:-1]), row[2:])

    return reduce(np.minimum), reduce(np.maximum)


def _windows(values):
    # First sum disjoint 8px blocks, then join adjacent blocks.
    n = SIZE // STEP
    block = values.reshape(n, STEP, n, STEP).sum(axis=(1, 3))
    row = block[:, :-1] + block[:, 1:]
    return row[:-1] + row[1:]


def _peaks(scores, candidates):
    # Stable row-major tie breaks. Keep nearby windows out of the shortlist.
    remaining = np.where(candidates, scores, 0)
    for _ in range(PER_KIND):
        i, j = np.unravel_index(remaining.argmax(), remaining.shape)
        if not remaining[i, j]:
            return
        yield int(i * STEP), int(j * STEP)
        remaining[max(0, i - 2) : i + 3, max(0, j - 2) : j + 3] = 0


def _scan(source, module):
    """All coordinates are relative to the left panel, in display orientation."""
    a, b = source.astype(np.int16), module.astype(np.int16)
    a_min, a_max = _bounds(a)
    b_min, b_max = _bounds(b)
    # Black is ambiguous in a base-color triptych. These are review cues only.
    # Test occupancy before spatial reduction so alternating primary colors
    # still count as a solid object when they share no nonzero channel.
    brightness = np.stack((a.max(axis=2), b.max(axis=2)), axis=2)
    dark, bright = _bounds(brightness)
    missing = (brightness[:, :, 0] >= 16) & (bright[:, :, 1] == 0)
    added = (brightness[:, :, 1] >= 16) & (bright[:, :, 0] == 0)
    solid_output = dark[:, :, 1] > 0
    inside = (dark[:, :, 0] > 0) & solid_output
    # A one-pixel shift should not flag a clean contour as damaged. Measure
    # distance beyond the entire local per-channel range, then test detail
    # separately since the range can hide a lost stroke.
    delta = np.maximum(0, np.maximum(a - b_max, b_min - a)).mean(axis=2)
    color = np.where(inside, delta, 0.0)
    source_contrast = (a_max - a_min).mean(axis=2)
    module_contrast = (b_max - b_min).mean(axis=2)
    # Allow output edges to move by one pixel in any direction.
    _, near = _bounds(module_contrast[:, :, None])
    # Pure black engraving can interrupt an otherwise continuous surface.
    # Require a solid output neighborhood but allow black in the source.
    loss = np.where(solid_output, np.maximum(0, source_contrast - near[:, :, 0]), 0.0)
    rgb = np.abs(a - b).mean(axis=2)
    regions = []
    counts = {}

    def normalized(values):
        return round(float(values.mean()) / 255, 6)

    def shortlist(kind, signal, threshold, minimum, mean):
        pixels = signal >= threshold
        counts[kind] = int(pixels.sum())
        totals = _windows(signal)
        candidates = (_windows(pixels) >= minimum) & (totals >= mean * WINDOW**2)
        for y, x in _peaks(totals, candidates):
            region = np.s_[y : y + WINDOW, x : x + WINDOW]

            regions.append(
                {
                    "kind": kind,
                    "xywh": [x, y, WINDOW, WINDOW],
                    "affected_pixels": int(pixels[region].sum()),
                    "mean_rgb_error": normalized(rgb[region]),
                    "source_contrast": normalized(source_contrast[region]),
                    "module_contrast": normalized(module_contrast[region]),
                }
            )

    shortlist("missing", missing, 1, 12, 0)
    shortlist("added", added, 1, 12, 0)
    shortlist("surface_color", color, 32, 24, 16)
    shortlist("lost_detail", loss, 24, 24, 12)
    return counts, regions


def analyze_triptych(path):
    path = Path(path)
    with path.open("rb") as file:
        raw = file.read(MAX_PNG_BYTES + 1)
    if len(raw) > MAX_PNG_BYTES:
        raise ValueError(f"{path}: oversized evidence")
    with Image.open(io.BytesIO(raw), formats=["PNG"]) as image:
        # Pillow exposes 16-bit RGB PNGs as RGB too. Check the IHDR depth.
        if (
            image.mode != "RGB"
            or raw[24] != 8
            or image.size != (3 * SIZE, SIZE)
            or "transparency" in image.info
            or image.is_animated
        ):
            raise ValueError(f"{path}: expected one opaque 1536x512 8-bit RGB PNG")
        # verify() stops at the first IEND, ignoring its CRC and trailing data.
        offset = 8
        while offset + 12 <= len(raw) and raw[offset + 4 : offset + 8] != b"IEND":
            offset += 12 + int.from_bytes(raw[offset : offset + 4], "big")
        if raw[offset:] != PNG_END:
            raise ValueError(f"{path}: invalid PNG end chunk")
        image.verify()
    with Image.open(io.BytesIO(raw)) as image:
        source, module, difference = np.split(np.asarray(image), 3, axis=1)
    if not source.any() or not module.any():
        raise ValueError(f"{path}: empty comparison panel")
    # The renderer rounds each of the three panels independently. Bounding
    # this discrepancy catches wrong layout and stale difference panels.
    expected = np.minimum(255, 4 * np.abs(source.astype(np.int16) - module))
    if np.abs(expected - difference).max() > 4:
        raise ValueError(f"{path}: inconsistent 4x difference panel")
    counts, regions = _scan(source, module)
    return {
        "file": path.name,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "affected_pixels": counts,
        "regions": regions,
    }


def analyze_views(folder):
    folder = Path(folder)
    views = [analyze_triptych(folder / f"{i}.png") for i in range(1, 6)]
    return {
        "scope": "opaque_base_color",
        "review_needed": any(v["regions"] for v in views),
        "views": views,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folder", type=Path, help="One model folder containing 1.png through 5.png"
    )
    parser.add_argument("report", type=Path, nargs="?", help="Fresh report path")
    parser.add_argument(
        "--json", action="store_true", help="Print JSON even when writing a report"
    )
    parser.add_argument("--fail-on-warning", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = analyze_views(args.folder)
        code = int(args.fail_on_warning and report["review_needed"])
        if args.report:
            with args.report.open("x", encoding="utf-8") as file:
                file.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        if args.json or not args.report:
            print(json.dumps({"exit": 2, "error": str(exc)}))
        else:
            print(str(exc), file=sys.stderr)
        return 2
    if args.json or not args.report:
        print(json.dumps({"exit": code, "result": report}, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
