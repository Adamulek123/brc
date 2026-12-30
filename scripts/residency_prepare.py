"""Prepare pinned local payloads and an inert Edit-mode place for the residency test."""

import argparse
import hashlib
import json
import re
import subprocess
import xml.etree.ElementTree as ET

from production_polyhaven import ROOT, verify
from residency_glb import embed
from runtime_probe import load_module

QUALITY = "6ecb26a96015505abcb1648314663a20f25cc33e"
ASSETS = {
    "Vase": "antique_ceramic_vase_01",
    "Stove": "barrel_stove",
    "Cat": "concrete_cat_statue",
}
PROFILES = {
    "Low": "compact",
    "Medium": "tight",
    "High": "standard",
    "Runtime": "standard",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def module(parent, name, source):
    item = ET.SubElement(parent, "Item", {"class": "ModuleScript", "referent": name})
    props = ET.SubElement(item, "Properties")
    ET.SubElement(props, "string", name="Name").text = name
    ET.SubElement(props, "ProtectedString", name="Source").text = source


def prepare(run, fetch):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", run):
        raise ValueError("Invalid run name")
    dest = ROOT / "runs" / run
    dest.mkdir(parents=True)
    exe = ROOT / "target/release/brc"
    if exe.with_suffix(".exe").exists():
        exe = exe.with_suffix(".exe")
    quality = subprocess.check_output(
        ["git", "show", QUALITY + ":studio/Quality.luau"], cwd=ROOT
    )
    pins = json.loads((ROOT / "assets/production/unseen.json").read_bytes())["models"]
    report = {
        "quality": QUALITY,
        "controller": digest(quality),
        "binary": digest(exe.read_bytes()),
        "head": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "inputs": {},
    }

    def brc(label, *args):
        command = [exe, *args, "--json"]
        proc = subprocess.run(command, cwd=dest, capture_output=True, check=False)
        (dest / (label + ".json")).write_bytes(proc.stdout)
        if proc.stderr:
            (dest / (label + ".log")).write_bytes(proc.stderr)
        proc.check_returncode()
        return json.loads(proc.stdout)["result"]

    brc("profiles", "init")
    root = ET.Element("roblox", version="4")
    storage = ET.SubElement(
        root, "Item", {"class": "ReplicatedStorage", "referent": "Storage"}
    )
    catalog = ["local catalog = {"]
    for key, asset in ASSETS.items():
        pin = next(m for m in pins if m["asset"] == asset)
        verify(pin, fetch)
        source = ROOT / pin["path"]
        embed(storage, key + "Original", source.read_bytes(), pin["triangles"])
        report["inputs"][key + "Original"] = {
            "sha256": pin["sha256"],
            "triangles": pin["triangles"],
        }
        catalog.append(key + " = {")
        for tier, profile in PROFILES.items():
            name = key + tier
            kind = "module" if tier == "Runtime" else "glb"
            fit = brc(name, "optimize", source, "--profile", profile, "--format", kind)
            selected = fit["selected"]
            if fit["gate_passed"] is not True or selected["actual"]["mesh_parts"] != 1:
                raise ValueError(name)
            path = dest / selected[kind]
            data = path.read_bytes()
            check = [] if kind == "module" else ["--sha256", selected["glb_sha256"]]
            result = brc(name + "-verify", "verify", path, *check)
            if result["gate_passed"] is not True:
                raise ValueError(name)
            if kind == "module":
                if result["module_sha256"] != digest(data) or result[
                    "mesh_parts_by_lod"
                ] != [1]:
                    raise ValueError(name)
                storage.append(load_module(path.parent, name, name))
            else:
                if (
                    digest(data) != selected["glb_sha256"]
                    or result["triangles"] != selected["actual"]["triangles"]
                ):
                    raise ValueError(name)
                embed(storage, name, data, result["triangles"])
                catalog.append(f'{tier} = "{name}",')
            report["inputs"][name] = {"sha256": digest(data), **selected["actual"]}
            print(name, selected["actual"], flush=True)
        catalog.append("},")
    module(storage, "Quality", "\n".join([*catalog, "}", quality.decode()]))
    module(storage, "BuildMesh", (ROOT / "scripts/residency_mesh.luau").read_text())
    report["token"] = digest(ET.tostring(root))
    module(storage, "ResidencyInput", f'return "{report["token"]}"')
    ET.ElementTree(root).write(dest / "Benchmark.rbxlx", encoding="utf-8")
    report["place"] = digest((dest / "Benchmark.rbxlx").read_bytes())
    (dest / "inputs.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("--fetch", action="store_true")
    prepare(**vars(parser.parse_args()))
