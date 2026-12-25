"""Exercise native Blender 4.5 source import against fresh headless Blender exports."""

import argparse
import hashlib
import json
import os
import random
import struct
import subprocess
import sys
import uuid
from pathlib import Path

STRESS_CASES = 18


def make_transforms(dest, seed):
    """Exercise LOD tie breaks with rotated and nonuniformly scaled surfaces."""
    import bpy

    rand = random.Random(seed)
    for i in range(STRESS_CASES):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.render.fps = 30
        for j in range(1 + i % 4):
            if (i + j) % 3 == 0:
                bpy.ops.mesh.primitive_cube_add(size=1.2)
            elif (i + j) % 3 == 1:
                bpy.ops.mesh.primitive_uv_sphere_add(
                    radius=0.6, segments=12 + i, ring_count=8 + i % 6
                )
                bpy.ops.object.shade_smooth()
            else:
                bpy.ops.mesh.primitive_torus_add(
                    major_radius=0.52,
                    minor_radius=0.17,
                    major_segments=16 + i,
                    minor_segments=8 + i % 7,
                )
                bpy.ops.object.shade_smooth()
            obj = bpy.context.object
            obj.name = "Światło.geometry." + str(j)
            obj.location = (
                1.65 * (j - 0.5 * (i % 4)),
                rand.uniform(-0.3, 0.3),
                rand.uniform(-0.3, 0.3),
            )
            obj.rotation_euler = tuple(rand.uniform(-1, 1) for _ in range(3))
            obj.scale = tuple(rand.uniform(0.55, 1.3) for _ in range(3))
            mat = bpy.data.materials.new(f"{j} 漆")
            col = tuple(rand.uniform(0.03, 0.85) for _ in range(3)) + (1.0,)
            if (i + j) % 5:
                mat.use_nodes = True
                node = mat.node_tree.nodes.get("Principled BSDF")
                node.inputs["Base Color"].default_value = col
                node.inputs["Roughness"].default_value = rand.uniform(0.1, 0.9)
                node.inputs["Metallic"].default_value = rand.random()
            else:
                mat.diffuse_color = col
            obj.data.materials.append(mat)
        for kind in ("SUN", "POINT", "AREA", "SPOT")[: 1 + i % 4]:
            bpy.ops.object.light_add(type=kind, location=(-0.1, -2, 0.7))
            obj = bpy.context.object
            obj.rotation_euler = (1.23, 0.25, -0.2)
            obj.data.color = tuple(rand.uniform(0.1, 1) for _ in range(3))
            obj.data.use_shadow = i % 2 == 0
            if kind == "POINT":
                for frame in (1, 9):
                    obj.data.energy = rand.uniform(20, 40)
                    obj.data.keyframe_insert("energy", frame=frame)
        scene.frame_set(1)
        bpy.ops.wm.save_as_mainfile(
            filepath=str(dest / f"stress{i}.blend"), compress=False
        )


def check_profile_images():
    """Compare every gathered tile to an independent full-buffer read."""
    from types import SimpleNamespace

    import numpy as np

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
    from scene_materials import ProfileImages, TileImages, pixels

    class Source:
        size = (75, 38)
        source = "FILE"
        is_dirty = False
        is_float = False
        reads = 0

        def __init__(self):
            self.pixels = self
            self.colorspace_settings = SimpleNamespace(name="sRGB")

        def foreach_get(self, data):
            self.reads += 1
            data[:] = np.arange(data.size) % 251 / 250

    targets = [(None, size) for size in (512, 256, 128, 64, 32)]
    for count in (1, 4, 25):
        profiles = ProfileImages(targets, count)
        image = Source()
        expected = Source()
        for side in reversed(profiles.widths):
            tiles = TileImages(side, profiles)
            tile = tiles[image]
            cached = tiles[image]
            control = pixels(expected, side)
            assert tile is cached
            assert tile.tobytes() == control.tobytes()
        assert image.reads == 1
        assert not profiles.pending and profiles.remaining == 8 * 1024 * 1024

    for source, dirty in (("FILE", True), ("GENERATED", False), ("MOVIE", False)):
        profiles = ProfileImages(targets, 1)
        image = Source()
        image.source, image.is_dirty = source, dirty
        profiles.read(image, 508)
        profiles.read(image, 252)
        assert image.reads == 2 and not profiles.pending

    profiles = ProfileImages(targets, 1)
    profiles.remaining = 0
    image = Source()
    profiles.read(image, 508)
    profiles.read(image, 252)
    assert image.reads == 2 and not profiles.pending


