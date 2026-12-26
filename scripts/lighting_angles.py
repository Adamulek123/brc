"""Additional oblique viewpoints for comparing two independently built static fits."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_lighting as lighting
from lighting_depth import selected_jobs, verify

# Separate from the release screen. Include reverse and near-profile views.
ANGLES = ((-32, 185), (15, 305), (47, 42))


def run(before, after, dest, keys):
    screens = {"before": selected_jobs(before, keys), "after": selected_jobs(after, keys)}
    dest.mkdir(parents=True)
    data = {"diagnostic": True, "samples": 64, "rows": {}}
    for key in keys:
        pair = {}
        for label, selected in screens.items():
            job, hashes = selected[key]
            verify(job, hashes)
            if label == "before":
                pair["source_sha256"] = job["source_sha256"]
            elif job["source_sha256"] != pair["source_sha256"]:
                raise ValueError("inputs changed between fits")
            path = dest / key / label
            path.mkdir(parents=True)
            result = lighting.compare(
                job, path, transparency=True, samples=data["samples"], angles=ANGLES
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
    run(Path(before), Path(after), Path(dest), keys)
