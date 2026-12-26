"""Offline radiance probes for static scenes under a fixed light rig."""

import math

import bpy
from cycles_device import configure
from mathutils import Vector


def studio_rig(scene, meshes):
    # Same world-space light specification as the Cycles evaluation studio.
    points = [o.matrix_world @ Vector(v) for o in meshes for v in o.bound_box]
    lo = Vector(map(min, zip(*points)))
    hi = Vector(map(max, zip(*points)))
    center = (lo + hi) * 0.5
    scale = (hi - lo).length
    scene.world = bpy.data.worlds.new("Studio")
    scene.world.color = (0.4, 0.4, 0.4)
    for offset, power in [((-0.6, -0.75, 0.9), 50), ((0.8, 0.4, 0.4), 90)]:
        bpy.ops.object.light_add(type="AREA", location=center + Vector(offset) * scale)
        light = bpy.context.object
        light.rotation_euler = (
            (center - light.location).to_track_quat("-Z", "Y").to_euler()
        )
        light.data.size = scale * 0.6
        light.data.energy = scale**2 * power
    return center, scale


def probes(scene, materials, meshes, layer, side, out, basis, origin, scale):
    center, diagonal = studio_rig(scene, meshes)
    scene.render.engine = "CYCLES"
    configure(scene)
    scene.cycles.samples = 24
    scene.cycles.use_denoising = False
    scene.render.use_persistent_data = True
    scene.render.bake.view_from = "ACTIVE_CAMERA"
    bpy.ops.object.camera_add()
    cam = scene.camera = bpy.context.object
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    image = bpy.data.images.new("Probe", side, side, float_buffer=True)
    image.colorspace_settings.name = "Linear Rec.709"
    for m in materials:
        nodes = m.node_tree.nodes
        node = nodes.new("ShaderNodeTexImage")
        node.image = image
        nodes.active = node
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.dither_intensity = 0
    count = 32
    locations = []
    for i in range(count):
        theta = (i + 0.5) * math.tau / count
        cam.location = (
            center + Vector((math.sin(theta), -math.cos(theta), 0.25)) * diagonal * 1.5
        )
        cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        locations.append(list(((basis @ cam.location) - Vector(origin)) * float(scale)))
        if "FINISHED" not in bpy.ops.object.bake(
            type="COMBINED",
            uv_layer=layer,
            margin=6,
            margin_type="EXTEND",
            use_clear=True,
            use_selected_to_active=False,
        ):
            raise ValueError("Light probe bake failed")
        image.save_render(filepath=str(out / f"probe-{i}.png"), scene=scene)
    return locations
