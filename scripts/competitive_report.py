"""Render and score a complete independent GLB run, keeping rejected rows."""

import argparse
from collections import Counter
import hashlib
import html
import json
import math
import statistics
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from competitive import LIMITS, METHODS, PINS, ROOT, require, save, sha, tools, work_env

ORDER = ["original", *METHODS]
IOU = 0.95
MAE = 0.06
# Fixed independently of the renderer so a camera change invalidates a replay.
DIRECTIONS = [[1, -2, 1], [-2, 1, 1], [1, 2, -1]]


def check_camera(camera):
    def finite(value):
        return type(value) in (float, int) and math.isfinite(value)

    directions = camera.get("directions")
    require(directions == DIRECTIONS and all(finite(v) for row in directions for v in row),
            "unexpected camera directions")
    center, diameter = camera.get("center"), camera.get("diameter")
    require(isinstance(center, list) and len(center) == 3 and all(map(finite, center))
            and finite(diameter) and diameter > 0, "invalid camera framing")


def matches_manifest(pins, expected):
    # Git normalizes the source manifest to LF. Also recognize raw Windows
    # captures, without accepting any other edits or changing the build log.
    lf = pins.read_bytes().replace(b"\r\n", b"\n")
    return expected in {hashlib.sha256(data).hexdigest()
                        for data in (lf, lf.replace(b"\n", b"\r\n"))}


def read_image(path):
    with Image.open(path) as im:
        require(im.size == (256, 256) and im.mode == "RGBA", f"bad frame: {path}")
        pixels = np.array(im, dtype=np.float64) / 255
    alpha = pixels[:, :, 3]
    mask = alpha >= 0.5
    require(mask.any(), f"empty frame: {path}")
    require(not mask.all(), f"frame has no background: {path}")
    return mask, pixels[:, :, :3] * alpha[:, :, None]


def score(reference, actual):
    mask, rgb = reference
    other, color = actual
    union = mask | other
    iou = int((mask & other).sum()) / int(union.sum())
    error = float(np.abs(rgb[union] - color[union]).mean())
    return dict(iou=iou, mae=error, passed=iou >= IOU and error <= MAE)


def summarize(models):
    result = {}
    for method in ORDER:
        rows = [m["rows"][method] for m in models]
        built = [r for r in rows if r["status"] == "built"]
        scored = [r for r in built if "views" in r]
        result[method] = dict(
            built=len(built),
            resources=sum(not r["over"] for r in built),
            scored=len(scored),
            visual=sum(r["visual"] for r in scored),
            both=sum(r["passed"] for r in rows),
            errors=sum(r["status"] == "error" for r in rows),
            refused=sum(r["status"] == "refused" for r in rows),
            median_ms=statistics.median(r["ms"] for r in rows),
            median_costs={k: statistics.median(r["costs"][k] for r in built) for k in LIMITS} if built else {},
            median_min_iou=statistics.median(r["min_iou"] for r in scored) if scored else None,
            median_max_mae=statistics.median(r["max_mae"] for r in scored) if scored else None,
        )
    return result


def verdict(row):
    if row["status"] != "built":
        return row["status"]
    if "views" not in row:
        return "missing view"
    reasons = row["over"] + ([] if row["visual"] else ["visual"])
    return ", ".join(reasons) or "pass"


def reason(row):
    detail = row.get("reason", verdict(row))
    command = row.get("build.json_command")
    if command:
        detail = detail.replace(command[2].replace("\\", "\\\\"), "original.glb")
    return detail


