"""Publish the offline, hash-checked visual comparison from mobile_compare.py --keep."""

import argparse
import json
import math
import re
import statistics
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from gallery_page import page
from gallery_resolution import add_blender_argument
from mobile_suite import (
    ROOT,
    read_packet,
    require,
    sha,
    silhouette_passed,
    valid_fraction,
    work_env,
)
from PIL import Image, ImageColor, ImageDraw, ImageFont

LABELS = {
    "BoomBox": "Boom box",
    "WaterBottle": "Water bottle",
    "BarramundiFish": "Barramundi",
    "Lantern": "Lantern",
}
METHODS = {"blender": "Blender Decimate", "gltfpack": "gltfpack", "brc": "BRC"}
COLUMNS = ["original", *METHODS, "error"]
PANEL = "#171f2b"
HEAT = [PANEL, "#5946b0", "#ce4381", "#fb8d45", "#fff38b"]
BG = "#0e151f"
INK = "#f3f5fc"
DIM = "#aec1d6"
MINT = "#60dfc2"
PEACH = "#ffae85"


def positive_count(value):
    return type(value) is int and value > 0


def verify_trials(row, method):
    samples = row["samples"]
    stages = {"module"} if method == "brc" else {"module", "reduce"}
    require(
        row["status"] == "ok"
        and len(samples) == 3
        and all(set(s) == stages for s in samples)
        and (row.keys() & {"module", "reduce"}) == stages,
        "expected three complete trials and matching stage summaries",
    )
    for stage in stages:
        measurements = [s[stage] for s in samples]
        for sample in measurements:
            wall = sample["wall_ms"]
            require(
                type(sample["exit"]) is int
                and sample["exit"] == 0
                and type(wall) in (float, int)
                and math.isfinite(wall)
                and wall > 0
                and positive_count(sample["peak_bytes"]),
                f"invalid {stage} trial",
            )
        require(
            statistics.median(s["wall_ms"] for s in measurements)
            == row[stage]["median_ms"]
            and max(s["peak_bytes"] for s in measurements)
            == row[stage]["max_peak_bytes"],
            f"invalid {stage} timing or memory summary",
        )


def pipeline_median(samples):
    totals = [sum(x["wall_ms"] for x in trial.values()) for trial in samples]
    return round(statistics.median(totals), 3)


def verify_row(row, method, model):
    verify_trials(row, method)
    require(
        pipeline_median(row["samples"]) == row["median_pipeline_ms"],
        "invalid pipeline median",
    )
    info, color, shape = row["evidence"], row["color"], row["silhouettes"]
    # The archived comparison predates packet hashes in the trial evidence.
    pins = json.loads((ROOT / "docs/gallery/packet-sha256.json").read_bytes())
    packet = pins.get(info["module_sha256"], info.get("packet_sha256"))
    require(
        isinstance(packet, str)
        and re.fullmatch("[0-9a-f]{64}", packet)
        and packet == color.get("packet_sha256")
        and packet == info.get("packet_sha256", packet),
        "inconsistent packet identity",
    )
    count = info["module_triangles"]
    require(
        shape["id"] == model["name"] + "_" + method
        and "error" not in shape
        and "error" not in color
        and model["sha256"] == color["source_sha256"]
        and info["module_sha256"] == color["module_sha256"]
        and positive_count(row["source_triangles"])
        and positive_count(color["source_triangles"])
        and row["source_triangles"] == color["source_triangles"]
        and positive_count(count)
        and positive_count(color["module_triangles"])
        and count == color["module_triangles"]
        and positive_count(info["texture_rgba_bytes"])
        and info["over_target"] is (count > 3000),
        "inconsistent geometry or identity",
    )
    geometry = silhouette_passed(shape) and count <= 3000
    if method == "brc":
        require(
            info.keys().isdisjoint(
                {"glb_triangles", "glb_over_target", "residual_delta"}
            ),
            "unexpected reduction evidence",
        )
    else:
        reduced = info["glb_triangles"]
        require(
            positive_count(reduced)
            and info["glb_over_target"] is (reduced > 3000)
            and type(info["residual_delta"]) is int
            and info["residual_delta"] == count - reduced,
            "inconsistent reduction evidence",
        )
        geometry = geometry and reduced == count
    require(
        color["scope"] == "opaque_base_color"
        and color["directions"] == shape["directions"]
        and all(type(x) is int for d in color["directions"] for x in d),
        "inconsistent color scope or views",
    )
    for array in (color["ious"], color["colors"]):
        require(
            len(array) == 5 and all(map(valid_fraction, array)), "expected five scores"
        )
    visual = min(color["ious"]) >= 0.95 and max(color["colors"]) <= 0.06
    require(
        row["geometry_passed"] is geometry
        and color["passed"] is visual
        and row["passed"] is (geometry and visual),
        "inconsistent pass/fail verdict",
    )


