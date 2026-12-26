"""Verify the Poly Haven production set. Pass --fetch to rebuild missing or bad files."""

import argparse
import json
import re
import struct
import time
from pathlib import Path
from urllib.request import Request, urlopen

from production_khronos import ROOT, check, matches, pack_glb, verify_cached

PINS = ROOT / "assets/production/polyhaven.json"
CACHE = Path(".local/production/polyhaven")
PREFIX = "https://dl.polyhaven.org/file/ph-assets/Models/"


def download(pin):
    size, url = pin["bytes"], pin["url"]
    if not url.startswith(PREFIX) or not 0 < size <= 64 * 1024**2:
        raise ValueError(f"Unexpected Poly Haven source {url!r}")
    request = Request(
        url, headers={"User-Agent": "BlenderRobloxCompiler/1.0 (mobile benchmark)"}
    )
    for attempt in range(3):
        try:
            with urlopen(request, timeout=60) as response:
                data = response.read(size + 1)
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)
            continue
        if not matches(data, pin):
            raise ValueError(f"Poly Haven source changed at {url}")
        return data


def package(read):
    """Preserve vertex, index and JPEG bytes. Only their container changes."""
    return pack_glb(read, "model", jpeg_only=True)


def rebuild(model, *, require_all=False):
    # Preserve image slots while fetching each source only once per rebuild.
    fetched = {}

    def read(name):
        if name not in fetched:
            fetched[name] = download(model["files"][name])
        return fetched[name]

    raw = package(read)
    if require_all:
        check(fetched.keys() == model["files"].keys(), "Unused source pins")
    return raw


def check_counts(model, glb):
    """These inputs have one flat scene of indexed triangle meshes."""
    length = struct.unpack_from("<I", glb, 12)[0]
    doc = json.loads(glb[20 : 20 + length])
    triangles = 0
    for node in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        for primitive in doc["meshes"][doc["nodes"][node]["mesh"]]["primitives"]:
            count = doc["accessors"][primitive["indices"]]["count"]
            if primitive.get("mode", 4) != 4 or count % 3:
                raise ValueError(f"Unexpected primitive in {model['id']}")
            triangles += count // 3
    if triangles != model["triangles"] or any(
        len(doc[key]) != model[key] for key in ("meshes", "images", "materials")
    ):
        raise ValueError(f"GLB counts disagree with manifest for {model['id']}")


def verify(model, fetch=False):
    key = model["asset"]
    path = CACHE / (key + ".glb")
    if not re.fullmatch("[a-z_0-9]+", key) or model["path"] != path.as_posix():
        raise ValueError(f"Unexpected asset path for {key}")

    def acquire(row):
        print(f"Fetching Poly Haven {key} ({row['resolution']})", flush=True)
        return rebuild(row)

    verify_cached(ROOT / path, model, fetch, acquire, check_counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Download and package missing or modified GLBs",
    )
    args = parser.parse_args()
    models = json.loads(PINS.read_bytes())["models"]
    if len(models) != 12 or any(
        len({m[field] for m in models}) != len(models)
        for field in ("id", "path", "sha256")
    ):
        raise ValueError("Expected 12 unique Poly Haven models")
    for model in models:
        verify(model, args.fetch)
    print(
        f"Verified {len(models)} Poly Haven GLBs ({sum(m['bytes'] for m in models):,} bytes)"
    )


if __name__ == "__main__":
    main()
