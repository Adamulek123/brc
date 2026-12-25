"""Make a local client-only place from compiled game modules. No benchmark renderer."""

import argparse
import xml.etree.ElementTree as ET
from pathlib import Path

from runtime_probe import run


def build(dest, modules, relight=False, freeze_static=False, *, phone=None):
    if freeze_static and not relight:
        raise ValueError("Use --freeze-static with --relight")
    root = ET.Element("roblox", version="4")
    if relight:
        from relight import LIGHTING

        root.append(ET.fromstring(LIGHTING))
    storage = ET.SubElement(
        root, "Item", {"class": "ReplicatedStorage", "referent": "Storage"}
    )
    first = ET.SubElement(
        root, "Item", {"class": "ReplicatedFirst", "referent": "First"}
    )
    for i, src in enumerate(modules):
        module = ET.parse(src / "Scene.rbxmx").find("Item")
        if (
            module is None
            or module.get("class") != "ModuleScript"
            or not module.findtext("./Properties/ProtectedString", "").startswith(
                "local runtimeOnly=true"
            )
        ):
            raise ValueError(f"Expected a runtime-only ModuleScript in {src}")
        for j, item in enumerate(module.iter("Item")):
            item.set("referent", f"S{i}_{j}")
        module.find("./Properties/string[@name='Name']").text = src.name
        storage.append(module)
    for parent, kind, label, filename in [
        (
            storage,
            "ModuleScript",
            "Profile",
            "relight_profile.luau" if relight else "client_profile.luau",
        ),
        (first, "LocalScript", "Runner", "client_runner.luau"),
    ]:
        entry = ET.SubElement(parent, "Item", {"class": kind, "referent": label})
        props = ET.SubElement(entry, "Properties")
        ET.SubElement(props, "string", name="Name").text = label
        ET.SubElement(props, "ProtectedString", name="Source").text = Path(
            "scripts", filename
        ).read_text()
        if label == "Runner" and phone is not None:
            if not (relight and freeze_static):
                raise ValueError("The phone probe requires static relighting")
            source = Path("scripts/phone_runner.luau").read_text(encoding="utf-8")
            props.find("ProtectedString").text = (
                'local config = game:GetService("HttpService"):JSONDecode([[' + phone + ']])\n' + source
            )
        if label == "Profile" and freeze_static:
            marker = ET.SubElement(
                entry, "Item", {"class": "BoolValue", "referent": "Mode"}
            )
            fields = ET.SubElement(marker, "Properties")
            ET.SubElement(fields, "string", name="Name").text = "FreezeStatic"
            ET.SubElement(fields, "bool", name="Value").text = "true"
    dest.mkdir()
    ET.ElementTree(root).write(dest / "ClientProbe.rbxlx", encoding="utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("dest", type=run)
    p.add_argument("modules", type=run, nargs="+")
    p.add_argument("--relight", action="store_true")
    p.add_argument("--freeze-static", action="store_true")
    args = p.parse_args()
    build(args.dest, args.modules, args.relight, args.freeze_static)
