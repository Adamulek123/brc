"""Additional oblique viewpoints for comparing two independently built static fits."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_lighting as lighting
from lighting_depth import verify

# Separate from the release screen. Include reverse and near-profile views.
ANGLES = ((-32, 185), (15, 305), (47, 42))


def run(before, after, dest, keys):
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("specify distinct model IDs")
    dest.mkdir(parents=True)
    data = {"diagnostic": True, "samples": 64, "rows": {}}
    for key in keys:
        if Path(key).name != key or key in ("", ".", ".."):
            raise ValueError("invalid model ID")
        pair = {}
        for label, src in (("before", before), ("after", after)):
            jobs = json.loads((src / "lights.json").read_bytes())
            (job,) = [j for j in jobs if j["id"] == key]
            screened = json.loads((src / "report.json").read_bytes())["rows"][key]
            hashes = {
                field: screened[field] for field in ("source_sha256", "module_sha256")
            }
            verify(job, hashes)
            if label == "before":
                pair["source_sha256"] = job["source_sha256"]
            elif job["source_sha256"] != pair["source_sha256"]:
                raise ValueError("inputs changed between fits")
            path = dest / key / label
            path.mkdir(parents=True)
            result = lighting.compare(
                job, path, transparency=True, samples=data["samples"]
            )
            verify(job, hashes)
            pair[label] = {
                "module_sha256": hashes["module_sha256"],
                "views": result["views"],
            }
        data["rows"][key] = pair
        (dest / "angles.json").write_text(
            json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    before, after, dest, *keys = sys.argv[sys.argv.index("--") + 1 :]
    # This process runs only the supplemental diagnostic.
    lighting.ANGLES = ANGLES
    run(Path(before), Path(after), Path(dest), keys)
