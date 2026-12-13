"""Exercise direct import, sampled deformation, LODs, material maps, repro and diagnostics."""

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image
from test_worker import ask


def verify(result):
    root = Path(result["evidence"])
    data = (root / "model/1.json").read_bytes()
    assert result["studio_key"] == "model/1-" + hashlib.sha256(data).hexdigest()
    packet = json.loads(data)
    assert packet["version"] == 1 and packet["parts"]
    place = ET.parse(root / "Benchmark.rbxlx")
    chunks = [v.text for v in place.iter("string") if v.get("name") == "Value"]
    assert "".join(chunks).encode() == data
    for part in packet["parts"]:
        for level in part["levels"]:
            assert len(level) % 3 == 0 and 0 <= min(level) <= max(level) < len(
                part["uv"]
            )
        assert len(part["keys"]) == len(packet["times"])
        assert all(
            len(base64.b64decode(v)) == 12 * len(part["uv"]) for v in part["poses"]
        )
    for name, tex in packet["maps"].items():
        assert len(base64.b64decode(tex["rgba"])) == 4 * tex["size"] ** 2
        assert (root / "model" / f"{name}.png").is_file()
    return root, packet


def check(worker, dest):
    prefix = "probe-" + uuid.uuid4().hex[:8]
    req = {
        "input": str(dest / "motion.blend"),
        "frames": "1:24:2",
        "name": prefix,
        "atlas_size": 256,
        "budget": 1000,
    }
    ask(worker, dict(req, frames="0:900", name=prefix + "-invalid"), 2)
    result = ask(worker, req)
    root, packet = verify(result)
    assert any(v["code"] == "cycles_bake" for v in result["issues"])
    assert len(set(result["particles"])) > 5
    assert (
        len(result["frames"]) == 12
        and result["triangles"][-1] < result["source_triangles"]
    )
    silk = next(p for p in packet["parts"] if "Silk" in p["name"])
    assert len(silk["poses"]) > 6 and "]]>" in silk["name"]
    assert any(len(p["poses"]) == 1 for p in packet["parts"])
    assert (root / "model/1.png").read_bytes() != (root / "model/12.png").read_bytes()
    assert Image.open(root / "model/ColorMap.png").getextrema()[3][0] < 160
    assert Image.open(root / "model/MetalnessMap.png").getextrema()[0][1] > 170
    assert Image.open(root / "model/RoughnessMap.png").getextrema()[0][0] < 60
    assert len(Image.open(root / "model/ColorMap.png").getcolors(65536)) >= 4
    request = {"input": str(root / "stage/scene.brcstage"), "budget": 1000}
    good = ask(
        worker,
        dict(request, name=prefix + "-equal", reference=str(root / "model/unlit.png")),
    )
    assert good["gate_passed"] and good["studio_key"] == result["studio_key"]
    r, g, b = Image.open(root / "model/unlit.png").split()
    Image.merge("RGB", (g, b, r)).save(dest / "negative.png")
    bad = ask(
        worker,
        dict(request, name=prefix + "-miss", reference=str(dest / "negative.png")),
        1,
    )
    assert bad["studio_key"] == result["studio_key"] and bad["comparison"]["regions"]
    assert any(cell["target"] for cell in bad["comparison"]["regions"])
    gltf = ask(
        worker,
        {
            "input": str(dest / "motion.gltf"),
            "name": prefix + "-external",
            "atlas_size": 64,
        },
    )
    verify(gltf)
    fox = Path(".local/rigs/glb/Fox.glb")
    if fox.exists():
        rig = ask(
            worker,
            {
                "input": str(fox),
                "name": prefix + "-rig",
                "clip": "Walk",
                "frames": "0:12:2",
                "atlas_size": 128,
            },
        )
        _, bundle = verify(rig)
        assert rig["bones"] > 0 and len(bundle["parts"][0]["poses"]) == 7
    print("Scene tests passed in", root)


if __name__ == "__main__":
    Path(".local").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=Path(".local").resolve()) as temp:
        subprocess.run(
            [
                os.environ.get("BLENDER", "blender"),
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                "blender/scene_probe.py",
                "--",
                temp,
            ],
            check=True,
        )
        with subprocess.Popen(
            [Path(sys.argv[1]).resolve(), "--worker"],
            text=True,
            encoding="utf8",
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as worker:
            try:
                check(worker, Path(temp))
            finally:
                worker.stdin.close()
