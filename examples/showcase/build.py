"""Build Beacon Reach from scratch. No Studio, importer, server or downloads."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# These materials are solid swatches. Leave room for one 64px atlas, a
# 32px pier atlas and the constant maps while all three modules are live.
TOWER_MAP_BYTES = 64 * 64 * 4 + 12
MOTION_LIMITS = dict(triangles=1200, mesh_parts=8, texture_rgba_bytes=32 * 32 * 4 + 12, packet_bytes=200000)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def command(directory, label, *args):
    """Keep raw failures and successful evidence, including stderr, for each operation."""
    print(f"{directory.name} > {label}", file=sys.stderr, flush=True)
    with (directory / f"{label}.log").open("xb") as log:
        proc = subprocess.run(args, cwd=directory, stdout=subprocess.PIPE, stderr=log)
    reply = directory / f"{label}.json"
    with reply.open("xb") as file:
        file.write(proc.stdout)
    require(proc.returncode == 0, f"{label} exited {proc.returncode}. Inspect {reply} and its log")
    envelope = json.loads(proc.stdout)
    require(envelope["exit"] == 0, f"Invalid status in {reply}")
    return envelope["result"]


def verified_module(data, check, manifest, source, limits):
    require(check["gate_passed"] and check["packet_valid"] and check["kind"] == "scene",
            "Expected a verified BRC scene")
    require(digest(data) == check["module_sha256"], "Module changed after verification")
    require(digest(source.read_bytes()) == manifest["source_sha256"], "Source changed")
    require(manifest["studio_key"] == "model/1-" + check["packet_sha256"], "Swapped module")
    costs = dict(triangles=check["triangles"][0], mesh_parts=check["mesh_parts_by_lod"][0],
                 texture_rgba_bytes=check["texture_rgba_bytes"], packet_bytes=check["packet_bytes"])
    require(all(0 < value <= limits[key] for key, value in costs.items()), "Over budget")
    item, = ET.fromstring(data).findall("Item")
    block, = item.findall("Item")
    payload = "".join(chunk.findtext("Properties/string[@name='Value']")
                      for chunk in [block, *block.findall("Item")])
    require(digest(payload.encode()) == check["packet_sha256"], "Packet differs from verified data")
    packet = json.loads(payload)
    return item, packet, costs


def check_fit(fit):
    selected = fit["selected"]
    angles = selected["multi_angle"]
    require(fit["gate_passed"] is True and selected["visual_passed"] is True
            and angles["passed"] and len(angles["views"]) == 5
            and all(view["passed"] for view in angles["views"]), "Missing or failed fit gate")


def build_static(exe, directory, name, target):
    source = directory / "Beacon.glb"
    fit = command(directory, name, exe, "optimize", source.name, "--target", target,
                  "--format", "module", "--multi-angle", "--out", name, "--json")
    check_fit(fit)
    delivery = fit["delivery"]
    sku = delivery["sources"][source.name]
    file = delivery["items"][sku]
    args = ["--against", "../original/Mobile/handoff.json"] if name == "Revised" else []
    audit = command(directory, name + "-handoff", exe, "handoff", delivery["manifest"], *args, "--json")
    require(audit["gate_passed"] and audit["verdicts"] == {sku: "ok"}, "Invalid delivery")
    if args:
        require(audit["manifest_changes"]["changed"] == [sku], "Expected one changed Beacon")
    check = command(directory, name + "-verify", exe, "verify", file["path"],
                    "--sha256", file["sha256"], "--json")
    chosen = fit["selected"]
    manifest = json.loads((directory / chosen["evidence"] / "manifest.json").read_bytes())
    item, packet, costs = verified_module((directory / file["path"]).read_bytes(), check,
                                          manifest, source, fit["limits"])
    require(costs == chosen["actual"] and check["frames"] == 1, "Fit differs from delivery")
    require((directory / fit["asset_report"]).is_file(), "Missing comparison report")
    if name == "Dense":
        require(costs["triangles"] == chosen["source_triangles"], "Dense reference was reduced")
    else:
        require(costs["triangles"] < chosen["source_triangles"], "No reduction")
        # Also compare the decoded module independently using Blender's GLB importer.
        review = command(directory, "compare", sys.executable, "-B", ROOT / "scripts/compare_glb.py",
                         source.name, file["path"], "review")
        require(review["gate_passed"] and review["geometry"]["module_sha256"] == check["module_sha256"]
                and review["geometry"]["source_sha256"] == manifest["source_sha256"], "Invalid review")
    return item, summary(packet, costs, check, manifest, fit["limits"]) | {
        "report": (Path(directory.name) / fit["asset_report"]).as_posix(),
        "policy": fit["policy"]["sha256"],
    }


def check_motion(name, packet, check):
    if name == "Signal":
        pins = {index: weight for part in packet["parts"] for index, weight in part.get("cloth", [])}
        require(check["sample_frames"] == [1] and len(pins) == 153
                and sum(value == 1 for value in pins.values()) == 9
                and sum(value == 0 for value in pins.values()) == 144, "Missing mast pins or sheet")
    else:
        require(check["mesh_parts_by_lod"] == [1] and check["triangles"] == [24]
                and check["sample_frames"] == list(range(1, 50, 3)) and check["duration_seconds"] == 2
                and check["sampled_poses"]["changed_intervals"] == 16, "Missing wing animation")


def build_motion(exe, directory, name):
    source = directory / f"{name}.blend"
    timing = command(directory, name + "-timeline", exe, "timeline", source.name, "--json")
    end = 1 if name == "Signal" else 49
    require(timing["fps"] == 24 and timing["frame_start"] == 1 and timing["frame_end"] == end,
            "Unexpected animation timing")
    frames = f"1:{end}:{1 if name == 'Signal' else 3}"
    result = command(directory, name, exe, "--input", source.name, "--name", name,
                     "--frames", frames, "--budget", "1200", "--atlas-size", "32", "--lods", "1",
                     "--json")
    check = command(directory, name + "-verify", exe, "verify", result["game_module"], "--json")
    item, packet, costs = verified_module((directory / result["game_module"]).read_bytes(),
                                          check, result, source, MOTION_LIMITS)
    check_motion(name, packet, check)
    return item, summary(packet, costs, check, result, MOTION_LIMITS)


def summary(packet, costs, check, manifest, limits):
    return dict(costs=costs, limits=limits, source_sha256=manifest["source_sha256"],
                module_sha256=check["module_sha256"], packet_sha256=check["packet_sha256"],
                issues=sorted({issue["code"] for issue in manifest["issues"]}),
                center=packet["center"], scale=packet["scale"])


def instance(root, kind, name, script=None):
    item = ET.SubElement(root, "Item", {"class": kind})
    props = ET.SubElement(item, "Properties")
    ET.SubElement(props, "string", name="Name").text = name
    if script is not None:
        ET.SubElement(props, "ProtectedString", name="Source").text = script
    return item


def place(modules, stats):
    root = ET.Element("roblox", version="4")
    players = instance(root, "Players", "Players")
    ET.SubElement(players.find("Properties"), "bool", name="CharacterAutoLoads").text = "false"
    instance(root, "Lighting", "Lighting")
    storage = instance(root, "ReplicatedStorage", "ReplicatedStorage")
    for name, module in modules.items():
        module.find("Properties/string[@name='Name']").text = name
        storage.append(module)
    audit = (ROOT / "studio/Audit/Audit.luau").read_text(encoding="utf-8")
    instance(storage, "ModuleScript", "Audit", audit)
    info = instance(storage, "StringValue", "Measurements")
    measurements = {name: {key: data[key] for key in ("costs", "center", "scale")}
                    for name, data in stats.items()}
    ET.SubElement(info.find("Properties"), "string", name="Value").text = json.dumps(measurements)
    first = instance(root, "ReplicatedFirst", "ReplicatedFirst")
    client = (HERE / "Showcase.client.luau").read_text(encoding="utf-8")
    instance(first, "LocalScript", "BeaconReach", client)
    for index, item in enumerate(root.iter("Item")):
        item.set("referent", f"RBX{index + 1}")
    return ET.tostring(root, encoding="utf-8")


def build(exe, blender, out, paint):
    out.mkdir(parents=True)
    os.environ.update(BLENDER=blender, TEMP=str(out), TMP=str(out), TMPDIR=str(out))
    with (out / "author.log").open("xb") as log:
        subprocess.run([blender, "-b", "--factory-startup", "--disable-autoexec", "-t", "2",
                        "--python-exit-code", "1", "--python", HERE / "author.py", "--", out, paint],
                       cwd=out, check=True, stdout=log, stderr=subprocess.STDOUT)
    original, update = out / "original", out / "update"
    policy = command(original, "init", exe, "init", "--json")["policy"]
    for profile in ("hero", "standard"):
        limits = policy["profiles"][profile]
        limits["texture_bytes"] = min(limits["texture_bytes"], TOWER_MAP_BYTES)
    (original / "brc.json").write_text(json.dumps(policy, indent=2), encoding="utf-8")
    shutil.copyfile(original / "brc.json", update / "brc.json")
    scenes = {
        "Dense": build_static(exe, original, "Dense", "roblox-hero"),
        "Mobile": build_static(exe, original, "Mobile", "roblox-mobile"),
        "Revised": build_static(exe, update, "Revised", "roblox-mobile"),
        "Signal": build_motion(exe, out, "Signal"),
        "Flock": build_motion(exe, out, "Flock"),
    }
    stats = {name: info for name, (_, info) in scenes.items()}
    dense, mobile, revised = (stats[key] for key in ("Dense", "Mobile", "Revised"))
    require(dense["source_sha256"] == mobile["source_sha256"] != revised["source_sha256"]
            and dense["policy"] == mobile["policy"] == revised["policy"], "Inconsistent comparison")
    xml = place({name: item for name, (item, _) in scenes.items()}, stats)
    result = dict(place="BeaconReach.rbxlx", sha256=digest(xml), paint=paint, scenes=stats)
    with (out / result["place"]).open("xb") as file:
        file.write(xml)
    with (out / "result.json").open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for both revisions and evidence")
    parser.add_argument("--brc", default="brc")
    parser.add_argument("--blender", default=os.environ.get("BLENDER") or "blender")
    parser.add_argument("--paint", choices=["lagoon", "indigo"], default="lagoon")
    args = parser.parse_args()
    tools = [shutil.which(path) for path in (args.brc, args.blender)]
    if not all(tools):
        parser.error("Pass --brc and --blender pointing to a BRC build and Blender 4.5")
    build(*(str(Path(path).resolve()) for path in tools), args.output.absolute(), args.paint)
