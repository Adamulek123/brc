"""Build a disposable local Studio harness from three compiler outputs."""

import argparse
import json
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path


def run(name):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise ValueError("Invalid run name")
    return Path("runs") / name


def assemble(preview, cloth, rig, dest, contacts=False, extras=()):
    sources = (
        [(preview, "FoldProbe"), (cloth, "SphereProbe"), (rig, "BoxProbe")]
        if contacts
        else [(cloth, "ClothProbe"), (rig, "SkinProbe")]
    )
    assemble_modules(preview, dest, [*sources, *extras])


def load_module(source, label, prefix):
    module = ET.parse(source / "Scene.rbxmx").find("Item")
    if (
        module is None
        or module.get("class") != "ModuleScript"
        or not module.findtext("./Properties/ProtectedString", "").startswith(
            "local runtimeOnly=true"
        )
    ):
        raise ValueError(f"Expected a runtime-only ModuleScript in {source}")
    module.find("./Properties/string[@name='Name']").text = label
    for index, item in enumerate(module.iter("Item")):
        item.set("referent", prefix + str(index))
    return module


def assemble_modules(preview, dest, sources):
    dest.mkdir()
    # Only insert the emitted runtime modules. Never copy a place into a game.
    # Preserve the compiler's CDATA bytes for managed renderer verification.
    place = (preview / "Benchmark.rbxlx").read_bytes()
    suffix = b"</Item></roblox>"
    if not place.endswith(suffix):
        raise ValueError("Invalid benchmark place suffix")
    modules = [
        ET.tostring(load_module(source, label, label), encoding="utf-8")
        for source, label in sources
    ]
    (dest / "Benchmark.rbxlx").write_bytes(
        place[: -len(suffix)] + b"".join(modules) + suffix
    )
    (dest / "model").mkdir()
    for filename in ["manifest.json", "scores.json", "model/1.json"]:
        shutil.copyfile(preview / filename, dest / filename)
    report = json.loads((dest / "manifest.json").read_text())
    report["game_module"] = str(preview / "Scene.rbxmx")
    if not report["studio_key"].startswith("model/1-"):
        raise ValueError("Unexpected Studio key")
    report.update(
        evidence=str(dest),
        runtime_sources=list(
            dict.fromkeys([str(preview), *(str(src) for src, _ in sources)])
        ),
    )
    (dest / "manifest.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--contacts", action="store_true")
    for name in ["preview", "cloth", "rig", "dest"]:
        parser.add_argument(name, type=run)
    assemble(**vars(parser.parse_args()))
