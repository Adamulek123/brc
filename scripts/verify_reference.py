"""Blender stamps PNG metadata. Compare decoded pixels and exact source bytes."""
import argparse
import json
from pathlib import Path
from PIL import Image


def content(path):
    if path.suffix == ".png":
        with Image.open(path) as image:
            # RGBA conversion clips 16-bit grayscale samples and loses their transparency key.
            if image.mode in ("I", "I;16"):
                return image.size, image.mode, image.tobytes(), image.info.get("transparency")
            pixels = image
            if image.mode == "P" or "transparency" in image.info:
                pixels = image.convert("RGBA")
            return image.size, image.mode, pixels.tobytes()
    return path.read_bytes()


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("stage", type=Path)
parser.add_argument("--pack", choices=["library", "rigs", "complex"])
args = parser.parse_args()
old, new = Path("fixtures"), args.stage
if not old.is_dir() or not new.is_dir():
    parser.error("expected both fixture directories")
catalog = Path("assets") / args.pack if args.pack else Path(".")
cases = json.loads((catalog / "cases.json").read_bytes())
expected = {
    Path(case["id"]) / f"{frame}.{ext}"
    for case in cases for frame in case["frames"] for ext in ("json", "png")
}
if not expected:
    parser.error("empty reference catalog")
files = {p.relative_to(root) for root in (old, new) for p in root.rglob("*") if p.is_file()}
if args.pack:
    ids = {c["id"] for c in cases}
    files = {p for p in files if p.parts[0] in ids}
files.update(expected)
changed = [str(p) for p in sorted(files)
           if not (old/p).is_file() or not (new/p).is_file() or content(old/p) != content(new/p)]
print(f"{len(files)} files checked, {len(changed)} differences", *changed, sep="\n")
raise SystemExit(int(bool(changed)))