def jobs(folder, summary):
    pins = json.loads((ROOT / "assets/library/sources.json").read_bytes())
    models = {v["name"]: v for v in pins["models"].values()}
    views = json.loads((folder / "views.json").read_bytes())
    by_id = {row["id"]: row for row in views}
    expected = {name + "_" + method for name in LABELS for method in METHODS}
    require(
        summary["source_revision"] == pins["revision"]
        and summary["target"] == 3000
        and summary["trials"] == 3
        and summary["views_sha256"] == sha(ROOT / "scripts/mobile_views.py")
        and expected == set(by_id) == set(summary["results"])
        and len(views) == len(expected),
        "expected the pinned 12-module, three-trial comparison",
    )
    for name in LABELS:
        group = []
        for method in METHODS:
            key = name + "_" + method
            job = by_id[key]
            row = summary["results"][key]
            info = row["evidence"]
            verify_trials(row, method)
            source, module = Path(job["source"]), Path(job["module"])
            require(
                source.is_absolute()
                and module.is_absolute()
                and module.name == "Scene.rbxmx"
                and sha(source) == models[name]["sha256"]
                and sha(module) == info["module_sha256"],
                f"source or module mismatch for {key}",
            )
            raw, _, packet = read_packet(module)
            require(
                len(raw) == info["packet_bytes"]
                and info.get("packet_sha256", packet) == packet,
                f"packet mismatch for {key}",
            )
            info["packet_sha256"] = packet
            spec = {
                "id": key,
                "packet_sha256": packet,
                "source": str(source),
                "module": str(module),
                "source_sha256": models[name]["sha256"],
                "module_sha256": info["module_sha256"],
            }
            if method != "brc":
                reduced = module.parents[2] / "reduced.glb"
                require(
                    sha(reduced) == info["glb_sha256"],
                    f"intermediate mismatch for {key}",
                )
                spec["intermediate"] = str(reduced)
            group.append(spec)
        yield {"model": models[name], "jobs": group}


def evaluate(folder, blender, work):
    summary = json.loads((folder / "summary.json").read_bytes())
    require(
        sha(blender) == summary["binary_sha256"]["blender"],
        "use the Blender executable used for the benchmark",
    )
    specs = list(jobs(folder, summary))
    (work / "jobs.json").write_text(json.dumps(specs), encoding="utf-8")
    renderer = ROOT / "scripts/gallery_render.py"
    subprocess.run(
        [
            blender,
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            renderer,
            "--",
            work,
        ],
        check=True,
        env=work_env(work),
    )
    scores = json.loads((work / "scores.json").read_bytes())
    require(specs == list(jobs(folder, summary)), "input changed during rendering")
    summary["blender"] = scores["blender"]
    summary["source_rgba_bytes"] = scores["source_rgba_bytes"]
    summary["scripts_sha256"] = {
        stem: sha(ROOT / "scripts" / (stem + ".py"))
        for stem in (
            "gallery",
            "gallery_render",
            "gallery_page",
            "gallery_resolution",
            "bench_mobile",
            "production_colors",
            "production_views",
            "mobile_views",
            "mobile_compare",
            "mobile_suite",
        )
    }
    for spec in specs:
        model = spec["model"]
        for method in METHODS:
            key = model["name"] + "_" + method
            row = summary["results"][key]
            row["color"] = scores["colors"][key]
            row["passed"] = row["geometry_passed"] and row["color"]["passed"]
            row["median_pipeline_ms"] = pipeline_median(row["samples"])
            verify_row(row, method, model)
    return summary


