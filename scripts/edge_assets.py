"""Verify six Poly Haven stress cases. Add --fetch to repair missing or changed files."""

import argparse
import json
import re
import tempfile
from pathlib import Path

from production_khronos import check, inspect_glb, matches
from production_polyhaven import download, package

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "assets/edge/sources.json"
CACHE = Path(".local/edge31/fresh")


def rebuild(model):
    # Several materials refer to the same JPEG. Preserve the glTF image slots,
    # but fetch and verify that JPEG only once per model.
    fetched = {}

    def read(name):
        if name not in fetched:
            fetched[name] = download(model["files"][name])
        return fetched[name]

    raw = package(read)
    check(fetched.keys() == model["files"].keys(), "Unused source pins")
    return raw


def verify(fetch=False):
    catalog = json.loads(CATALOG.read_bytes())
    models = catalog["models"]
    check(
        len(models) == 6 and len({m["sha256"] for m in models}) == 6,
        "Expected six unique GLBs",
    )
    existing = json.loads((ROOT / "assets/production/polyhaven.json").read_bytes())
    seen = {m["asset"] for m in existing["models"]}
    for model in models:
        key = model["id"]
        check(
            re.fullmatch("[a-z_0-9]+", key) and key not in seen,
            f"Invalid or duplicate Poly Haven ID {key}",
        )
        seen.add(key)
        path = CACHE / (key + ".glb")
        check(model["path"] == path.as_posix(), f"Unexpected path for {key}")
        path = ROOT / path
        raw = (
            path.read_bytes()
            if path.is_file() and path.stat().st_size == model["bytes"]
            else b""
        )
        replace = not matches(raw, model)
        if replace:
            check(fetch, f"Missing or modified {path}. Run with --fetch")
            print(f"Fetching {key}", flush=True)
            raw = rebuild(model)
            check(matches(raw, model), f"GLB hash mismatch for {key}")
        for field, value in inspect_glb(raw).items():
            check(model[field] == value, f"Incorrect {field} for {key}")
        if replace:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                staged = Path(tmp) / path.name
                staged.write_bytes(raw)
                staged.replace(path)
    return models


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Download and verify inputs"
    )
    models = verify(parser.parse_args().fetch)
    print(f"Verified {len(models)} GLBs ({sum(m['bytes'] for m in models):,} bytes)")
