"""Check saved Studio Play records separately from visual comparisons."""

import argparse
import json
import math

from runtime_probe import run


def score(client, source, presets):
    folder = run(client)
    plan = json.loads((run(source) / "relight.json").read_bytes())
    jobs = {source + "-" + job["module"]: job for job in plan["jobs"]}
    if not presets or len(set(presets)) != len(presets):
        raise ValueError("use distinct presets")
    report = {
        "backend": "Studio Play (desktop hardware)",
        "presets": {},
        "failures": [],
    }
    for preset in presets:
        if not preset.replace("_", "").isalnum():
            raise ValueError("bad preset")
        rows = json.loads((folder / (preset + ".json")).read_bytes())
        if len(rows) != len(jobs) or {row["scene"] for row in rows} != set(jobs):
            raise ValueError("missing or duplicate client records")
        summary = {}
        for row in rows:
            key = row["scene"]
            job = jobs[key]
            if not row["ok"]:
                report["failures"].append([preset, key, str(row["result"])])
                continue
            r = row["result"]
            if not (
                r["studio"]
                and r["running"]
                and r["samples"] == 120
                and min(r["viewport"]) >= 128
            ):
                raise ValueError("incomplete Studio Play probe")
            frame = r["frameMs"]["p95"]
            step = r["stepMs"]["p95"]
            values = (frame, step, r["loadMs"], r["repeatLoadMs"])
            if frame <= 0 or any(not math.isfinite(v) or v < 0 for v in values):
                raise ValueError("invalid timing")
            if frame > 1000 / 30 or step > 1000 / 60:
                report["failures"].append([preset, key, "frame budget"])
            if r["lamps"] != (3 if job["rig"] else 0) or r["shadows"] != (
                3 if job["rig"] and job["tier"] == "desktop" else 0
            ):
                report["failures"].append([preset, key, "light policy"])
            if (
                preset
                in {"samsung_galaxy_a06", "iphone_17_pro", "amazon_fire_hd10_2023"}
                and not r["touch"]
            ):
                report["failures"].append([preset, key, "missing touch"])
            summary[job["module"]] = {
                "viewport": r["viewport"],
                "frame_p95_ms": frame,
                "step_p95_ms": step,
                "mount_ms": r["loadMs"],
                "second_mount_ms": r["repeatLoadMs"],
            }
        report["presets"][preset] = summary
    report["gate_passed"] = not report["failures"]
    (folder / "client-scores.json").write_text(json.dumps(report, indent=2))
    print(sum(map(len, report["presets"].values())), "records", report["failures"])
    return report["gate_passed"]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("client")
    p.add_argument("source")
    p.add_argument("presets", nargs="*")
    a = p.parse_args()
    if not score(
        a.client,
        a.source,
        a.presets
        or ["samsung_galaxy_a06", "iphone_17_pro", "amazon_fire_hd10_2023", "default"],
    ):
        raise SystemExit(1)
