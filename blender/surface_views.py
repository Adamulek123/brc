"""Multi-angle Cycles inspection. These images never enter the compiler."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).parent))
from cycles_device import configure
from scene_export import load


def render(name, root, out):
    scene = load(root / (name + ".glb"), None)
    scene.render.engine = "CYCLES"
    configure(scene)
    scene.cycles.samples = 12
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = True
    scene.render.image_settings.color_mode = "RGBA"
    scene.world = bpy.data.worlds.new("Studio")
    scene.world.color = (0.4, 0.4, 0.4)
    points = [
        o.matrix_world @ Vector(v)
        for o in scene.objects
        if o.type == "MESH"
        for v in o.bound_box
    ]
    lo = Vector(map(min, zip(*points)))
    hi = Vector(map(max, zip(*points)))
    center = (lo + hi) * 0.5
    scale = (hi - lo).length
    for offset, power in [((-0.6, -0.75, 0.9), 50), ((0.8, 0.4, 0.4), 90)]:
        bpy.ops.object.light_add(type="AREA", location=center + Vector(offset) * scale)
        light = bpy.context.object
        light.rotation_euler = (
            (center - light.location).to_track_quat("-Z", "Y").to_euler()
        )
        light.data.size = scale * 0.6
        light.data.energy = scale**2 * power
    bpy.ops.object.camera_add()
    cam = scene.camera = bpy.context.object
    cam.data.angle = math.radians(40)
    cam.data.clip_start = scale * 0.01
    cam.data.clip_end = scale * 10
    cameras = []
    for i, angle in enumerate([-0.65, 0, 0.65]):
        cam.location = (
            center + Vector((math.sin(angle), -math.cos(angle), 0.24)) * scale * 1.52
        )
        cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(out / f"{name}-{i}.png")
        bpy.context.view_layer.update()
        cameras.append([list(row) for row in cam.matrix_world])
        bpy.ops.render.render(write_still=True)
    (out / f"{name}-cameras.json").write_text(json.dumps(cameras))


output, source, *models = sys.argv[sys.argv.index("--") + 1 :]
for model in models:
    render(model, Path(source), Path(output))
