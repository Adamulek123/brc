"""Fetch or verify the pinned Khronos production benchmark inputs (Python 3.11+)."""

import argparse
import hashlib
import json
import re
import struct
import tempfile
from functools import partial
from pathlib import Path

from pinned_download import open_pinned

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "assets/production/khronos.json"
BASE = "https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def pack_glb(read, name, *, jpeg_only=False):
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
        if jpeg_only:
            check(
                image["mimeType"] == "image/jpeg" and payload.startswith(b"\xff\xd8"),
                "Expected JPEG source",
            )
        else:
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


def scene_triangles(doc, *, reject_instancing=False):
    """Count triangle instances in the active scene, including nested nodes."""
    total = 0
    pending = list(doc["scenes"][doc.get("scene", 0)]["nodes"])
    while pending:
        node = doc["nodes"][pending.pop()]
        pending.extend(node.get("children", []))
        if reject_instancing and "EXT_mesh_gpu_instancing" in node.get(
            "extensions", {}
        ):
            raise ValueError("Unsupported instancing")
        if "mesh" not in node:
            continue
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            check(prim.get("mode", 4) == 4, "expected triangles")
            idx = prim.get("indices", prim["attributes"]["POSITION"])
            count = doc["accessors"][idx]["count"]
            check(count % 3 == 0, "incomplete triangle")
            total += count // 3
    return total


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

    return {
        "triangles": scene_triangles(doc),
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
    with open_pinned(url, timeout=90) as response:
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
        return download(f"{base}/glTF/{uri}", row["components"][uri])

    return pack_glb(read, name)


def check_metadata(row, raw):
    for field, value in inspect_glb(raw).items():
        check(value == row[field], f"Metadata mismatch for {row['id']} field {field}")


def verify_cached(path, row, fetch, rebuild, validate=check_metadata):
    if path.is_file() and path.stat().st_size == row["bytes"]:
        raw = path.read_bytes()
        if matches(raw, row):
            validate(row, raw)
            return
        del raw
    check(fetch, f"Missing or modified {path}. Run with --fetch")
    raw = rebuild(row)
    check(matches(raw, row), f"Packed hash mismatch for {row['id']}")
    validate(row, raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp) / path.name
        staged.write_bytes(raw)
        staged.replace(path)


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
        verify_cached(path, row, fetch, partial(acquire, revision))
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
