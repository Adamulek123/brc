"""Check saved Studio Play records separately from visual comparisons."""

import argparse
import hashlib
import json
import math
import xml.etree.ElementTree as ET

from runtime_probe import run


def probe_keys(data):
    """The runner records scene names. Bind them to the saved probe's packets."""
    (storage,) = ET.fromstring(data).findall("./Item[@class='ReplicatedStorage']")
    keys = {}
    name = "Properties/string[@name='Name']"
    value = "Properties/string[@name='Value']"
    for module in storage.findall("./Item[@class='ModuleScript']"):
        scene = module.findtext(name)
        if scene == "Profile":
            continue
        if scene in keys:
            raise ValueError(f"duplicate probe scene {scene}")
        (packet,) = module.findall("./Item[@class='StringValue']")
        digest = hashlib.sha256(packet.findtext(value).encode())
        chunks = packet.findall("./Item[@class='StringValue']")
        for i, part in enumerate(sorted(chunks, key=lambda p: int(p.findtext(name))), 1):
            if part.findtext(name) != str(i):
                raise ValueError(f"invalid packet chunks for {scene}")
            digest.update(part.findtext(value).encode())
        keys[scene] = packet.findtext(name)
        if keys[scene] != "model/1-" + digest.hexdigest():
            raise ValueError(f"changed probe packet for {scene}")
    return keys


def score(client, source, presets):
    folder = run(client)
    plan = json.loads((run(source) / "relight.json").read_bytes())
    jobs = {}
    for job in plan["jobs"]:
        module = job["module"]
        if not isinstance(module, str) or not module.strip():
            raise ValueError("empty module name")
        scene = source + "-" + module
        if scene in jobs:
            raise ValueError("duplicate module name")
        jobs[scene] = job
    if not jobs:
        raise ValueError("empty relight plan")
    place = (folder / "ClientProbe.rbxlx").read_bytes()
    place_sha256 = hashlib.sha256(place).hexdigest()
    if probe_keys(place) != {k: v["key"] for k, v in jobs.items()}:
        raise ValueError("client probe does not match relight plan")
    if not presets or len(set(presets)) != len(presets):
        raise ValueError("use distinct presets")
    report = {
        "backend": "Studio Play (desktop hardware)",
        "place_sha256": place_sha256,
        "presets": {},
        "failures": [],
    }
    for preset in presets:
        if not preset.replace("_", "").isalnum():
            raise ValueError("bad preset")
        capture = json.loads((folder / (preset + ".json")).read_bytes())
        if not (
            isinstance(capture, dict)
            and capture.get("preset") == preset
            and capture.get("place_sha256") == place_sha256
            and isinstance(capture.get("trials"), list)
        ):
            raise ValueError("wrong preset or probe, rebuild and recapture with the current recorder")
        rows = capture["trials"]
        if len(rows) != len(jobs) or {row["scene"] for row in rows} != set(jobs):
            raise ValueError("missing or duplicate client records")
        summary = {}
        for row in rows:
            key = row["scene"]
            job = jobs[key]
            if row["ok"] is False:
                report["failures"].append([preset, key, str(row["result"])])
                continue
            r = row["result"]
            if not (
                row["ok"] is True
                and r["studio"] is True
                and r["running"] is True
                and type(r["touch"]) is bool
                and type(r["samples"]) is int
                and r["samples"] == 120
                and isinstance(r["viewport"], list)
                and len(r["viewport"]) == 2
                and all(type(x) is int and x >= 128 for x in r["viewport"])
                and all(type(r[k]) is int for k in ("lamps", "shadows"))
            ):
                raise ValueError("incomplete Studio Play probe")
            if not (
                type(r["freezeStatic"]) is bool
                and type(r["meshes"]) is int
                and r["meshes"] > 0
                and type(r["opaqueMeshes"]) is int
                and 0 <= r["opaqueMeshes"] <= r["meshes"]
                and (not r["freezeStatic"] or r["opaqueMeshes"] == r["meshes"])
            ):
                raise ValueError("invalid mounted geometry")
            frame = r["frameMs"]["p95"]
            step = r["stepMs"]["p95"]
            values = (frame, step, r["loadMs"], r["repeatLoadMs"])
            if not all(
                type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values
            ) or frame == 0:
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
                "key": job["key"],
                "freezeStatic": r["freezeStatic"],
                "meshes": r["meshes"],
                "opaqueMeshes": r["opaqueMeshes"],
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
