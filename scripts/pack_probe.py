"""Prepare the pinned forest scene as an inert, unpublished Studio Play fixture."""

import argparse
import hashlib
import json
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from mobile_assets import ASSETS, MANIFEST, ROOT, verify_family
from runtime_probe import run


def prepare(exe, destination):
    if destination.exists() or not destination.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("use a fresh local run")
    family = "mini-forest"
    catalog = json.loads(MANIFEST.read_bytes())
    models = [row for row in catalog["models"] if row["family"] == family]
    verify_family(family, catalog["sources"][family], models, False)
    paths = {
        Path(row["path"]).stem: str(ASSETS / family / Path(row["path"]).name)
        for row in models
    }
    job = {
        "assets": [
            {"input": paths["tree"], "placements": [[-3, 0, 0], [3, 0, 0, 60]]},
            {"input": paths["rocks-high"]},
            {"input": paths["tent"], "placements": [[0, 0, -4]]},
        ],
        "triangles": 12000,
        "parts": 64,
        "texture_bytes": 3000000,
        "packet_bytes": 8000000,
        "lod_distance": 30,
        "collision_boxes": True,
    }
    scratch = ROOT / ".local" / "pack28"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as work:

        def invoke(*args):
            data = subprocess.run(
                [exe, *args, "--json"],
                cwd=work,
                capture_output=True,
                check=False,
                timeout=120,
            )
            if data.returncode:
                raise RuntimeError(
                    (data.stdout + data.stderr).decode(errors="replace")[:2000]
                )
            return json.loads(data.stdout)["result"]

        (Path(work) / "pack.json").write_text(json.dumps(job), encoding="utf-8")
        selected = invoke("pack", "pack.json")["selected"]
        checked = invoke("verify", selected["module"])
        if checked["kind"] != "pack" or any(
            checked[key] != value for key, value in selected["statistics"].items()
        ):
            raise ValueError("pack verification mismatch")
        module = ET.parse(Path(work) / selected["module"]).find("Item")
    if module.get("class") != "ModuleScript":
        raise ValueError("expected an inert module")
    module.find("./Properties/string[@name='Name']").text = "PackSmoke"
    place = ET.Element("roblox", version="4")
    storage = ET.SubElement(
        place, "Item", {"class": "ReplicatedStorage", "referent": "Storage"}
    )
    storage.append(module)
    path = destination / "ClientProbe.rbxlx"
    destination.mkdir(parents=True)
    ET.ElementTree(place).write(path, encoding="utf-8")
    print(
        json.dumps(
            {
                "place": str(path),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "expected": selected["statistics"],
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("run", type=run)
    args = parser.parse_args()
    prepare(args.executable.resolve(strict=True), ROOT / args.run)
