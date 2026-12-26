"""Validate native GLB material maps independently of the Blender importer."""

import base64
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image
from test_scene import verify
from test_source import png, triangle
from test_worker import ask


def write_scene(path, material, *, no_uv=False, nearest=False, transform=False, uv1=False):
    data = triangle()
    end = 20 + struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20:end])
    doc["materials"] = [material]
    doc["images"] = [{"uri": "orm.png"}, {"uri": "glow.png"}]
    doc["textures"] = [{"source": i} for i in [0, 1, 0]]
    doc["samplers"] = [{"magFilter": 9728}]
    doc["textures"][2]["sampler"] = 0
    if nearest:
        doc["textures"][1]["sampler"] = 0
    if no_uv:
        del doc["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"]
    if uv1:
        doc["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_1"] = 2
    if transform:
        doc["extensionsUsed"] = doc["extensionsRequired"] = ["KHR_texture_transform"]
    body = json.dumps(doc).encode()
    body += b" " * (-len(body) % 4)
    path.write_bytes(
        data[:8] + struct.pack("<II", 20 + len(body) + len(data) - end, len(body))
        + b"JSON" + body + data[end:]
    )


def pixel(packet, name, x=0, y=0):
    entry = packet["maps"][name]
    offset = 4 * (y * entry["size"] + x)
    return tuple(base64.b64decode(entry["rgba"])[offset : offset + 4])


