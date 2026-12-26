"""Render paired source/module files with the showcase camera in headless Blender."""

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mobile_suite import sha
from showcase_render import ROOT, render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "pairs",
        type=Path,
        help="edge_suite work directory or pairs of NAME.glb and NAME.rbxmx",
    )
    parser.add_argument("out", type=Path)
    parser.add_argument("--pitch", type=float, default=18)
    parser.add_argument("--yaw", type=float, default=-32)
    parser.add_argument("--size", type=int, default=768)
    parser.add_argument("--samples", type=int, default=32)
    parser.add_argument("--only", nargs="+")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    base = args.pairs.resolve()
    report = base / "report.json"
    records = {}
    if report.is_file():
        rows = json.loads(report.read_bytes())["rows"]
        models = json.loads((ROOT / "assets/edge/sources.json").read_bytes())["models"]
        # Keep the six-case default gallery stable. Explicit selections can
        # also include any of the three pinned controls in the suite report.
        if args.only:
            for name in ("khronos", "polyhaven"):
                manifest = ROOT / f"assets/production/{name}.json"
                models.extend(
                    m
                    for m in json.loads(manifest.read_bytes())["models"]
                    if m["id"] in args.only and m["id"] in rows
                )
        for model in models:
            key = model["id"]
            if "module_sha256" in rows[key]:
                records[key] = (ROOT / model["path"], base / key / "selected.rbxmx")
            else:
                print(key, rows[key]["status"], flush=True)
    else:
        records = {p.stem: (p, p.with_suffix(".rbxmx")) for p in base.glob("*.glb")}
    keys = args.only or sorted(records)
    if not keys or len(set(keys)) != len(keys):
        parser.error("expected distinct model names")
    cases = []
    for key in keys:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", key):
            parser.error("invalid model name")
        if key not in records:
            parser.error("no source and selected module for " + key)
        src, module = records[key]
        source_sha, module_sha = sha(src), sha(module)
        if report.is_file() and (
            source_sha != rows[key]["source_sha256"]
            or module_sha != rows[key]["module_sha256"]
        ):
            parser.error("changed inputs for " + key)
        cases.append(
            {
                "id": key,
                "pitch": args.pitch,
                "yaw": args.yaw,
                "source": {
                    "path": src.relative_to(ROOT).as_posix(),
                    "sha256": source_sha,
                    "image": f"images/{key}-source.png",
                },
                "module": {"sha256": module_sha, "image": f"images/{key}-module.png"},
            }
        )
    args.out.mkdir(parents=True)
    for key in keys:
        folder = args.out / key
        folder.mkdir()
        shutil.copyfile(records[key][1], folder / "selected.rbxmx")
    (args.out / "data.json").write_text(json.dumps({"cases": cases}), encoding="utf-8")
    render(args.out.resolve(), args.size, args.samples)


if __name__ == "__main__":
    main()
