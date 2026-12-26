"""Exercise direct import, sampled deformation, LODs, material maps, repro and diagnostics."""

import argparse
import base64
import hashlib
import json
import os
import struct
import subprocess
import tempfile
import uuid
import xml.etree.ElementTree as ET
from contextlib import chdir
from pathlib import Path

from PIL import Image
from test_worker import ask, text_worker

ROOT = Path(__file__).resolve().parents[1]


def verify(result):
    root = Path(result["evidence"])
    data = (root / "model/1.json").read_bytes()
    assert result["studio_key"] == "model/1-" + hashlib.sha256(data).hexdigest()
    packet = json.loads(data)
    assert packet["version"] == 1 and packet["parts"]
    place = ET.parse(root / "Benchmark.rbxlx")
    chunks = [v.text for v in place.iter("string") if v.get("name") == "Value"]
    assert "".join(chunks).encode() == data
    game = ET.parse(result["game_module"])
    assert game.find("Item").get("class") == "ModuleScript"
    assert game.find(".//ProtectedString").text.startswith("local runtimeOnly=true")
    assert (
        "".join(
            v.text for v in game.iter("string") if v.get("name") == "Value"
        ).encode()
        == data
    )
    assert all(v.get("class") == "StringValue" for v in list(game.iter("Item"))[1:])
    assert packet["times"]
    for part in packet["parts"]:
        assert part["levels"] and part["poses"]
        for level in part["levels"]:
            assert len(level) % 3 == 0 and 0 <= min(level) <= max(level) < len(
                part["uv"]
            )
        assert len(part["keys"]) == len(packet["times"])
        assert all(type(k) is int and 1 <= k <= len(part["poses"]) for k in part["keys"])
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
    timing = ask(worker, {"op": "timeline", "input": req["input"]})
    assert timing["export"]["all_frames"] == f"{timing['frame_start']}:{timing['frame_end']}:1"
    req["fps"] = timing["fps"]
    ask(worker, dict(req, fps=0), 2, error="positive finite")
    result = ask(worker, req)
    root, packet = verify(result)
    assert abs(packet["fps"] - req["fps"]) < 1e-4
    mismatch = prefix + "-mismatch"
    ask(worker, dict(req, name=mismatch, fps=req["fps"] + 1), 2, error="native FPS is")
    assert not (Path("runs") / mismatch / "Scene.rbxmx").exists()
    req.pop("fps")
    assert any(v["code"] == "cycles_bake" for v in result["issues"])
    assert len(set(result["particles"])) > 5
    assert (
        len(result["frames"]) == 12
        and result["triangles"][-1] < result["source_triangles"]
    )
    silk = next(p for p in packet["parts"] if "Silk" in p["name"])
    assert result["cloth_parts"] == result["colliders"] == 1
    assert len(silk["cloth"]) == len(silk["uv"])
    assert {weight for _, weight in silk["cloth"]} == {0, 1}
    assert packet["colliders"][0][-1] > 0
    assert len(silk["poses"]) > 6 and "]]>" in silk["name"]
    assert any(len(p["poses"]) == 1 for p in packet["parts"])
    assert (root / "model/1.png").read_bytes() != (root / "model/12.png").read_bytes()
    with Image.open(root / "model/ColorMap.png") as color:
        assert color.getextrema()[3][0] < 160
        assert len(color.getcolors(65536)) >= 4
    assert Image.open(root / "model/MetalnessMap.png").getextrema()[0][1] > 170
    assert Image.open(root / "model/RoughnessMap.png").getextrema()[0][0] < 60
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
    assert bad["studio_key"] == result["studio_key"]
    # Particle peaks can lack a mesh owner. Check each attributed peak against
    # the actual frame's LOD 0 geometry, independent of how regions rank.
    targets = [
        cell["target"]
        for cell in bad["comparison"]["regions"]
        if cell["target"] is not None
    ]
    assert targets
    for target in targets:
        index, face = target["part"], target["triangle"]
        assert type(index) is int and 0 <= index < len(packet["parts"]), target
        part = packet["parts"][index]
        assert type(face) is int and 0 <= face < len(part["levels"][0]) // 3, target
        assert target["object"] == part["name"], target
        assert target["material"] == packet["tiles"][part["material"]]["name"], target
    gltf = ask(
        worker,
        {
            "input": str(dest / "motion.gltf"),
            "name": prefix + "-external",
            "atlas_size": 64,
        },
    )
    verify(gltf)
    fox = ROOT / ".local/rigs/glb/Fox.glb"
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
        verify_skin(bundle)
        # A corrupt stage must fail before any invalid joint reaches EditableMesh.
        original = Path(rig["evidence"]) / "stage/scene.brcstage"
        stage = json.loads(original.read_text())
        stage["objects"][0]["skin"]["weights"][0][0][0] = 0
        bad_skin = original.with_name("bad-skin.brcstage")
        bad_skin.write_text(json.dumps(stage))
        ask(worker, {"input": str(bad_skin), "name": prefix + "-bad-skin"}, 2)
        for model in ["CesiumMan", "RiggedSimple", "RiggedFigure"]:
            file = fox.with_name(model + ".glb")
            if not file.exists():
                print("Missing optional model", model)
                continue
            record = ask(
                worker,
                {
                    "input": str(file),
                    "frames": "1:24:3",
                    "name": prefix + "-" + model,
                    "atlas_size": 128,
                },
            )
            _, data = verify(record)
            verify_skin(data)
    lighting(worker, dest, prefix)
    return root