def portable(root, report):
    """Keep the per-view measurements without workstation paths or tool logs."""
    data = json.loads(json.dumps(report))
    del data["pins_sha256"]
    text = PINS.read_text(encoding="utf8")
    data["pins_lf_sha256"] = hashlib.sha256(text.encode()).hexdigest()
    for model in data["models"]:
        for method, row in model["rows"].items():
            if method in ("blender", "gltfpack"):
                folder = root / model["asset"] / method
                row["warnings"] = Counter(
                    line.split("WARNING:")[-1].strip()
                    for log in folder.glob("reduce.log*")
                    for line in log.read_text(encoding="utf8", errors="replace").splitlines()
                    if "warning" in line.lower()
                )
            if "reason" in row:
                row["reason"] = reason(row)
            for key in list(row):
                if key.endswith("_command"):
                    del row[key]
        brc = model["rows"]["brc"]
        build = root / model["asset"] / "brc/build.json"
        if brc["status"] == "error":
            continue
        result = json.loads(build.read_bytes())["result"]
        if brc["status"] == "refused":
            brc["diagnosis"] = result["diagnosis"]
            brc["attempts"] = len(result["candidates"])
        if brc["status"] == "built":
            selected = result["selected"]
            brc["internal_costs"] = selected["actual"]
            brc["issues"] = sorted({i["code"] for i in selected["issues"]})
            brc["risks"] = [r["code"] for r in selected["decisions"]["visual_risks"]]
    save(root / "measurements.json", data)


def details(root, report):
    """Illustrative crops at native resolution, never used for scoring."""
    examples = [
        ("vintage_radio_transceiver", 2),
        ("wine_bottles_01", 0),
        ("portable_cassette_player", 0),
        ("old_military_compressor", 0),
        ("dutch_ship_medium", 1),
    ]
    sheet = Image.new("RGB", (4 * 256, 32 + len(examples) * 288), "#444a4d")
    draw = ImageDraw.Draw(sheet)
    for col, method in enumerate(ORDER):
        draw.text((col * 256 + 8, 6), method, fill="white", font_size=16)
    models = {m["asset"]: m for m in report["models"]}
    for i, (name, view) in enumerate(examples):
        y = 32 + i * 288
        draw.rectangle((0, y, sheet.width, y + 31), fill="#22292b")
        draw.text((8, y + 5), f"{name} / view {view}", fill="white", font_size=16)
        for col, method in enumerate(ORDER):
            row = models[name]["rows"][method]
            if "views" in row:
                with Image.open(root / name / "images" / method / f"{view}.png") as im:
                    sheet.paste(im, (col * 256, y + 32), im)
            else:
                draw.text((col * 256 + 88, y + 150), verdict(row), fill="#ffb48c", font_size=18)
    sheet.save(root / "details.png")


def gallery(root, report):
    page = ["""<!doctype html><meta charset="utf-8"><title>Native GLB comparison</title>
<style>
body{background:#121819;color:#ebeeed;font:16px/1.5 system-ui;margin:2em auto;max-width:1120px}
a{color:#82cfdd}table{width:100%;border-spacing:0;text-align:left;font-variant-numeric:tabular-nums}
td,th{padding:.45em;border-bottom:1px solid #485052} td{vertical-align:top}
img{display:block;width:100%;max-width:256px;background:#525960;margin:4px 0}
.pass{color:#8eddbc}strong{color:#ffb48c}article table{table-layout:fixed}h2{margin-top:2em}
</style><h1>Native GLB comparison</h1>
<p>30 Poly Haven props · Blender Cycles · 3 matched views per available GLB ·
<a href="results.json">Raw data</a></p>
<p>Limits of 6,000 triangles, 24 primitive instances, 1,310,720 decoded RGBA bytes and
3,200,000 GLB bytes. Every view needs IoU ≥ 0.95 and RGB MAE ≤ 0.06.
Times include all attempts. Visual counts include over-budget outputs.</p>
<table><tr><th>Method<th>Built<th>In budget<th>Visual<th>Both<th>Median ms"""]
    for name, summary in report["summary"].items():
        page.append(f'<tr><td>{name}<td>{summary["built"]}<td>{summary["resources"]}'
                    f'<td>{summary["visual"]}<td>{summary["both"]}<td>{summary["median_ms"]:.1f}')
    page.append("</table>")
    sheet = Image.new("RGB", (4 * 180, 32 + 30 * 166), "#22292b")
    draw = ImageDraw.Draw(sheet)
    for col, method in enumerate(ORDER):
        draw.text((col * 180 + 8, 8), method, fill="white", font_size=16)
    for i, model in enumerate(report["models"]):
        name = model["asset"]
        page.append(f'<article><h2>{i+1} · {html.escape(name)}</h2><table><tr>')
        y = 32 + i * 166
        draw.text((8, y), name, fill="white", font_size=14)
        for col, method in enumerate(ORDER):
            row = model["rows"][method]
            label = verdict(row)
            cls = "pass" if row["passed"] else "fail"
            page.append(f'<td><b>{method}</b> · <strong class="{cls}">{label}</strong><br>')
            x = col * 180
            if "views" not in row:
                draw.text((x + 16, y + 84), label, fill="#ffb48c", font_size=16)
                page.append(html.escape(reason(row)))
                continue
            c = row["costs"]
            page.append(f'{c["triangles"]:,} tri · {c["primitives"]} prim<br>'
                        f'{c["rgba_bytes"]:,} B RGBA<br>{c["glb_bytes"]:,} B GLB · {row["ms"]:.1f} ms')
            removed = model["camera"]["removed_duplicates"][method]
            page.append(f"<br>{removed} duplicates removed on import")
            for j, view in enumerate(row["views"]):
                src = f'{name}/images/{method}/{j}.png'
                page.append(f'<img loading="lazy" src="{src}" alt="{method} view {j}">'
                            f'IoU {view["iou"]:.4f} · MAE {view["mae"]:.4f}')
                if j == 0:
                    with Image.open(root / src) as im:
                        thumb = im.resize((144, 144), Image.Resampling.LANCZOS)
                    sheet.paste(thumb, (x + 18, y + 20), thumb)
        page.append("</table></article>")
    (root / "index.html").write_text("\n".join(page), encoding="utf8")
    sheet.save(root / "overview.png")


