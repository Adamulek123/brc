"""Original regression scene for procedural baking, alpha, modifier and emitter evaluation."""

import runpy
import sys
from pathlib import Path

import bpy

if not __debug__:
    raise RuntimeError("Run scene_probe without -O so regression checks are enabled")

dest = Path(sys.argv[-1])
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.frame_end = 24
bpy.ops.mesh.primitive_grid_add(
    x_subdivisions=22, y_subdivisions=22, size=2, location=(0, 0, 1.3)
)
cloth = bpy.context.object
cloth.name = "Silk ]]> żółć"
pins = cloth.vertex_groups.new(name="pins")
pins.add([v.index for v in cloth.data.vertices if v.co.y > 0.98], 1, "REPLACE")
sim = cloth.modifiers.new("Cloth", "CLOTH")
sim.settings.vertex_group_mass = pins.name
sim.settings.quality = 5
mat = bpy.data.materials.new("Woven")
mat.use_nodes = True
nodes = mat.node_tree.nodes
checker = nodes.new("ShaderNodeTexChecker")
checker.inputs["Color1"].default_value = (0.05, 0.2, 0.9, 1)
checker.inputs["Color2"].default_value = (1, 0.45, 0.04, 1)
checker.inputs["Scale"].default_value = 8
mat.node_tree.links.new(
    checker.outputs[0], nodes["Principled BSDF"].inputs["Base Color"]
)
cloth.data.materials.append(mat)

bpy.ops.mesh.primitive_uv_sphere_add(
    segments=24, ring_count=14, radius=0.55, location=(0, 0, 0.4)
)
ball = bpy.context.object
ball.modifiers.new("Collider", "COLLISION")
glass = bpy.data.materials.new("Tint")
glass.use_nodes = True
p = glass.node_tree.nodes["Principled BSDF"]
p.inputs["Base Color"].default_value = (0.1, 0.8, 0.42, 1)
p.inputs["Alpha"].default_value = 0.56
p.inputs["Metallic"].default_value = 0.78
p.inputs["Roughness"].default_value = 0.18
ball.data.materials.append(glass)
bpy.ops.mesh.primitive_ico_sphere_add(
    subdivisions=1, radius=0.1, location=(-1.3, -0.25, 0.25)
)
obj = bpy.context.object
bpy.ops.object.particle_system_add()
emitter = obj.particle_systems[0].settings
emitter.count = 42
emitter.frame_start = 1
emitter.frame_end = 14
emitter.lifetime = 10
emitter.normal_factor = 0.5
emitter.particle_size = 0.042
emitter.effector_weights.gravity = 0
emitter.object_align_factor = (0, 0, 2)
scene.frame_set(1)
bpy.ops.wm.save_as_mainfile(filepath=str(dest / "motion.blend"))
bpy.ops.export_scene.gltf(
    filepath=str(dest / "motion.gltf"),
    export_format="GLTF_SEPARATE",
    export_animations=False,
)


def check_reloaded_uvs():
    # Reload so adding the bake layer must grow the on-disk layer array.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    layers = bpy.context.object.data.uv_layers
    render = layers.active.name
    for loop in layers.active.data:
        loop.uv = (0.75, 0.5)
    layers.active = layers.new(name="Input")
    for loop in layers.active.data:
        loop.uv = (0.25, 0.5)
    layers[render].active_render = True
    path = str(dest / "uv.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False)
    cube = bpy.context.scene.objects["Cube"]
    layers = cube.data.uv_layers
    assert layers.active.name == "Input" and not layers.active.active_render
    original = [tuple(loop.uv) for loop in layers.active.data]
    mat = bpy.data.materials.new("Implicit UV")
    mat.use_nodes = True
    cube.data.materials.append(mat)
    tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.new("Red and blue", width=2, height=1, float_buffer=True)
    tex.image.pixels[:] = [1, 0, 0, 1, 0, 0, 1, 1]
    tex.interpolation = "Closest"
    color = mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"]
    mat.node_tree.links.new(tex.outputs["Color"], color)
    exporter = runpy.run_path(str(Path(__file__).with_name("scene_export.py")))
    target = exporter["unwrap_static"]([cube], 512)
    layers = cube.data.uv_layers
    assert layers.active.name == target and layers[render].active_render
    assert [tuple(loop.uv) for loop in layers["Input"].data] == original
    from scene_materials import bake

    pixels = bake(mat, [cube], color, 32, False, target)
    assert pixels[..., 2].max() > 0.99 and pixels[..., 0].max() < 0.01


check_reloaded_uvs()
