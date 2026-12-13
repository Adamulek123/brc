"""Blender stamps PNG metadata. Compare decoded pixels and exact source bytes."""
import argparse
import json
from pathlib import Path
from PIL import Image


def content(path):
    if path.suffix == ".png":
        with Image.open(path) as image:
            return image.size, image.mode, image.tobytes()
    return path.read_bytes()


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("stage", type=Path)
parser.add_argument("--pack", choices=["library", "rigs", "complex"])
args = parser.parse_args()
old, new = Path("fixtures"), args.stage
files = {p.relative_to(root) for root in (old, new) for p in root.rglob("*") if p.is_file()}
if args.pack:
    cases = json.loads((Path("assets") / args.pack / "cases.json").read_bytes())
    ids = {c["id"] for c in cases}
    files = {p for p in files if p.parts[0] in ids}
    files.update(Path(c["id"]) / f"{f}.{ext}" for c in cases for f in c["frames"] for ext in ("json", "png"))
changed = [str(p) for p in sorted(files)
           if not (old/p).is_file() or not (new/p).is_file() or content(old/p) != content(new/p)]
print(f"{len(files)} files checked, {len(changed)} differences", *changed, sep="\n")
raise SystemExit(int(bool(changed)))
