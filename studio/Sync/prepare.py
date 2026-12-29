"""Index verified GLBs for existing Studio templates. Writes only a local JSON file."""

import argparse
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def entries(manifest):
    if manifest.stat().st_size > 1 << 20:
        raise ValueError("handoff exceeds 1 MiB")
    rows = json.loads(manifest.read_bytes(), object_pairs_hook=unique)
    if not isinstance(rows, dict) or not 1 <= len(rows) <= 512:
        raise ValueError("expected 1–512 entries from handoff.json")
    files = {}
    root = manifest.resolve(strict=True).parent
    for asset, row in rows.items():
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}_[0-9a-f]{12}", asset):
            raise ValueError(f"invalid BRC asset ID {asset!r}")
        if not isinstance(row, dict) or row.keys() != {"path", "sha256"}:
            raise ValueError(f"{asset} needs path and sha256")
        raw, digest = row["path"], row["sha256"]
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError(f"invalid digest for {asset}")
        if not isinstance(raw, str) or re.search(r"[:\\\x00-\x1f]", raw):
            raise ValueError(f"invalid path for {asset}")
        path = Path(raw)
        if path.anchor or ".." in path.parts or path.suffix not in {".glb", ".rbxmx"}:
            raise ValueError(f"unsafe or unsupported handoff path for {asset}")
        if (
            path.resolve(strict=True).parent != root
            or path.is_symlink()
            or not path.is_file()
        ):
            raise ValueError(f"{asset} must be a regular file beside the manifest")
        if files.setdefault(path, digest) != digest:
            raise ValueError(f"conflicting digests for {path}")
        yield asset, path, digest


def verify(brc, path, digest, scale):
    run = subprocess.run(
        [brc, "verify", str(path), "--sha256", digest, "--json"],
        capture_output=True,
        timeout=120,
        check=False,
    )
    if run.returncode:
        raise ValueError(
            f"verify failed for {path}: {(run.stdout or run.stderr)[:600]!r}"
        )
    result = json.loads(run.stdout)["result"]
    if result["gate_passed"] is not True or result["glb_sha256"] != digest:
        raise ValueError(f"verification mismatch for {path}")
    bounds = result.get("bounds")
    if not isinstance(bounds, dict) or not {"min", "max", "space"} <= bounds.keys():
        raise ValueError(
            f"{path} lacks result.bounds in brc verify. Use --brc with a build containing "
            "GLB bounds (main at 15f5616 or later). The standalone #176/#177 builds "
            "can export handoff.json but cannot supply the required bounds."
        )
    lo, hi = bounds["min"], bounds["max"]
    if bounds["space"] != "glb" or len(lo) != 3 or len(hi) != 3:
        raise ValueError(f"missing GLB bounds for {path}")
    if not all(math.isfinite(x * scale) for x in lo + hi) or any(
        a > b for a, b in zip(lo, hi)
    ):
        raise ValueError(f"invalid GLB bounds for {path}")
    return [result["mesh_parts"], *(n * scale for n in lo + hi)]


def prepare(manifest, output, brc, scale):
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("studs per meter must be finite and positive")
    rows = list(entries(manifest))
    if not any(path.suffix == ".glb" for _, path, _ in rows):
        raise ValueError("no static GLB in this delivery")
    if output.exists():
        raise FileExistsError(output)
    # Write the index last. Never stage meshes, import assets or contact Studio.
    models, checked, index = {}, set(), ["brc-sync-1"]
    for asset, path, digest in rows:
        if path.suffix == ".rbxmx":
            print(f"{asset} skipped (module)")
            continue
        if path not in checked:
            if path.stat().st_size > 256 << 20:
                raise ValueError(f"oversized GLB {path}")
            with path.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                    raise ValueError(f"digest mismatch for {path}")
            checked.add(path)
        # Importing a previous revision under the same SKU must not silently
        # label its old mesh with the current digest.
        name = f"BRC_{digest}"
        if digest not in models:
            models[digest] = verify(brc, path, digest, scale)
        index.append([asset, digest, *models[digest]])
        print(f"{asset} -> {name}")
    output.mkdir()
    with (output / "sync.json").open("x", encoding="utf-8") as file:
        json.dump(index, file, allow_nan=False, indent=2)
    print(
        f"{len(index) - 1} IDs, {len(models)} templates indexed in {output}/sync.json"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path, help="new directory in this asset project")
    parser.add_argument("--brc", default="brc", help="trusted BRC executable")
    parser.add_argument("--studs-per-meter", type=float, default=1.0)
    args = parser.parse_args()
    try:
        prepare(args.manifest, args.output, args.brc, args.studs_per_meter)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as err:
        parser.exit(1, f"Sync preparation failed. Discard any partial output. {err}\n")