def check(w):
    path = Path("test.glb")
    req = {"input": str(path), "direct_glb": True, "relightable": True, "atlas_size": 32}
    orm = Path("orm.png")
    glow = Path("glow.png")
    # The strength map uses alpha only. RGB tint is sRGB, factors are linear.
    def spec(name, values, expected=None, metallic=0, code=0, **extra):
        write_scene(path, {
            "pbrMetallicRoughness": {"metallicFactor": metallic, "roughnessFactor": 0.5},
            "extensions": {"KHR_materials_specular": values},
        })
        row = ask(w, dict(req, name=name, **extra), code)
        if code == 0:
            assert any(i.get("channel") == "Specular" for i in row["issues"])
            _, packet = verify(row)
            assert pixel(packet, "RoughnessMap")[0] == expected

    Image.new("RGBA", (2, 2), (0, 0, 0, 255)).save(orm)
    strength = {"specularTexture": {"index": 0}}
    spec("spec-white", strength, expected=128)
    Image.new("RGBA", (2, 2), (255, 255, 255, 0)).save(orm)
    spec("spec-zero", strength, expected=255)
    spec("spec-metal", strength, metallic=1, expected=128)
    spec("spec-quarter", {"specularFactor": 0.25}, expected=180)
    spec("spec-tint", {"specularColorFactor": [0.25]*3}, expected=180)
    Image.new("RGB", (2, 2), (128, 128, 128)).save(orm)
    spec("spec-color", {"specularColorTexture": {"index": 0}}, expected=187)
    spec("spec-bad", {"specularFactor": 2}, code=2)
    spec("spec-invalid", {"specularTexture": {"index": 9}}, code=2)
    spec("spec-strict", strength, native_materials_only=True, code=2)
    orm.write_bytes(png(0, 70, 190))
    glow.write_bytes(png(255, 0, 0))
    mat = {
        "occlusionTexture": {"index": 0, "strength": 0.5},
        "pbrMetallicRoughness": {"metallicRoughnessTexture": {"index": 0}},
        "emissiveTexture": {"index": 1}, "emissiveFactor": [0.5, 1, 1],
    }
    write_scene(path, mat)
    row = ask(w, dict(req, name="full"))
    root, packet = verify(row)
    assert [v["sha256"] for v in row["external_images"]] == [
        hashlib.sha256(p.read_bytes()).hexdigest() for p in (orm, glow)
    ]
    assert len(row["material_blockers"]) == 2
    assert {v["channel"] for v in row["issues"]} == {"Ambient Occlusion", "Emission Strength"}
    # Linear white at half visibility, mixed with half-strength red.
    assert pixel(packet, "ColorMap") == (225, 137, 137, 255)
    assert pixel(packet, "EmissiveMask") == (128, 128, 128, 255)
    assert pixel(packet, "MetalnessMap")[0] == 190
    assert pixel(packet, "RoughnessMap")[0] == 70
    assert row["texture_rgba_bytes"] == 20
    assert all(v["size"] == 1 for v in packet["maps"].values())
    ask(w, dict(req, name="strict", native_materials_only=True), 2)
    replay = {"input": str(root / "stage" / "scene.brcstage"), "relightable": True}
    ask(w, dict(replay, name="strict-replay", native_materials_only=True), 2)
    replayed = ask(w, dict(replay, name="replay"))
    assert replayed["studio_key"] == row["studio_key"]
    jobs = [dict(req, name="pair-" + x, module_only=True) for x in ("a", "b")]
    jobs[1]["resource_limits"] = {"texture_rgba_bytes": 19}
    batch = ask(w, {"batch": {"direct_glbs": jobs}, "brief": True}, 1)
    left, right = batch["jobs"]
    assert left["material_blocker_count"] == 2 and left["studio_key"] == row["studio_key"]
    assert right["resources"]["violations"] == ["texture_rgba_bytes"]
    assert not Path("runs/pair-b/Scene.rbxmx").exists()

    # One shared decode, independent atlas policies. Bridge sampling leaves AO
    # disconnected. The native profile still uses the original occlusion.
    jobs = [dict(req, name="atlas-a", blender_atlas=True, conservative_lods=True),
            dict(req, name="atlas-b")]
    pair = {"batch": {"direct_glbs": jobs}}
    plan = ask(w, dict(pair, check=True))
    assert plan["jobs"][0]["blender_atlas"] and "blender_atlas" not in plan["jobs"][1]
    assert plan["jobs"][0]["conservative_lods"] and "conservative_lods" not in plan["jobs"][1]
    bridge, original = ask(w, pair)["jobs"]
    assert original["studio_key"] == row["studio_key"]
    assert bridge["blender_atlas"] and "blender_atlas" not in original
    assert bridge["conservative_lods"] and "conservative_lods" not in original
    assert "ignored_occlusion" in {i["code"] for i in bridge["issues"]}
    _, bridge_packet = verify(bridge)
    assert pixel(bridge_packet, "ColorMap") == (255, 188, 188, 255)
    ask(w, dict(req, blender_atlas=True, native_materials_only=True, name="strict-atlas"), 2)
    ask(w, dict(req, direct_glb=False, blender_atlas=True, check=True), 2)
    unused = [dict(job, name="unused-" + str(i)) for i, job in enumerate(jobs)]
    print(json.dumps({"batch": {"direct_glbs": unused}, "blender_atlas": True}), file=w.stdin, flush=True)
    invalid = json.loads(w.stdout.readline())
    assert invalid["exit"] == 2 and "scene options require" in invalid["error"], invalid
    assert not any((Path("runs") / job["name"]).exists() for job in unused)
    caps = ask(w, {"capabilities": True})
    assert caps["direct_glb_materials"]["blender_atlas"] and caps["conservative_lods"]
    ask(
        w, {"input": "pose.json", "conservative_lods": True, "check": True}, 2,
        error="scene options require .blend, .glb or .gltf input",
    )

    # Fully occluded, but the green component still emits.
    mat["occlusionTexture"]["strength"] = 1
    write_scene(path, mat)
    glow.write_bytes(png(0, 255, 0))
    changed = ask(w, dict(req, name="changed"))
    _, packet = verify(changed)
    assert pixel(packet, "ColorMap") == (0, 255, 0, 255)
    assert pixel(packet, "EmissiveMask")[0] == 255
    assert changed["external_images"][1] != row["external_images"][1]

    # Decode sRGB 128 to linear 0.216 before tinting or building the mask.
    glow.write_bytes(png(128, 128, 128))
    write_scene(path, {"emissiveFactor": [1, 0, 0], "emissiveTexture": {"index": 1},
                           "pbrMetallicRoughness": {"baseColorFactor": [0, 0, 0, 1]}})
    _, packet = verify(ask(w, dict(req, name="mid-glow")))
    assert pixel(packet, "EmissiveMask")[0] == 55
    assert pixel(packet, "ColorMap") == (128, 0, 0, 255)
    mat = {"pbrMetallicRoughness": {"baseColorTexture": {"index": 1}},
               "occlusionTexture": {"index": 0, "strength": 0.5}}
    write_scene(path, mat)
    _, packet = verify(ask(w, dict(req, name="mid-base")))
    assert pixel(packet, "ColorMap") == (92, 92, 92, 255)
    mat["occlusionTexture"]["strength"] = 0
    mat["emissiveTexture"] = {"index": 1}
    write_scene(path, mat)
    inactive = ask(w, dict(req, name="inactive"))
    assert not inactive["issues"] and len(inactive["material_blockers"]) == 2
    ask(w, dict(req, name="inactive-strict", native_materials_only=True), 2)
    write_scene(path, {"pbrMetallicRoughness": mat["pbrMetallicRoughness"]})
    legacy = ask(w, dict(req, name="legacy", native_materials_only=True))
    assert legacy["studio_key"] == inactive["studio_key"]

    # Different filters for two references to the same image must stay distinct.
    im = Image.new("RGB", (2, 1))
    im.putdata([(0, 0, 0), (255, 255, 255)])
    im.save(orm)
    im.save(glow)
    write_scene(path, {
        "occlusionTexture": {"index": 2},
        "pbrMetallicRoughness": {"metallicRoughnessTexture": {"index": 0}},
    })
    _, packet = verify(ask(w, dict(req, name="filters")))
    assert pixel(packet, "ColorMap", 15)[0] == 0
    assert 110 < pixel(packet, "RoughnessMap", 15)[0] < 130
    assert "EmissiveMask" not in packet["maps"]
    emission = {"emissiveTexture": {"index": 1}, "emissiveFactor": [1, 1, 1]}
    write_scene(path, emission)
    _, packet = verify(ask(w, dict(req, name="gradient")))
    assert packet["maps"]["EmissiveMask"]["size"] == 32
    # Pixel 15 samples the black/white edge at 13/28 in linear space.
    assert pixel(packet, "EmissiveMask", 15)[0] == 118
    _, point = verify(ask(w, dict(req, name="bridge-filter", blender_atlas=True)))
    assert pixel(point, "EmissiveMask", 15)[0] == 0
    write_scene(path, emission, nearest=True)
    _, packet = verify(ask(w, dict(req, name="nearest")))
    assert pixel(packet, "EmissiveMask", 15)[0] == 0
    assert pixel(packet, "EmissiveMask", 16)[0] == 255
    # Fully visible AO must leave filtered base-color bytes unchanged.
    orm.write_bytes(png(255, 0, 0))
    base = {"pbrMetallicRoughness": {"baseColorTexture": {"index": 1}}}
    write_scene(path, base)
    _, plain = verify(ask(w, dict(req, name="plain-gradient")))
    write_scene(path, dict(base, occlusionTexture={"index": 0}))
    _, neutral = verify(ask(w, dict(req, name="neutral-gradient")))
    assert plain["maps"] == neutral["maps"]
    # At exact texel boundaries Blender's bottom-origin y index selects
    # the upper row. glTF nearest selects the lower row instead.
    vertical = Image.new("RGB", (1, 8))
    vertical.putdata([(i * 32, 0, 0) for i in range(8)])
    vertical.save(glow)
    write_scene(path, base, nearest=True)
    _, point = verify(ask(w, dict(req, name="native-row")))
    _, bridge = verify(ask(w, dict(req, name="bridge-row", blender_atlas=True)))
    assert pixel(point, "ColorMap", 2, 5)[0] == 32
    assert pixel(bridge, "ColorMap", 2, 5)[0] == 0
    data = bytearray(path.read_bytes())
    uv_start = 20 + struct.unpack_from("<I", data, 12)[0] + 8 + 72
    struct.pack_into("<f", data, uv_start + 8, 2.0)
    path.write_bytes(data)
    _, tiled = verify(ask(w, dict(req, name="tiled-row", blender_atlas=True)))
    assert pixel(tiled, "ColorMap", 2, 5)[0] == 0
    # A one-tile translation used to change exact ties through f32 addition.
    tall = Image.new("RGB", (1, 56))
    tall.putdata([(i * 4, 0, 0) for i in range(56)])
    tall.save(glow)
    struct.pack_into("<6f", data, uv_start, 0, 0, 1, 0, 0, 1)
    path.write_bytes(data)
    _, original_tile = verify(ask(w, dict(req, name="unit", blender_atlas=True)))
    assert pixel(original_tile, "ColorMap", 2, 2)[0] == 0
    for offset in (-1, 1):
        struct.pack_into("<6f", data, uv_start, 0, offset, 1, offset, 0, offset + 1)
        path.write_bytes(data)
        _, moved = verify(ask(w, dict(req, name=f"shift-{offset}", blender_atlas=True)))
        assert moved["maps"] == original_tile["maps"]
    for i, key in enumerate(("occlusionTexture", "emissiveTexture")):
        write_scene(path, {key: {"index": 0}}, no_uv=True)
        ask(w, dict(req, name=f"missing-{i}"), 2)
        write_scene(path, {key: {"index": 0, "texCoord": 1}})
        ask(w, dict(req, name=f"uv-{i}"), 2)
        transform = {"KHR_texture_transform": {"offset": [0.2]}}
        write_scene(path, {key: {"index": 0, "extensions": transform}})
        ask(w, dict(req, name=f"transform-{i}"), 2)
    for i, bad in enumerate([
        {"occlusionTexture": {"index": 0, "strength": 1.1}},
        {"emissiveFactor": [-1, 0, 0]},
        {"emissiveFactor": [2, 0, 0]},
        {"extensions": {"KHR_materials_emissive_strength": {"emissiveStrength": -1}}},
        {"extensions": {"KHR_materials_transmission": {"transmissionFactor": 2}}},
        {"extensions": {"KHR_materials_volume": {"attenuationDistance": 0}}},
        {"extensions": {"KHR_materials_sheen": {"sheenColorTexture": {"index": 14}}}},
        {"extensions": {"KHR_materials_iridescence": {}}},
    ]):
        write_scene(path, bad)
        ask(w, dict(req, name=f"bad-{i}"), 2)
    write_scene(path, {"emissiveFactor": [1, 0, 0]}, no_uv=True)
    _, packet = verify(ask(w, dict(req, name="constant")))
    assert pixel(packet, "ColorMap") == (255, 0, 0, 255)
    assert pixel(packet, "EmissiveMask")[0] == 255

    # A required transform with rotation and offset changes the alpha mask
    # and RGB together. The explicit UV set takes precedence over the binding.
    im = Image.new("RGBA", (2, 1))
    im.putdata([(200, 30, 0, 63), (0, 80, 170, 192)])
    im.save(glow)
    transform = {"KHR_texture_transform": {"texCoord": 0, "rotation": 1.57079633, "offset": [1, 0]}}
    binding = {"index": 1, "texCoord": 1, "extensions": transform}
    material = {"pbrMetallicRoughness": {"baseColorTexture": binding}, "alphaMode": "MASK"}
    write_scene(path, material, transform=True, nearest=True)
    _, packet = verify(ask(w, dict(req, name="mask", native_materials_only=True)))
    assert pixel(packet, "ColorMap", 2, 2) == (0, 80, 170, 255)
    assert pixel(packet, "ColorMap", 2, 29) == (200, 30, 0, 0)
    write_scene(path, dict(material, alphaMode="BLEND"), transform=True, nearest=True)
    _, packet = verify(ask(w, dict(req, name="blend-alpha")))
    assert pixel(packet, "ColorMap", 2, 2)[3] == 192
    assert pixel(packet, "ColorMap", 2, 29)[3] == 63
    write_scene(path, dict(base, occlusionTexture={"index": 0, "texCoord": 1}), uv1=True)
    ignored = ask(w, dict(req, name="two-uvs"))
    assert "ignored_occlusion" in {i["code"] for i in ignored["issues"]}
    ask(w, dict(req, name="two-uvs-strict", native_materials_only=True), 2)
    shared = {"index": 0, "texCoord": 1}
    write_scene(path, dict(base, normalTexture=shared, occlusionTexture=shared), uv1=True)
    ask(w, dict(req, name="mixed-normal-ao"), 2)

    def extension(name, values, *, suffix="", **fields):
        key = "KHR_materials_" + name
        fields["extensions"] = {key: values}
        write_scene(path, fields)
        name = name.replace("_", "-") + suffix
        row = ask(w, dict(req, name=name))
        assert key in row["material_blockers"]
        ask(w, dict(req, name=name + "-strict", native_materials_only=True), 2)
        return verify(row)[1]

    texture = {"index": 1}
    Image.new("RGBA", (1, 1), (255, 64, 0, 128)).save(glow)
    packet = extension("emissive_strength", {"emissiveStrength": 4}, emissiveFactor=[0.5, 0.25, 0])
    assert pixel(packet, "ColorMap") == (255, 188, 0, 255)
    assert pixel(packet, "EmissiveMask")[0] == 255
    transmission = {"transmissionFactor": 1, "transmissionTexture": texture}
    packet = extension("transmission", transmission)
    assert pixel(packet, "ColorMap")[3] == 31
    packet = extension("diffuse_transmission", {
        "diffuseTransmissionFactor": 1, "diffuseTransmissionTexture": texture,
        "diffuseTransmissionColorFactor": [0, 1, 1],
    })
    assert pixel(packet, "ColorMap") == (187, 255, 255, 255)
    # A black indirect-occlusion map should not black out transmitted light.
    Image.new("RGBA", (1, 1), (0, 0, 0, 255)).save(glow)
    for channel, field in (("transmission", "transmissionFactor"),
                           ("diffuse_transmission", "diffuseTransmissionFactor")):
        key = "KHR_materials_" + channel
        write_scene(path, {"extensions": {key: {field: 0.5}}, "occlusionTexture": texture})
        name = "thin-" + channel.replace("_", "-")
        row = ask(w, dict(req, name=name))
        assert "ignored_occlusion" in {i["code"] for i in row["issues"]}
        _, packet = verify(row)
        assert pixel(packet, "ColorMap")[:3] == (255, 255, 255)
        ask(w, dict(req, name=name + "-strict", native_materials_only=True), 2)
    Image.new("RGBA", (1, 1), (255, 64, 0, 128)).save(glow)
    packet = extension("volume", {
        "thicknessFactor": 1, "attenuationDistance": 1, "attenuationColor": [0.5, 1, 1],
    })
    assert pixel(packet, "ColorMap") == (188, 255, 255, 255)
    clearcoat = {
        "clearcoatFactor": 1, "clearcoatRoughnessFactor": 1, "clearcoatTexture": texture,
        "clearcoatRoughnessTexture": texture,
    }
    packet = extension("clearcoat", clearcoat)
    assert pixel(packet, "RoughnessMap")[0] == 64
    packet = extension("sheen", {
        "sheenColorFactor": [1, 1, 1], "sheenColorTexture": texture,
        "sheenRoughnessFactor": 1, "sheenRoughnessTexture": texture,
    })
    assert pixel(packet, "RoughnessMap")[0] == 236
    assert pixel(packet, "ColorMap")[0] > pixel(packet, "ColorMap")[1]
    # Red scales strength independently of green roughness and alpha.
    Image.new("RGBA", (1, 1), (96, 64, 0, 128)).save(glow)
    packet = extension("transmission", transmission, suffix="-partial")
    assert pixel(packet, "ColorMap")[3] == round(255 - 0.88 * 96)
    packet = extension("clearcoat", clearcoat, suffix="-partial")
    assert pixel(packet, "RoughnessMap")[0] == round(255 + (64 - 255) * 96 / 255)
    Image.new("RGBA", (1, 1), (0, 0, 0, 128)).save(glow)
    sheen = {"sheenColorFactor": [1, 1, 1], "sheenRoughnessFactor": 0.5}
    write_scene(path, {"extensions": {"KHR_materials_sheen": sheen}})
    _, packet = verify(ask(w, dict(req, name="constant-sheen")))
    assert pixel(packet, "RoughnessMap")[0] == 236
    sheen.update(sheenColorTexture=texture, sheenRoughnessTexture=texture)
    write_scene(path, {"extensions": {"KHR_materials_sheen": sheen}})
    _, packet = verify(ask(w, dict(req, name="black-sheen")))
    assert pixel(packet, "RoughnessMap")[0] == 255


