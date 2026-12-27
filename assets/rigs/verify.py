"""Verify rig snapshots and compare JSON bytes and decoded RGB with the fixtures."""
import json
import math
from pathlib import Path
import sys

from PIL import Image


def pixels(path, size):
    with Image.open(path) as image:
        if image.mode != "RGB" or image.size != (size, size):
            raise ValueError(f"Expected {size}x{size} RGB image at {path}")
        if size == 256:
            box = image.getbbox()
            if not box or min(box[:2]) < 12 or max(box[2:]) > 244:
                raise ValueError(f"Blank or too close to the border at {path}")
        return image.tobytes()


def verify(case, stage):
    reference = Path("fixtures") / case["id"]
    candidate = stage / case["id"]
    differences = []
    views = set()
    poses = []
    for frame in case["frames"]:
        name = f"{frame}.json"
        data = (candidate / name).read_bytes()
        if data != (reference / name).read_bytes():
            differences.append(candidate / name)
        source = json.loads(data)
        mesh, = source["meshes"]
        vertices = mesh["vertices"]
        slope = math.tan(math.radians(source["fov"] / 2))
        if any(max(abs(x), abs(z)) > .881 * slope * (source["distance"] + y)
               for x, y, z in vertices):
            raise ValueError(f"Outside framing margin at {candidate / name}")
        # A rigid turntable preserves all distances from vertex zero.
        distances = [math.dist(vertices[0], v) for v in vertices]
        for previous in poses:
            if max(abs(x - y) for x, y in zip(distances, previous, strict=True)) < .001:
                raise ValueError(f"Repeated or rigid pose at {candidate / name}")
        poses.append(distances)
        name = f"{frame}.png"
        rgb = pixels(candidate / name, 256)
        if rgb != pixels(reference / name, 256):
            differences.append(candidate / name)
        if rgb in views or max(rgb) < 48:
            raise ValueError(f"Repeated or dark render at {candidate / name}")
        views.add(rgb)

    albedo = candidate / "albedo.png"
    if "uv" in mesh:
        if pixels(albedo, 512) != pixels(reference / albedo.name, 512):
            differences.append(albedo)
    elif albedo.exists() or (reference / albedo.name).exists():
        raise ValueError(f"Unexpected texture for {case['id']}")
    print(f"{case['id']} compared {len(views)} distinct skinned poses")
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
