"""Compare the library subset, ignoring time-dependent PNG metadata."""
import json
from pathlib import Path
import sys

from PIL import Image


def pixels(path, size):
    with Image.open(path) as image:
        if image.mode != "RGB" or image.size != (size, size):
            raise ValueError(f"Expected {size}x{size} RGB image at {path}")
        return image.tobytes()


def verify(case, stage):
    reference = Path("fixtures") / case["id"]
    candidate = stage / case["id"]
    differences = []
    if pixels(reference / "albedo.png", 512) != pixels(candidate / "albedo.png", 512):
        differences.append(candidate / "albedo.png")
    views = set()
    for frame in case["frames"]:
        name = f"{frame}.json"
        if (reference / name).read_bytes() != (candidate / name).read_bytes():
            differences.append(candidate / name)
        name = f"{frame}.png"
        rgb = pixels(candidate / name, 256)
        if pixels(reference / name, 256) != rgb:
            differences.append(candidate / name)
        if max(rgb) < 48 or rgb in views:
            raise ValueError(f"Blank or repeated view at {candidate / name}")
        views.add(rgb)
    print(f"{case['id']} compared {len(views)} views and albedo")
    return differences


cases = json.loads(Path(__file__).with_name("cases.json").read_text())
if not isinstance(cases, list) or not cases or any(not case["frames"] for case in cases):
    sys.exit("Expected a nonempty pack with frames for every case")
stage = Path(sys.argv[1])
if not stage.is_dir():
    sys.exit(f"Missing staging directory: {stage}")
changed = [path for case in cases for path in verify(case, stage)]
print(f"{len(changed)} differences", *changed, sep="\n")
sys.exit(int(bool(changed)))
