"""Blender diagnostic for a named edge_suite job. Never replaces the 16-sample verdict."""

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_lighting import compare


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main(directory, key, dest):
    jobs = json.loads((directory / "lights.json").read_bytes())
    (job,) = [j for j in jobs if j["id"] == key]

    def check():
        for label in ("source", "module"):
            if digest(job[label]) != job[label + "_sha256"]:
                raise ValueError(f"{label} bytes changed")

    check()
    dest.mkdir(parents=True)
    results = {}
    for samples in (16, 256):
        for seed in (7, 13, 29, 53, None) if samples == 16 else (13, None):
            label = f"{samples}-" + ("module" if seed is None else f"source-{seed}")
            folder = dest / label
            folder.mkdir()
            rows = compare(
                job, folder, transparency=True, samples=samples, source_repeat_seed=seed
            )
            if (
                samples == 16
                and seed == 7
                and any(r["color"] != 0 or r["iou"] != 1 for r in rows["views"])
            ):
                raise ValueError("Identical seed was not reproducible")
            results[label] = rows
            print(label, max(v["color"] for v in rows["views"]), flush=True)
    check()
    report = {
        "id": key,
        "source_sha256": job["source_sha256"],
        "module_sha256": job["module_sha256"],
        "reference_seed": 7,
        "diagnostic": True,
        "results": results,
    }
    (dest / "noise.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    directory, key, dest = sys.argv[sys.argv.index("--") + 1 :]
    main(Path(directory).resolve(), key, Path(dest).resolve())
