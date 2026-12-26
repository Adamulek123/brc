"""Multi-angle Cycles inspection. These images never enter the compiler."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).parent))
from cycles_device import configure
from light_fit import studio_rig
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
    meshes = [obj for obj in scene.objects if obj.type == "MESH"]
    center, scale = studio_rig(scene, meshes)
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
