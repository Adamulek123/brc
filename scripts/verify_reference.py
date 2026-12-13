"""Blender stamps PNG metadata. Compare decoded pixels and exact source bytes."""
import sys
from pathlib import Path
from PIL import Image


def content(path):
    if path.suffix == ".png":
        with Image.open(path) as image:
            return image.size, image.mode, image.tobytes()
    return path.read_bytes()


old, new = Path("fixtures"), Path(sys.argv[1])
files = {p.relative_to(root) for root in (old, new) for p in root.rglob("*") if p.is_file()}
changed = [str(p) for p in sorted(files)
           if not (old/p).is_file() or not (new/p).is_file() or content(old/p) != content(new/p)]
print(f"{len(files)} files checked, {len(changed)} differences", *changed, sep="\n")
sys.exit(int(bool(changed)))