def public_models(exe, repo):
    """Compare the original five textured models against the Blender bridge."""
    import shutil

    import numpy as np

    shutil.copytree(repo / "blender", "blender", ignore=shutil.ignore_patterns("__pycache__"))
    rows = []
    for group, folder in (("library", "library/glb"), ("complex", "complex")):
        catalog = json.loads((repo / "assets" / group / "sources.json").read_bytes())
        for model in catalog["models"].values():
            name = model["name"]
            if group == "complex" and name != "Corset":
                continue
            path = repo / ".local" / folder / (name + ".glb")
            assert hashlib.sha256(path.read_bytes()).hexdigest() == model["sha256"]
            args = [exe, "--input", path, "--relightable", "--conservative-lods"]
            before = json.loads(subprocess.check_output([*args, "--name", name + "-bridge"]))
            ref, reference = verify(before)
            after = json.loads(subprocess.check_output([
                *args, "--direct-glb", "--blender-atlas", "--name", name + "-direct",
                "--reference", ref / "model/unlit.png",
            ]))
            root, packet = verify(after)
            assert after["gate_passed"] and after["blender_atlas"]
            assert before["conservative_lods"] and after["conservative_lods"]
            assert before["source_sha256"] == after["source_sha256"] == model["sha256"]
            assert before["source_triangles"] == after["source_triangles"]
            assert before["triangles"][0] == after["triangles"][0]
            assert set(packet["maps"]) == set(reference["maps"])
            assert ("EmissiveMask" in packet["maps"]) == (name in {"BoomBox", "Lantern", "WaterBottle"})
            metrics = {}
            for level in ("unlit", "1", "lod1", "lod2"):
                def read(folder, level=level):
                    with Image.open(folder / "model" / f"{level}.png") as image:
                        return np.asarray(image.convert("RGB"), dtype=np.int16)
                a, b = read(ref), read(root)
                assert a.shape == b.shape == (256, 256, 3)
                on_a, on_b = a.max(axis=2) >= 48, b.max(axis=2) >= 48
                union = on_a | on_b
                assert on_a.any() and on_b.any()
                metrics[level] = {
                    "iou": float((on_a & on_b).sum() / union.sum()),
                    "color": float(np.abs(a - b)[union].mean() / 255),
                }
            metrics["unlit"]["motion"] = 0.0  # Static comparison without a preceding frame.
            for stat, expected in metrics["unlit"].items():
                assert abs(after["comparison"]["metrics"][stat] - expected) < 1e-14
            views = {k: str(ref / "model" / f"{k}.png") for k in metrics}
            verdict = json.loads(subprocess.check_output([
                *args, "--direct-glb", "--blender-atlas", "--verdict-only",
                "--scene-views", json.dumps(views),
            ]))
            assert verdict["source_sha256"] == model["sha256"] and verdict["gate_passed"]
            for key, expected in metrics.items():
                view = verdict["views"][key]
                with Image.open(root / "model" / f"{key}.png") as image:
                    assert hashlib.sha256(image.convert("RGB").tobytes()).hexdigest() == view["rgb_sha256"]
                for stat in ("iou", "color"):
                    assert abs(view["metrics"][stat] - expected[stat]) < 1e-14
            rows.append({"name": name, "blender": before["triangles"],
                             "direct": after["triangles"], "metrics": metrics})
            print(json.dumps(rows[-1]), flush=True)
    assert len(rows) == 5
    misses = [(row["name"], k, v) for row in rows for k, v in row["metrics"].items()
              if v["iou"] < 0.95 or v["color"] > 0.06]
    assert not misses, misses


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for glb materials checks")
    exe = Path(sys.argv[1]).resolve()
    cwd = Path.cwd()
    with tempfile.TemporaryDirectory(dir=cwd) as work:
        os.chdir(work)
        try:
            with subprocess.Popen([exe, "--worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as worker:
                try:
                    check(worker)
                finally:
                    worker.stdin.close()
            assert worker.returncode == 0
            if "--public" in sys.argv[2:]:
                public_models(exe, cwd)
        finally:
            os.chdir(cwd)
