"""Blender-only diagnostic. Compare identical source and module pairs at two ray depths."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lighting_noise import verify
from verify_lighting import compare, measure, read_png


def selected_jobs(folder, keys):
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("specify distinct model IDs")
    rows = json.loads((folder / "report.json").read_bytes())["rows"]
    jobs = json.loads((folder / "lights.json").read_bytes())
    selected = {}
    for key in keys:
        if Path(key).name != key or key in ("", ".", ".."):
            raise ValueError("invalid model ID")
        (job,) = [j for j in jobs if j["id"] == key]
        hashes = {k: rows[key][k] for k in ("source_sha256", "module_sha256")}
        selected[key] = job, hashes
    return selected


def main(folder, dest, keys):
    selected = selected_jobs(folder, keys)
    data = {"diagnostic": True, "samples": 256, "max_bounces": [2, 12], "rows": {}}
    dest.mkdir(parents=True)
    for key, (job, hashes) in selected.items():
        verify(job, hashes)
        runs = []
        for depth in data["max_bounces"]:
            work = dest / key / str(depth)
            work.mkdir(parents=True)
            runs.append(
                compare(
                    job,
                    work,
                    transparency=True,
                    samples=data["samples"],
                    diagnostic_bounces=depth,
                )["views"]
            )
            verify(job, hashes)
        views = []
        for i, (a, b) in enumerate(zip(*runs, strict=True)):
            name = f"source-{i // 2 + 1}-{i % 2 + 1}.png"
            iou, color = measure(
                *(
                    read_png(dest / key / str(depth) / name)
                    for depth in data["max_bounces"]
                )
            )
            views.append(
                {
                    **{k: a[k] for k in ("pitch", "yaw", "light_scale")},
                    "source_change": {"color": color, "iou": iou},
                    "module_error": [
                        {k: row[k] for k in ("color", "iou")} for row in (a, b)
                    ],
                }
            )
        data["rows"][key] = {**hashes, "views": views}
        print(
            key,
            "maximum source change",
            max(v["source_change"]["color"] for v in views),
            flush=True,
        )
    (dest / "depth.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    src, out, *ids = sys.argv[sys.argv.index("--") + 1 :]
    main(Path(src).resolve(), Path(out).resolve(), ids)
