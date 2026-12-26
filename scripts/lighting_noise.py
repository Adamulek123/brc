"""Blender diagnostic for a named edge_suite job. Never replaces the 16-sample verdict."""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from production_views import sha
from verify_lighting import ANGLES, POWERS, compare, measure, read_png


def verify(job, expected=None):
    for label in ("source", "module"):
        field = label + "_sha256"
        if expected is not None and job[field] != expected[field]:
            raise ValueError(f"{label} does not match the screened artifact")
        if sha(Path(job[label])) != job[field]:
            raise ValueError(f"{label} bytes changed")


def same_seed_exact(folder, views):
    expected = [(p, y, power) for p, y in ANGLES for power in POWERS]
    if [(v["pitch"], v["yaw"], v["light_scale"]) for v in views] != expected:
        raise ValueError("incomplete same-seed control")
    # Include RGB under zero alpha, which the visible-error metric ignores.
    for i in range(1, len(ANGLES) + 1):
        for j in range(1, len(POWERS) + 1):
            source = read_png(folder / f"source-{i}-{j}.png")
            repeat = read_png(folder / f"module-{i}-{j}.png")
            if not np.array_equal(source, repeat):
                return False
    return True


def source_control(dest):
    """Measure sampling error without any conversion or material changes."""
    pairs = []
    for i, (pitch, yaw) in enumerate(ANGLES, 1):
        for j, power in enumerate(POWERS, 1):
            filename = f"source-{i}-{j}.png"
            low = read_png(dest / "16-module" / filename)
            dense = read_png(dest / "256-module" / filename)
            iou, color = measure(low, dense)
            pairs.append(
                {
                    "pitch": pitch,
                    "yaw": yaw,
                    "light_scale": power,
                    "iou": iou,
                    "color": color,
                }
            )
    return pairs


def main(directory, key, dest, expected=None):
    jobs = json.loads((directory / "lights.json").read_bytes())
    (job,) = [j for j in jobs if j["id"] == key]

    verify(job, expected)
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
            results[label] = rows
            print(label, max(v["color"] for v in rows["views"]), flush=True)
    verify(job, expected)
    report = {
        "id": key,
        "source_sha256": job["source_sha256"],
        "module_sha256": job["module_sha256"],
        "reference_seed": 7,
        "source_16_vs_256": source_control(dest),
        "same_seed_exact": same_seed_exact(
            dest / "16-source-7", results["16-source-7"]["views"]
        ),
        "diagnostic": True,
        "results": results,
    }
    (dest / "noise.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return report


def diagnose_misses(directory, dest, device_override=None):
    """Keep the original screen and diagnostic results in separate fields."""
    data = json.loads((directory / "report.json").read_bytes())
    dest.mkdir(parents=True)
    summary = {"diagnostic": True, "binary_sha256": data["binary_sha256"], "rows": {}}
    if device_override:
        summary["cycles_device_override"] = device_override
    measured = []
    for key, row in data["rows"].items():
        if row["status"] == "passed":
            continue
        if Path(key).name != key or key in ("", ".", ".."):
            raise ValueError("invalid case id")
        # Budget refusals have no module for the lighting diagnostic.
        item = {"screen": row["status"]}
        summary["rows"][key] = item
        if row["status"] == "refused":
            if not row.get("misses") or any(
                field in row for field in ("cycles", "module_sha256", "packet_sha256")
            ):
                raise ValueError(f"inconsistent refusal for {key}")
            continue
        if not row.get("cycles", {}).get("views"):
            raise ValueError(f"missing Cycles evidence for {key}")
        report = main(directory, key, dest / key, row)
        measured.append(report["same_seed_exact"])
        item.update(
            same_seed_exact=report["same_seed_exact"],
            source_16_vs_256=report["source_16_vs_256"],
            source_sha256=report["source_sha256"],
            module_sha256=report["module_sha256"],
            minimum_iou=row["worst_iou"],
            maximum_base_color=max(row["base_color"]["colors"]),
            maximum_screen_lighting=max(v["color"] for v in row["cycles"]["views"]),
            renders={
                label: {
                    "minimum_iou": min(v["iou"] for v in render["views"]),
                    "maximum_color": max(v["color"] for v in render["views"]),
                }
                for label, render in report["results"].items()
            },
        )
    summary["measured"] = len(measured)
    summary["same_seed_exact"] = all(measured) if measured else None
    (dest / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return summary["same_seed_exact"]


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :]
    # Cycles consumes its own device override after the Blender delimiter.
    # Allow an independent CPU control without changing the release renderer.
    cpu = args[3:] == ["--cycles-device", "CPU"]
    directory, key, dest = args[:3] if cpu else args
    if key == "--misses":
        exact = diagnose_misses(
            Path(directory).resolve(), Path(dest).resolve(), "CPU" if cpu else None
        )
    else:
        exact = main(Path(directory).resolve(), key, Path(dest).resolve())[
            "same_seed_exact"
        ]
    if exact is False:
        raise ValueError("Identical seed was not reproducible. See diagnostic results.")