def heatmap(a, b):
    # Per-pixel mean absolute difference in display RGB, amplified 4x.
    t = np.minimum(
        np.abs(np.asarray(a, dtype=float) - np.asarray(b, dtype=float)).mean(axis=-1)
        * 4
        / 255,
        1,
    )
    palette = np.asarray([ImageColor.getrgb(c) for c in HEAT])
    channels = [
        np.interp(t, np.linspace(0, 1, len(HEAT)), channel) for channel in palette.T
    ]
    return Image.fromarray(np.rint(np.stack(channels, -1)).astype(np.uint8))


def panels(work, output, name):
    images = {}
    prefix = name + "_"
    for tag in [*COLUMNS[:-1], "blender_raw", "gltfpack_raw"]:
        with Image.open(work / (prefix + tag + ".png")) as raw:
            require(
                raw.size == (448, 448) and raw.mode == "RGBA",
                "unexpected Cycles image format",
            )
            box = raw.getbbox()
            require(
                box and min(*box[:2], 448 - box[2], 448 - box[3]) > 0,
                "blank or clipped render",
            )
            canvas = Image.new("RGB", raw.size, PANEL)
            canvas.paste(raw, mask=raw.getchannel("A"))
            images[tag] = canvas
    images["error"] = heatmap(images["original"], images["brc"])
    for tag, image in images.items():
        image.save(output / (prefix + tag + ".png"), optimize=True)
    return images


def overview(folder, report, art):
    image = Image.new("RGB", (1460, 1192), BG)
    draw = ImageDraw.Draw(image)

    def label(x, y, text, size=22, color=INK, bold=True, anchor="lm"):
        face = ImageFont.truetype("segoeuib.ttf" if bold else "segoeui.ttf", size)
        draw.text((x, y), text, font=face, fill=color, anchor=anchor)

    label(36, 45, "Where does the detail go?", 45)
    label(1420, 48, "3,000 TRIANGLES   /   128 PX ATLAS", 24, MINT, anchor="rm")
    for x, title in enumerate(
        ["Source GLB", "Decimate + BRC", "gltfpack + BRC", "BRC", "BRC error  ×4"]
    ):
        label(352 + 240 * x, 111, title, 23, INK if x != 4 else PEACH, anchor="mm")
    for y, name in enumerate(LABELS):
        top = 140 + 241 * y
        row = report["results"][name + "_brc"]
        label(36, top + 54, LABELS[name], 27)
        label(
            36,
            top + 96,
            f"{row['source_triangles']:,} → {row['evidence']['module_triangles']:,}",
            23,
            DIM,
            False,
        )
        label(
            36,
            top + 144,
            "PASS" if row["passed"] else "MISS",
            21,
            MINT if row["passed"] else PEACH,
        )
        label(36, top + 181, f"Error {max(row['color']['colors']):.3f}", 21, DIM, False)
        for x, tag in enumerate(COLUMNS):
            image.paste(
                art[name][tag].resize((232, 232), Image.Resampling.LANCZOS),
                (236 + 240 * x, top),
            )
    label(
        36,
        1140,
        "Blender Cycles   /   All reducers use the same BRC packaging step.",
        23,
    )
    label(
        36,
        1170,
        "BRC verdicts use five separate views. Maximum base-color error 0.060. Minimum silhouette IoU 0.950.",
        21,
        DIM,
        False,
    )
    image.save(folder / "overview.png", optimize=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "run", type=Path, help="Directory with summary.json and views.json"
    )
    parser.add_argument("output", type=Path, help="Fresh destination")
    add_blender_argument(parser)
    args = parser.parse_args()
    require(not args.output.exists(), "choose a fresh output directory")
    with tempfile.TemporaryDirectory(dir=args.run) as tmp:
        work = Path(tmp).resolve()
        report = evaluate(args.run, args.blender.resolve(), work)
        args.output.mkdir()
        images = args.output / "images"
        images.mkdir()
        art = {n: panels(work, images, n) for n in LABELS}
        overview(args.output, report, art)
        report["image_sha256"] = {p.name: sha(p) for p in sorted(images.glob("*.png"))}
        report["overview_sha256"] = sha(args.output / "overview.png")
        (args.output / "measurements.json").write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        (args.output / "index.html").write_text(
            page(report, LABELS, METHODS), encoding="utf-8", newline="\n"
        )
        print(args.output / "index.html")


if __name__ == "__main__":
    main()
