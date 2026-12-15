"""Verify the Poly Haven production set. Pass --fetch to rebuild missing or bad files."""

import argparse
import hashlib
import json
import re
import struct
import tempfile
import time
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "assets/production/polyhaven.json"
CACHE = Path(".local/production/polyhaven")
PREFIX = "https://dl.polyhaven.org/file/ph-assets/Models/"


def digest(data):
    return hashlib.sha256(data).hexdigest()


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
        if len(data) != size or digest(data) != pin["sha256"]:
            raise ValueError(f"Poly Haven source changed at {url}")
        return data


def package(read):
    """Preserve vertex, index and JPEG bytes. Only their container changes."""
    doc = json.loads(read("model.gltf"))
    (buffer,) = doc["buffers"]
    body = bytearray(read(buffer.pop("uri")))
    if len(body) != buffer["byteLength"]:
        raise ValueError("Geometry buffer length mismatch")
    for image in doc["images"]:
        data = read(image.pop("uri"))
        if image["mimeType"] != "image/jpeg" or data[:2] != b"\xff\xd8":
            raise ValueError("Expected JPEG source")
        body.extend(b"\0" * (-len(body) % 4))
        image["bufferView"] = len(doc["bufferViews"])
        doc["bufferViews"].append(
            {"buffer": 0, "byteOffset": len(body), "byteLength": len(data)}
        )
        body.extend(data)
    buffer["byteLength"] = len(body)
    body.extend(b"\0" * (-len(body) % 4))
    header = json.dumps(doc, separators=(",", ":"), sort_keys=True).encode()
    header += b" " * (-len(header) % 4)
    return b"".join(
        (
            struct.pack(
                "<4sIII4s",
                b"glTF",
                2,
                28 + len(header) + len(body),
                len(header),
                b"JSON",
            ),
            header,
            struct.pack("<I4s", len(body), b"BIN\0"),
            body,
        )
    )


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
    path = ROOT / path
    if path.is_file() and path.stat().st_size == model["bytes"]:
        glb = path.read_bytes()
        if digest(glb) == model["sha256"]:
            check_counts(model, glb)
            return
    if not fetch:
        raise ValueError(f"Missing or modified {path}, rerun with --fetch")
    print(f"Fetching Poly Haven {key} ({model['resolution']})", flush=True)
    glb = package(lambda name: download(model["files"][name]))
    if len(glb) != model["bytes"] or digest(glb) != model["sha256"]:
        raise ValueError(f"Rebuilt GLB hash mismatch for {key}")
    check_counts(model, glb)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        staged.write_bytes(glb)
        staged.replace(path)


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
