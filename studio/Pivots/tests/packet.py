"""Wrap the tested local plugin modules and recorded fixture in an inert Edit place."""

import argparse
import hashlib
from pathlib import Path
import xml.etree.ElementTree as ET


HERE = Path(__file__).resolve().parent


def item(parent, kind, name, value=None):
    child = ET.SubElement(parent, "Item", {"class": kind, "referent": name})
    props = ET.SubElement(child, "Properties")
    ET.SubElement(props, "string", name="Name").text = name
    if kind == "ModuleScript":
        ET.SubElement(props, "ProtectedString", name="Source").text = value
    elif kind == "StringValue":
        ET.SubElement(props, "string", name="Value").text = value
    return child


def packet(plugin, out):
    root = ET.Element("roblox", version="4")
    storage = item(root, "ReplicatedStorage", "ReplicatedStorage")
    test = item(storage, "ModuleScript", "PivotTest", (HERE / "integration.luau").read_text("utf-8"))
    modules = ET.parse(plugin).findall("./Item/Item[@class='ModuleScript']")
    names = set()
    for module in modules:
        name = module.findtext("./Properties/string[@name='Name']")
        if name not in {"Hierarchy", "Pivots"} or name in names:
            raise ValueError("unexpected plugin module")
        source = module.findtext("./Properties/*[@name='Source']")
        if source != (HERE.parent / f"{name}.luau").read_text("utf-8"):
            raise ValueError(f"rebuild stale {name}")
        names.add(name)
        test.append(module)
    if len(names) != 2:
        raise ValueError("expected both plugin modules")
    glb = (HERE / "Door_3814cd2cf32d.glb").read_bytes()
    if hashlib.sha256(glb).hexdigest() != "26130e31081de39794dab287efda4d6956b34cb0a27e15dd599def1f16b4aac5":
        raise ValueError("unexpected fixture")
    item(test, "StringValue", "GLB", glb.hex())
    item(test, "StringValue", "Capture", (HERE / "capture.json").read_text("utf-8"))
    out.mkdir(parents=True)
    path = out / "Benchmark.rbxlx"
    ET.ElementTree(root).write(path, encoding="utf-8")
    print(path, hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    packet(args.plugin, args.out)
