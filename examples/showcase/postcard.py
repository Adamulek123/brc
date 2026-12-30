"""Optional Blender still of the verified mobile tower and pier at rest."""

import hashlib
import json
import sys
from math import radians
from pathlib import Path
from random import Random

import bpy
from mathutils import Matrix, Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from gallery_render import module, setup


def mount(path, info, origin, yaw=0):
    if hashlib.sha256(path.read_bytes()).hexdigest() != info["module_sha256"]:
        raise ValueError(f"Changed module {path}")
    offset = Matrix.Translation(Vector(info["center"]) * info["scale"])
    level = Matrix.Rotation(radians(72), 4, "X")
    module(path, Matrix.Translation(origin) @ Matrix.Rotation(radians(yaw), 4, "Z") @ level @ offset)


def slab(name, color, location, size):
    bpy.ops.mesh.primitive_cube_add(size=1, location=location)
    obj = bpy.context.object
    obj.dimensions = size
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    mat.roughness = 0.32
    obj.data.materials.append(mat)


def postcard(out):
    dest = out / "Postcard.png"
    if dest.exists():
        raise FileExistsError(dest)
    stats = json.loads((out / "result.json").read_bytes())["scenes"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = setup()  # Shared gallery lights and Cycles device configuration.
    scene.cycles.samples = 24
    scene.cycles.use_denoising = True
    scene.render.resolution_x, scene.render.resolution_y = 1080, 720
    scene.render.film_transparent = False
    scene.camera.data.ortho_scale = 7.25
    scene.camera.location = (0, -9, 5.2)
    scene.camera.rotation_euler = (Vector((0, -0.5, 1.28)) - scene.camera.location).to_track_quat("-Z", "Y").to_euler()
    tower, = (out / "original/Mobile").glob("*.rbxmx")
    mount(tower, stats["Mobile"], (0.55, 0, 0))
    mount(out / "runs/Signal/Scene.rbxmx", stats["Signal"], (-1.55, -3.03, 0.23), -9.5)
    slab("Sound", (0.014, 0.24, 0.33), (0, 0, -0.1), (32, 32, 0.2))
    random = Random(4703)
    for _ in range(120):
        x, y = random.uniform(-4, 4), random.uniform(-5, 8)
        slab("Foam", (0.17, 0.65, 0.70), (x, y, random.uniform(0.004, 0.009)),
             (random.uniform(0.06, 0.48), 0.035, 0.006))
    scene.render.filepath = str(dest)
    if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
        raise RuntimeError("Postcard render failed")


if __name__ == "__main__":
    postcard(Path(sys.argv[-1]).resolve())