def verify_skin(bundle):
    p = bundle["parts"][0]
    skin = p["skin"]
    assert len(p["poses"]) > 1 and skin["max_error"] <= 0.001
    assert len(skin["rest"]) == len(skin["names"]) == len(bundle["bones"])
    raw = base64.b64decode(skin["bind"])
    assert len(raw) == 30 * len(p["uv"])
    for offset in range(18, len(raw), 30):
        links = list(struct.iter_unpack("<BH", raw[offset : offset + 12]))
        assert abs(sum(w for _, w in links) - 65535) <= 2
        assert all((1 <= i <= len(skin["names"])) or (i, w) == (0, 0) for i, w in links)


def lighting(worker, dest, prefix):
    cmd = [
        os.environ.get("BLENDER", "blender"),
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        "--python",
        str(ROOT / "blender/lighting_probe.py"),
        "--",
        str(dest),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    req = {
        "input": str(dest / "lit.blend"),
        "name": prefix + "-layers",
        "atlas_size": 512,
    }
    layered = ask(worker, req)
    rejected = prefix + "-fresnel"
    ask(
        worker,
        dict(
            req,
            input=str(dest / "fresnel.blend"),
            name=rejected,
            native_materials_only=True,
        ),
        2,
    )
    failed_stage = Path("runs") / rejected / "stage"
    assert "FRESNEL" in (failed_stage / "material-blockers.json").read_text()
    assert not (failed_stage / "atlas.bin").exists()
    verify(layered)
    issues = {i["code"] for i in layered["issues"]}
    assert {
        "flattened_mix",
        "approximate_lobe",
        "cycles_bake",
    } <= issues and "fallback_surface" not in issues
    req.update(name=prefix + "-baked", bake_lighting=True)
    baked = ask(worker, req)
    root, packet = verify(baked)
    assert "EmissiveMask" in packet["maps"]
    ask(worker, dict(req, name=prefix + "-conflict", native_materials_only=True), 2)
    stage = str((root / "stage/scene.brcstage").resolve())
    subprocess.run([*cmd, stage], check=True, stdout=subprocess.DEVNULL)
    scored = ask(
        worker,
        {
            "input": stage,
            "reference": str(dest / "lit-reference.png"),
            "name": prefix + "-scored",
        },
    )
    assert scored["gate_passed"] and baked["studio_key"] == scored["studio_key"]
    print(
        "Combined lighting vs original Cycles render", scored["comparison"]["metrics"]
    )
    ask(worker, dict(req, name=prefix + "-multi", frames="1:2"), 2)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument(
        "--keep-runs", action="store_true", help="retain named runs for Studio probes"
    )
    args = parser.parse_args()
    binary = args.binary.resolve()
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
                str(ROOT / "blender/scene_probe.py"),
                "--",
                temp,
            ],
            check=True,
        )
        with chdir(Path.cwd() if args.keep_runs else temp), text_worker(binary) as worker:
            root = check(worker, Path(temp))
        print(f"Scene tests passed in {root}" if args.keep_runs else "Scene tests passed")
