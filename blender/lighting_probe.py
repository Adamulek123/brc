"""Original opaque two-object lighting challenge and independent camera render."""

import json
import runpy
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector


def build(dest):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, -0.12))
    ground = bpy.context.object
    ground.scale = (1.9, 1.9, 0.12)
    material = bpy.data.materials.new("Stone")
    material.use_nodes = True
    node = material.node_tree.nodes["Principled BSDF"]
    node.inputs["Base Color"].default_value = (0.51, 0.28, 0.1, 1)
    node.inputs["Roughness"].default_value = 0.9
    ground.data.materials.append(material)
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=48, ring_count=32, radius=1, location=(0, 0, 1)
    )
    obj = bpy.context.object
    bpy.ops.object.shade_smooth()
    m = bpy.data.materials.new("Layered")
    m.use_nodes = True
    nodes = m.node_tree.nodes
    link = m.node_tree.links.new
    a = nodes["Principled BSDF"]
    a.inputs["Base Color"].default_value = (0.01, 0.26, 0.45, 1)
    a.inputs["Coat Weight"].default_value = 0.28
    a.inputs["Coat Roughness"].default_value = 0.5
    a.inputs["Sheen Weight"].default_value = 0.18
    b = nodes.new("ShaderNodeBsdfDiffuse")
    b.inputs["Color"].default_value = (0.85, 0.13, 0.025, 1)
    checker = nodes.new("ShaderNodeTexChecker")
    checker.inputs["Scale"].default_value = 4
    mix = nodes.new("ShaderNodeMixShader")
    link(checker.outputs["Fac"], mix.inputs[0])
    link(a.outputs[0], mix.inputs[1])
    link(b.outputs[0], mix.inputs[2])
    link(mix.outputs[0], nodes["Material Output"].inputs[0])
    obj.data.materials.append(m)
    bpy.ops.object.light_add(type="AREA", location=(-2, -2.5, 4))
    light = bpy.context.object
    light.data.energy = 360
    light.data.size = 3
    light.rotation_euler = (-light.location).to_track_quat("-Z", "Y").to_euler()
    bpy.ops.wm.save_as_mainfile(filepath=str(dest / "lit.blend"))
    # Single Principled root with camera-dependent color, no extension flags.
    a.inputs["Coat Weight"].default_value = 0
    a.inputs["Sheen Weight"].default_value = 0
    fresnel = nodes.new("ShaderNodeFresnel")
    link(fresnel.outputs[0], a.inputs["Base Color"])
    link(a.outputs[0], nodes["Material Output"].inputs[0])
    bpy.ops.wm.save_as_mainfile(filepath=str(dest / "fresnel.blend"))


def render(dest, stage):
    bpy.ops.wm.open_mainfile(
        filepath=str(dest / "lit.blend"), load_ui=False, use_scripts=False
    )
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    runpy.run_path(str(Path(__file__).with_name("cycles_device.py")))["configure"](
        scene
    )
    scene.cycles.samples = 64
    scene.cycles.use_denoising = False
    scene.view_settings.view_transform = "Standard"
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.dither_intensity = 0
    camera = bpy.data.cameras.new("Original materials")
    camera.angle = 0.6283185307179586
    scene.camera = bpy.data.objects.new("Camera", camera)
    scene.collection.objects.link(scene.camera)
    scene.camera.matrix_world = Matrix(stage["basis"]).inverted() @ Matrix.Translation(
        Vector(stage["center"]) + Vector((0, 0, 8 / stage["scale"]))
    )
    scene.render.filepath = str(dest / "lit-reference.png")
    bpy.ops.render.render(write_still=True)


args = sys.argv[sys.argv.index("--") + 1 :]
dest = Path(args[0])
if len(args) == 1:
    build(dest)
else:
    render(dest, json.loads(Path(args[1]).read_text()))