def make(root):
    import bpy

    def save(name):
        bpy.ops.wm.save_as_mainfile(
            filepath=str(root / (name + ".blend")), compress=False
        )

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add(location=(0.2, 0.3, -1))
    cube = bpy.context.object
    cube.scale = (1.15, 0.56, 0.91)
    cube.rotation_euler = (0.1, 0.2, 0.34)
    save("flat")
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=16, ring_count=10, location=(-0.7, 0.15, 1)
    )
    sphere = bpy.context.object
    bpy.ops.object.shade_smooth()
    mat = bpy.data.materials.new("Blue enamel")
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (0.14, 0.31, 0.62, 1)
    shader.inputs["Metallic"].default_value = 0.76
    sphere.data.materials.append(mat)
    bpy.ops.object.light_add(type="POINT", location=(0, -1.7, 1))
    light = bpy.context.object
    light.data.color = (0.19, 0.81, 0.59)
    for t, x in [(2, -1), (12, 2)]:
        light.location.x = x
        light.keyframe_insert("location", frame=t)
    bpy.context.scene.frame_set(2)
    save("curved")
    for fc in light.animation_data.action.fcurves:
        for key in fc.keyframe_points:
            key.interpolation = "LINEAR"
    save("linear")
    mod = sphere.modifiers.new("Smooth", "SUBSURF")
    save("modifier")
    sphere.modifiers.remove(mod)
    shader.inputs["Coat Weight"].default_value = 0.5
    save("coat")
    shader.inputs["Coat Weight"].default_value = 0
    for frame, energy in [(2, 20.0), (12, 50.0)]:
        light.data.energy = energy
        light.data.keyframe_insert("energy", frame=frame)
    # Object and lamp data can share one action with separate slots.
    for layer in light.data.animation_data.action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for fc in bag.fcurves:
                    for key in fc.keyframe_points:
                        key.interpolation = "LINEAR"
    twin = bpy.data.objects.new("Shared point", light.data)
    twin.location = (1.0, 0.1, 0.4)
    bpy.context.scene.collection.objects.link(twin)
    save("shared")
    sphere.data.uv_layers.active.data[0].uv.x = 2
    save("uv")
    light.light_linking.receiver_collection = bpy.data.collections.new("Receivers")
    save("linked")


def compare(left, right):
    import numpy as np
    from PIL import Image
    from test_scene import verify

    base, a = verify(left)
    dest, b = verify(right)
    assert right["direct_blend"] and left["source_sha256"] == right["source_sha256"]
    assert not (dest / "stage/blender.log").exists()
    assert a["times"] == b["times"] and a["maps"] == b["maps"]
    assert a["tiles"] == b["tiles"] and left["issues"] == right["issues"]
    assert (base / "stage/atlas.bin").read_bytes() == (
        dest / "stage/atlas.bin"
    ).read_bytes()
    for x, y in zip(a["parts"], b["parts"], strict=True):
        for k in ("name", "material", "keys", "double_sided", "levels", "uv"):
            assert x[k] == y[k], k
    stages = [
        json.loads((root / "stage/scene.brcstage").read_bytes())
        for root in (base, dest)
    ]
    assert stages[0]["clips"] == stages[1]["clips"]
    for x, y in zip(stages[0]["objects"], stages[1]["objects"], strict=True):
        assert x["groups"] == y["groups"]
        for pair in zip(x["samples"], y["samples"], strict=True):
            buffers = [
                np.fromfile(path / "stage" / f"{i}-{j}.bin", "<f4")
                for (i, j), path in zip(pair, (base, dest), strict=True)
            ]
            np.testing.assert_array_equal(*buffers)
    for l, r in zip(stages[0]["lamps"], stages[1]["lamps"], strict=True):
        for k in ("name", "kind", "shadows"):
            assert l[k] == r[k]
        for x, y in zip(l["keys"], r["keys"], strict=True):
            assert x.keys() == y.keys()
            for k in x:
                np.testing.assert_allclose(x[k], y[k], atol=2e-6, rtol=2e-6)
    images = {p.name for p in (base / "model").glob("*.png")}
    assert images and images == {p.name for p in (dest / "model").glob("*.png")}
    for path in (base / "model").glob("*.png"):
        pixels = np.asarray(Image.open(path), dtype=np.int16)
        other = np.asarray(Image.open(dest / "model" / path.name), dtype=np.int16)
        assert np.array_equal(pixels, other), (
            path.name,
            int(np.abs(pixels - other).max()),
            int((pixels != other).sum()),
        )


