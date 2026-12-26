"""Convert Studio MCP JPEG/PNG bytes from a specific run, retaining the originals."""
import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
from PIL import Image

parser = argparse.ArgumentParser()
parser.add_argument("run", type=Path)
args = parser.parse_args()
root = args.run.resolve()
scores = json.loads((root / "scores.json").read_text())
if scores["backend"] != "preview":
    raise ValueError("use the directory that generated the place")
captures = root / "captures"
manifest = captures / "verified.json"
verified = None
if manifest.exists():
    verified = json.loads(manifest.read_bytes())["frames"]
    if not isinstance(verified, dict) or not verified.keys() <= scores["frames"].keys():
        raise ValueError("invalid managed capture selection")
elif (captures / "plan.json").exists():
    raise ValueError("managed capture has not finished")
count = 0
for key, record in scores["frames"].items():
    if verified is not None and key not in verified:
        continue  # Managed --only runs can cover a subset of the preview.
    packet = record["packet"]
    if hashlib.sha256((root / (key + ".json")).read_bytes()).hexdigest() != packet:
        raise ValueError(f"{key} packet changed")
    path = captures / (key + "-" + packet + ".b64")
    if verified is None and not path.exists():
        continue
    encoded = path.read_bytes()
    if verified is not None:
        frame = verified[key]
        if (
            frame["packet"] != packet
            or frame["fixture"] != record["fixture"]
            or frame["bytes"] != hashlib.sha256(encoded).hexdigest()
        ):
            raise ValueError(f"{key} managed capture changed")
    raw = base64.b64decode(encoded.strip(), validate=True)
    target = path.with_suffix(".png")
    with Image.open(io.BytesIO(raw)) as img:
        if img.format not in ("JPEG","PNG") or max(img.size)>4096 or img.width<img.height or img.height<256:
            raise ValueError(f"{key} invalid viewport")
        img.convert("RGB").save(target,compress_level=1)
    count += 1
print(f"Converted {count} of {len(scores['frames'])} frames")
if count == 0:
    raise SystemExit(2)
