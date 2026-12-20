"""Fetch or verify the pinned Khronos production benchmark inputs (Python 3.11+)."""

import argparse
import hashlib
import json
import re
import struct
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "assets/production/khronos.json"
BASE = "https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def pack_glb(read, name):
    """Wrap one pinned glTF buffer and its original PNG/JPEG streams."""
    doc = json.loads(read(name + ".gltf"))
    (buffer,) = doc["buffers"]
    data = bytearray(read(buffer.pop("uri")))
    check(len(data) == buffer["byteLength"], "geometry length mismatch")
    for image in doc["images"]:
        uri = image.pop("uri")
        payload = read(uri)
        data.extend(b"\0" * (-len(data) % 4))
        image["bufferView"] = len(doc["bufferViews"])
        image["mimeType"] = {".png": "image/png", ".jpg": "image/jpeg"}[
            Path(uri).suffix.lower()
        ]
        doc["bufferViews"].append(
            {"buffer": 0, "byteOffset": len(data), "byteLength": len(payload)}
        )
        data.extend(payload)
    buffer["byteLength"] = len(data)
    data.extend(b"\0" * (-len(data) % 4))
    body = json.dumps(
        doc, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode()
    body += b" " * (-len(body) % 4)
    header = struct.pack(
        "<4sIII4s", b"glTF", 2, 28 + len(body) + len(data), len(body), b"JSON"
    )
    return b"".join([header, body, struct.pack("<I4s", len(data), b"BIN\0"), data])


def inspect_glb(raw):
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", raw)
    check(
        (magic, version, length, kind) == (b"glTF", 2, len(raw), b"JSON"), "invalid GLB"
    )
    doc = json.loads(raw[20 : 20 + size])
    check(not doc.get("animations") and not doc.get("skins"), "expected a static model")
    (buffer,) = doc["buffers"]
    check("uri" not in buffer, "external geometry")
    check(
        doc["images"]
        and all("uri" not in i and "bufferView" in i for i in doc["images"]),
        "external or missing image",
    )

    def triangles(node_id):
        node = doc["nodes"][node_id]
        total = sum(triangles(i) for i in node.get("children", []))
        if "mesh" in node:
            for prim in doc["meshes"][node["mesh"]]["primitives"]:
                check(prim.get("mode", 4) == 4, "expected triangles")
                idx = prim.get("indices", prim["attributes"]["POSITION"])
                count = doc["accessors"][idx]["count"]
                check(count % 3 == 0, "incomplete triangle")
                total += count // 3
        return total

    roots = doc["scenes"][doc.get("scene", 0)]["nodes"]
    return {
        "triangles": sum(triangles(i) for i in roots),
        "materials": len(doc["materials"]),
        "images": len(doc["images"]),
        "formats": sorted({i["mimeType"] for i in doc["images"]}),
        "extensions": sorted(doc.get("extensionsUsed", [])),
    }


def matches(raw, record):
    return (
        len(raw) == record["bytes"]
        and hashlib.sha256(raw).hexdigest() == record["sha256"]
    )


def download(url, pin):
    with urllib.request.urlopen(url, timeout=90) as response:
        raw = response.read(pin["bytes"] + 1)
    check(matches(raw, pin), f"Source mismatch at {url}")
    return raw


def acquire(revision, row):
    name = row["name"]
    base = f"{BASE}/{revision}/Models/{name}"
    if "components" not in row:
        return download(f"{base}/glTF-Binary/{name}.glb", row)

    def read(uri):
        check(
            re.fullmatch(r"[a-zA-Z0-9._-]+", uri) and uri not in (".", ".."),
            "invalid component",
        )
        return download(
            f"{base}/glTF/{urllib.parse.quote(uri)}", row["components"][uri]
        )

    return pack_glb(read, name)


def verify(fetch=False):
    catalog = json.loads(MANIFEST.read_bytes())
    rows = catalog["models"]
    revision = catalog["revision"]
    check(re.fullmatch(r"[0-9a-f]{40}", revision), "expected a Git commit")
    check(
        len(rows) == 12 and len({r["sha256"] for r in rows}) == 12,
        "invalid asset count",
    )
    seen = set()
    for row in rows:
        name = row["name"]
        identifier = "khronos-" + name.lower()
        check(
            re.fullmatch("[a-zA-Z0-9]+", name) and identifier not in seen,
            "invalid name",
        )
        seen.add(identifier)
        path = ROOT / ".local/production/khronos" / (name + ".glb")
        check(
            row["path"] == path.relative_to(ROOT).as_posix()
            and row["id"] == identifier,
            "invalid metadata",
        )
        raw = (
            path.read_bytes()
            if path.is_file() and path.stat().st_size == row["bytes"]
            else b""
        )
        replace = not matches(raw, row)
        if replace:
            check(fetch, f"Missing or modified {path}. Run with --fetch")
            raw = acquire(revision, row)
            check(matches(raw, row), f"Packed hash mismatch for {name}")
        for k, v in inspect_glb(raw).items():
            check(v == row[k], f"Metadata mismatch for {name} field {k}")
        if replace:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=path.parent) as temp:
                staged = Path(temp) / path.name
                staged.write_bytes(raw)
                staged.replace(path)
        del raw
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Download missing or modified inputs"
    )
    rows = verify(parser.parse_args().fetch)
    print(
        f"Verified {len(rows)} Khronos GLBs ({sum(r['bytes'] for r in rows):,} bytes)"
    )