def address_cases(root):
    """Reproduce Linux RenderInfo address reuse on every Blender 4.5 host."""
    data = bytearray((root / "flat.blend").read_bytes())
    assert data[:12] == b"BLENDER-v405"
    offset = 12
    headers = {}
    while offset < len(data):
        code, size = struct.unpack_from("<4sI", data, offset)
        end = offset + 24 + size
        headers[code] = (offset, end)
        offset = end
    render, _ = headers[b"REND"]
    glob, end = headers[b"GLOB"]
    data[render + 8 : render + 16] = data[glob + 8 : glob + 16]
    (root / "render-alias.blend").write_bytes(data)
    (root / "duplicate.blend").write_bytes(data[:glob] + data[glob:end] + data[glob:])
    struct.pack_into("<I", data, render + 20, 2)
    (root / "bad-render.blend").write_bytes(data)


def test(binary, rig, stress_seed):
    from test_worker import ask

    tag = "blend-" + uuid.uuid4().hex[:8]
    root = Path("runs", tag).resolve()
    root.mkdir(parents=True)
    with (root / "build.log").open("wb") as log:
        subprocess.run(
            [
                os.environ.get("BLENDER", "blender"),
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                str(Path(__file__).resolve()),
                "--",
                str(root),
                *([] if stress_seed is None else [str(stress_seed)]),
            ],
            check=True,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    (root / "broken.blend").write_bytes((root / "flat.blend").read_bytes()[:64])
    address_cases(root)
    batch = root / "batch.json"
    with subprocess.Popen(
        [str(binary.resolve()), "--worker"],
        text=True,
        encoding="utf-8",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as w:
        try:

            def job(name, frames="2:12:5"):
                return {
                    "input": str(root / (name + ".blend")),
                    "relightable": True,
                    "frames": frames,
                    "name": f"{tag}-{name}",
                }

            policy = {"triangles": 3000, "texture_bytes": 524288, "packet_bytes": 1600000}

            def fit(name, keep=True):
                request = {
                    "fit": dict(policy, input=job(name)["input"]),
                    "keep_blender": keep,
                }
                result = ask(w, request)
                assert result["gate_passed"] and result["resource_passed"]
                return (
                    result["control"]["rgb_sha256"],
                    result["selected"]["metrics"],
                    Path(result["selected"]["module"]).read_bytes(),
                )

            original = fit("flat", False)
            kept = fit("flat")
            assert kept == original
            broken = dict(policy, input=job("broken")["input"])
            ask(w, {"fit": broken, "keep_blender": True}, 2)
            kept = fit("flat")
            assert kept == original
            fresh = fit("flat", False)
            assert fresh == original

            for name, reason in [
                ("broken", "truncated"),
                ("duplicate", "duplicate .blend block address"),
                ("bad-render", "invalid .blend RenderInfo"),
                ("curved", "nonlinear"),
                ("modifier", "modifiers"),
                ("coat", "Coat Weight"),
                ("uv", "UV range"),
                ("linked", "light_linking"),
            ]:
                print(
                    json.dumps(dict(job(name), direct_blend=True)),
                    file=w.stdin,
                    flush=True,
                )
                err = json.loads(w.stdout.readline())
                assert err["exit"] == 2 and reason in err["error"], err
            inputs = [job("flat", "1:1"), job("linear"), job("shared")]
            if rig:
                inputs.append(dict(job("rig", "1:25:24"), input=str(rig.resolve())))
            if stress_seed is not None:
                inputs.extend(job(f"stress{i}", "1:9:8") for i in range(STRESS_CASES))
            for req in inputs:
                digest = hashlib.sha256(Path(req["input"]).read_bytes()).hexdigest()
                stress = req["name"].startswith(f"{tag}-stress")
                pair = [
                    dict(req, mobile=m, name=req["name"] + str(int(m)))
                    for m in (False, True)
                ]
                if stress:
                    for r in pair:
                        r["atlas_size"] = 128 if r["mobile"] else 256
                batch.write_text(json.dumps({"profiles": pair}))
                base = ask(w, {"batch": str(batch), "keep_blender": True})["jobs"]
                native = [
                    dict(r, direct_blend=True, name=r["name"] + "-native") for r in pair
                ]
                batch.write_text(json.dumps({"profiles": native}))
                ask(w, {"batch": str(batch), "keep_blender": True}, 2)
                result = ask(w, {"batch": str(batch)})
                assert result["shared_evaluation"]
                for left, right in zip(base, result["jobs"], strict=True):
                    compare(left, right)
                    assert right["source_sha256"] == digest
                if stress:
                    print(req["name"], "passed")
                    continue
                single = ask(w, dict(native[0], name=req["name"] + "-solo"))
                assert single["source_sha256"] == digest
                assert single["studio_key"] == result["jobs"][0]["studio_key"]
                replay = ask(
                    w,
                    {
                        "input": str(Path(single["evidence"]) / "stage/scene.brcstage"),
                        "relightable": True,
                        "name": req["name"] + "-replay",
                    },
                )
                assert single["studio_key"] == replay["studio_key"]
                stage = Path(single["evidence"]) / "stage/scene.brcstage"
                assert replay["source_sha256"] == hashlib.sha256(stage.read_bytes()).hexdigest()
                gated = [
                    dict(job, name=job["name"] + "-gated", module_only=True,
                         resource_limits={"packet_bytes": 0 if i == 0 else result["jobs"][i]["packet_bytes"]})
                    for i, job in enumerate(native)
                ]
                decision = ask(w, {"batch": {"profiles": gated}, "brief": True}, 1)
                assert decision["resource_passed"] is False and decision["gate_passed"] is None
                rejected, accepted = decision["jobs"]
                for row in (rejected, accepted):
                    manifest = Path(row["evidence"]) / "manifest.json"
                    assert json.loads(manifest.read_bytes())["source_sha256"] == digest
                assert "game_module" not in rejected
                assert not (Path(rejected["evidence"]) / "Scene.rbxmx").exists()
                assert rejected["resources"]["actual"]["packet_bytes"] == single["packet_bytes"]
                assert accepted["resources"]["passed"] and accepted["studio_key"] == result["jobs"][1]["studio_key"]
                assert Path(accepted["game_module"]).read_bytes() == Path(result["jobs"][1]["game_module"]).read_bytes()
                stage_check = ask(w, {
                    "input": str(Path(single["evidence"]) / "stage/scene.brcstage"),
                    "relightable": True, "module_only": True, "resource_limits": {"texture_rgba_bytes": 0},
                    "name": req["name"] + "-stage-check",
                }, 1)
                assert stage_check["resources"]["actual"]["texture_rgba_bytes"] == single["texture_rgba_bytes"]
                assert stage_check["resources"]["actual"]["packet_bytes"] is None
                if req == inputs[0]:
                    alias = ask(w, dict(job("render-alias", "1:1"), direct_blend=True))
                    assert alias["studio_key"] == single["studio_key"]
                    # Exercise both sides of the in-request buffer limit.
                    # A second desktop atlas exceeds the remaining budget.
                    # The smaller third profile must still use its own stage.
                    more = [
                        dict(native[0], name=req["name"] + "-first"),
                        dict(native[0], name=req["name"] + "-large"),
                        dict(native[1], name=req["name"] + "-last"),
                    ]
                    batch.write_text(json.dumps({"profiles": more}))
                    rows = ask(w, {"batch": str(batch)})["jobs"]
                    assert [row["studio_key"] for row in rows] == [
                        result["jobs"][i]["studio_key"] for i in (0, 0, 1)
                    ]
                    for i, row in enumerate(rows):
                        assert row["source_sha256"] == digest
                        stage = Path(row["evidence"]) / "stage/scene.brcstage"
                        again = ask(w, {
                            "input": str(stage),
                            "name": more[i]["name"] + "-replay",
                            "mobile": more[i]["mobile"],
                            "relightable": True,
                        })
                        assert row["studio_key"] == again["studio_key"]
                print(req["name"], "passed")
        finally:
            w.stdin.close()
    assert w.returncode == 0


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for blend checks")
    if "--" in sys.argv and "bpy" in sys.modules:
        root, *seed = sys.argv[sys.argv.index("--") + 1 :]
        check_profile_images()
        make(Path(root))
        if seed:
            make_transforms(Path(root), int(seed[0]))
    else:
        p = argparse.ArgumentParser()
        p.add_argument("binary", type=Path)
        p.add_argument("--rig", type=Path)
        p.add_argument(
            "--stress",
            type=int,
            nargs="?",
            const=5821908,
            metavar="SEED",
            help="compare 18 additional desktop/mobile scene pairs",
        )
        opts = p.parse_args()
        test(opts.binary, opts.rig, opts.stress)