def evaluate(root, report):
    invalid = []
    for model in report["models"]:
        folder = root / model["asset"]
        model["camera"] = camera = json.loads((folder / "camera.json").read_bytes())
        check_camera(camera)
        refs = []
        for method in ORDER:
            row = model["rows"][method]
            row["passed"] = False
            if row["status"] != "built":
                continue
            require(sha(folder / row["file"]) == row["costs"]["sha256"], "changed GLB")
            views = []
            try:
                require(method not in camera["errors"], "render failure")
                for i in range(3):
                    path = folder / "images" / method / f"{i}.png"
                    frame = read_image(path)
                    if method == "original":
                        refs.append(frame)
                    view = score(refs[i], frame)
                    views.append(dict(view, png_sha256=sha(path)))
            except (OSError, ValueError, IndexError) as exc:
                row["reason"] = str(exc)
                invalid.append([model["asset"], method])
                continue
            row.update(views=views, visual=all(v["passed"] for v in views),
                       min_iou=min(v["iou"] for v in views), max_mae=max(v["mae"] for v in views))
            row["passed"] = not row["over"] and row["visual"]
    report.update(invalid=invalid, summary=summarize(report["models"]), min_iou=IOU, max_mae=MAE)
    save(root / "results.json", report)
    gallery(root, report)
    print(json.dumps(report["summary"], indent=2))
    require(not invalid, f"invalid evidence: {invalid}")
    portable(root, report)
    details(root, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--score-only", action="store_true", help="reuse an existing capture")
    args = parser.parse_args()
    root = args.out.resolve()
    report = json.loads((root / "builds.json").read_bytes())
    pins = json.loads(PINS.read_bytes())["models"]
    require(matches_manifest(PINS, report["pins_sha256"]) and report["limits"] == LIMITS, "policy/input drift")
    require([m["asset"] for m in report["models"]] == [p["asset"] for p in pins], "partial run")
    for model, pin in zip(report["models"], pins, strict=True):
        require(model["rows"]["original"]["costs"]["sha256"] == pin["sha256"], "source changed")
    if not args.score_only:
        require(not (root / "render.log").exists(), "use a fresh run for new captures")
        require(sha(tools.BLENDER) == report["tools"][tools.BLENDER.name], "Blender changed")
        cmd = [tools.BLENDER, "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code",
               "1", "--python", ROOT / "scripts/competitive_render.py", "--", root]
        with (root / "render.log").open("xb") as log:
            subprocess.run(cmd, check=True, env=work_env(root), stdout=log, stderr=subprocess.STDOUT)
    evaluate(root, report)


if __name__ == "__main__":
    main()
