"""Verify six Poly Haven stress cases. Add --fetch to repair missing or changed files."""

import argparse
import json
import re
from pathlib import Path

from production_khronos import ROOT, check, verify_cached
from production_polyhaven import rebuild as rebuild_polyhaven

CATALOG = ROOT / "assets/edge/sources.json"
CACHE = Path(".local/edge31/fresh")


def rebuild(model):
    print(f"Fetching {model['id']}", flush=True)
    return rebuild_polyhaven(model, require_all=True)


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
        verify_cached(ROOT / path, model, fetch, rebuild)
    return models


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Download and verify inputs"
    )
    models = verify(parser.parse_args().fetch)
    print(f"Verified {len(models)} GLBs ({sum(m['bytes'] for m in models):,} bytes)")
