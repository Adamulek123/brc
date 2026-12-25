"""Make a local client-only place from compiled game modules. No benchmark renderer."""

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from runtime_probe import load_module, run


def build(dest, modules, relight=False, freeze_static=False, *, phone=None):
    if freeze_static and not relight:
        raise ValueError("Use --freeze-static with --relight")
    if phone is not None and not (relight and freeze_static):
        raise ValueError("The phone probe requires static relighting")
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
        storage.append(load_module(src, src.name, f"S{i}_"))
    runner = "phone_runner.luau" if phone is not None else "client_runner.luau"
    for parent, kind, label, filename in [
        (
            storage,
            "ModuleScript",
            "Profile",
            "relight_profile.luau" if relight else "client_profile.luau",
        ),
        (first, "LocalScript", "Runner", runner),
    ]:
        entry = ET.SubElement(parent, "Item", {"class": kind, "referent": label})
        props = ET.SubElement(entry, "Properties")
        ET.SubElement(props, "string", name="Name").text = label
        source = Path("scripts", filename).read_text(encoding="utf-8")
        if label == "Runner" and phone is not None:
            source = (
                'local config = game:GetService("HttpService"):JSONDecode([[' + phone + ']])\n' + source
            )
        ET.SubElement(props, "ProtectedString", name="Source").text = source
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
    if args.relight:
        # Other callers of build() have their own capture protocols.
        from mobile_suite import sha

        probe = {
            "capture_format": "relight-v1",
            "place_sha256": sha(args.dest / "ClientProbe.rbxlx"),
        }
        (args.dest / "probe.json").write_text(json.dumps(probe) + "\n", encoding="utf-8")
