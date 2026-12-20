"""Original animated rig and independent Cycles sun references."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).parent))
from cycles_device import configure


def lamp(name, kind, position, energy, color):
    bpy.ops.object.light_add(type=kind, location=position)
    obj = bpy.context.object
    obj.name = name
    light = obj.data
    light.energy = energy
    light.color = color
    obj.rotation_euler = (-obj.location).to_track_quat("-Z", "Y").to_euler()
    return obj


def build(root):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    configure(s)
    s.render.fps = 24
    s.world = bpy.data.worlds.new("Black")
    s.world.color = (0, 0, 0)
    colors = [
        (0.65, 0.12, 0.04),
        (0.08, 0.38, 0.65),
        (0.67, 0.66, 0.55),
        (0.12, 0.45, 0.17),
        (0.65, 0.36, 0.1),
        (0.34, 0.09, 0.43),
    ]
    for i, c in enumerate(colors):
        bpy.ops.mesh.primitive_uv_sphere_add(
            segments=24,
            ring_count=14,
            radius=0.525,
            location=(1.3 * (i % 3 - 1), 0, 0.62 if i < 3 else -0.62),
        )
        obj = bpy.context.object
        bpy.ops.object.shade_smooth()
        mat = bpy.data.materials.new(f"Finish{i}")
        mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        bsdf.inputs["Base Color"].default_value = (*c, 1)
        bsdf.inputs["Metallic"].default_value = [0, 0, 0.2, 0, 1, 0.4][i]
        bsdf.inputs["Roughness"].default_value = [0.9, 0.55, 0.42, 0.75, 0.32, 0.6][i]
        obj.data.materials.append(mat)
    point = lamp("Key", "POINT", (-1.6, -1.7, 0.45), 25, (1, 0.32, 0.08))
    point.data.use_custom_distance = True
    point.data.cutoff_distance = 6
    for frame, x, power in [(1, -1.6, 25), (25, 1.6, 65)]:
        point.location.x = x
        point.keyframe_insert("location", frame=frame)
        point.data.energy = power
        point.data.keyframe_insert("energy", frame=frame)
    spot = lamp("Spot", "SPOT", (1, -2, 1.2), 56, (0.07, 0.42, 1))
    spot.data.spot_size = math.radians(65)
    area = lamp("Panel", "AREA", (-0.5, -2, 1.6), 45, (0.3, 1, 0.18))
    area.data.shape = "RECTANGLE"
    area.data.size = 2
    area.data.size_y = 0.5
    sun = lamp("Day", "SUN", (1, -1, 1), 2, (1, 1, 1))
    s.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(root / "rig.blend"))
    for obj in [point, spot, area]:
        obj.hide_render = True
    render(root, s, sun, (0, -8, 0), json.loads(sys.argv[-1]))
    # Render each local light in isolation on the same six materials.
    # Disable F-curves for the manual intensity override after the motion.
    sun.hide_render = True
    s.camera.location = (0, -8, 0)
    s.camera.rotation_euler = (math.pi / 2, 0, 0)
    for step, source in (
        ("warm", point),
        ("moved", point),
        ("spot", spot),
        ("area", area),
        ("cool", point),
        ("dim", point),
    ):
        s.frame_set(25 if step == "moved" else 1)
        for obj in [point, spot, area]:
            obj.hide_render = obj != source
        if step == "cool":
            point.data.color = (0.08, 0.32, 1)
        if step == "dim":
            point.data.animation_data_clear()
            point.data.energy *= 0.2
        s.render.filepath = str(root / (step + ".png"))
        bpy.ops.render.render(write_still=True)


def render(root, s, sun, camera, states):
    s.render.engine = "CYCLES"
    s.cycles.samples = 48
    s.cycles.use_denoising = False
    s.cycles.max_bounces = 0
    s.render.film_transparent = True
    s.render.resolution_x = s.render.resolution_y = 256
    s.render.resolution_percentage = 100
    s.render.image_settings.file_format = "PNG"
    s.render.image_settings.color_mode = "RGBA"
    s.view_settings.view_transform = "Standard"
    bpy.ops.object.camera_add(location=camera, rotation=(math.pi / 2, 0, 0))
    s.camera = bpy.context.object
    s.camera.data.angle = math.radians(36)
    sun.data.angle = math.radians(0.53)
    for name, (clock, latitude, brightness) in states.items():
        if name in {"oblique", "cross"}:
            s.camera.location = Vector((0.45, -1, 0.38)).normalized() * 8
            s.camera.rotation_euler = (
                (-s.camera.location).to_track_quat("-Z", "Y").to_euler()
            )
        else:
            s.camera.location = camera
            s.camera.rotation_euler = (math.pi / 2, 0, 0)
        # Roblox sun declination and geographic latitude, mapped to Blender Z-up.
        t = math.radians((12 - clock) * 15)
        lat = math.radians(latitude - 23.5)
        direction = Vector(
            (math.sin(t) * math.cos(lat), -math.sin(lat), math.cos(t) * math.cos(lat))
        )
        sun.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
        sun.data.energy = brightness * math.pi * 0.5
        s.render.filepath = str(root / (name + ".png"))
        bpy.ops.render.render(write_still=True)


def models(root, states):
    from scene_export import load

    plan = json.loads((root / "relight.json").read_bytes())
    for job in plan["jobs"]:
        if job["tier"] != "desktop" or job["rig"]:
            continue
        name = job["model"]
        s = load(Path(".local/surfaces") / (name + ".glb"), None)
        configure(s)
        s.world = bpy.data.worlds.new("Black")
        s.world.color = (0, 0, 0)
        sun = lamp("Day", "SUN", (1, -1, 1), 2, (1, 1, 1))
        stage = json.loads(
            (
                root.with_name(root.name + "-" + job["module"]) / "stage/scene.brcstage"
            ).read_bytes()
        )
        center = Matrix(stage["basis"]).inverted() @ Vector(stage["center"])
        camera = center + Vector((0, -8 / stage["scale"], 0))
        render(
            root,
            s,
            sun,
            camera,
            {name + "-" + k: states[k] for k in ("day", "east", "west")},
        )


if "models" in sys.argv:
    models(Path(sys.argv[-2]), json.loads(sys.argv[-1]))
else:
    build(Path(sys.argv[-2]))
