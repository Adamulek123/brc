"""Original geometric counterexamples for live collision and native materials."""

import sys
from pathlib import Path

import bpy
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).parent))
from contact_probe import BASIS, dest, material, sheet


def start():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = 30
    bpy.context.scene.frame_end = 37


def save(name):
    bpy.context.scene.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(dest / (name + ".blend")))


def mesh(name, verts, faces):
    data = bpy.data.meshes.new(name)
    data.from_pydata(verts, [], faces)
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.matrix_world = BASIS.inverted()
    data.materials.append(material("Mint", (0.06, 0.68, 0.39)))
    return obj


start()
# Crossing strips. Every endpoint lies outside the opposite strip.
ribbon = mesh(
    "Ribbon",
    [
        (-1, 0, -0.08),
        (-1, 0, 0.08),
        (1, 0, 0.08),
        (1, 0, -0.08),
        (-0.08, 0.3, -1),
        (-0.08, 0.3, 1),
        (0.08, 0.3, 1),
        (0.08, 0.3, -1),
    ],
    [(0, 1, 2, 3), (4, 5, 6, 7)],
)
pins = ribbon.vertex_groups.new(name="Pins")
pins.add([0, 1, 2, 3], 1, "REPLACE")
mod = ribbon.modifiers.new("Cloth", "CLOTH")
mod.settings.vertex_group_mass = pins.name
mod.collision_settings.use_self_collision = True
mod.collision_settings.self_distance_min = 0.03
save("cross")

start()
sheet("Canvas", False)
verts = [(x / 4, 0.11 * (x / 4) ** 2, z) for x in range(-8, 9) for z in (-1.6, 1.6)]
ramp = mesh("Trough", verts, [(i, i + 1, i + 3, i + 2) for i in range(0, 32, 2)])
ramp.modifiers.new("Obstacle", "COLLISION")
for t, h in [(1, -0.58), (37, 0.18)]:
    ramp.matrix_world = BASIS.inverted() @ Matrix.Translation((0, h, 0))
    ramp.keyframe_insert(data_path="location", frame=t)
save("trough")

start()
cloth = sheet("Sail", False)
bpy.ops.object.armature_add(enter_editmode=True)
rig = bpy.context.object
rig.name = "Carrier"
bone = rig.data.edit_bones[0]
bone.name = "Support"
bone.head = (0, 0, 0)
bone.tail = (0, 1, 0)
bpy.ops.object.mode_set(mode="OBJECT")
rig.matrix_world = BASIS.inverted()
weights = cloth.vertex_groups.new(name="Support")
weights.add(list(range(15)), 1, "REPLACE")
arm = cloth.modifiers.new("Support", "ARMATURE")
arm.object = rig
bpy.context.view_layer.objects.active = cloth
bpy.ops.object.modifier_move_up(modifier=arm.name)
p = rig.pose.bones["Support"]
for t, x, y in [(1, 0, 0), (19, 0.25, 0.35), (37, 0.45, 0.73)]:
    p.location = (x, y, 0)
    p.keyframe_insert(data_path="location", frame=t)
save("sail")

start()
bpy.ops.mesh.primitive_uv_sphere_add()
m = material("Enamel", (0.1, 0.2, 0.3))
bpy.context.object.data.materials.append(m)
nodes = m.node_tree.nodes
a = nodes["Principled BSDF"]
b = nodes.new("ShaderNodeBsdfPrincipled")
b.inputs["Roughness"].default_value = 0.55
b.inputs["Base Color"].default_value = (0.9, 0.6, 0.1, 1)
mix = nodes.new("ShaderNodeMixShader")
mix.inputs[0].default_value = 0.25
link = m.node_tree.links.new
link(a.outputs[0], mix.inputs[1])
link(b.outputs[0], mix.inputs[2])
link(mix.outputs[0], nodes["Material Output"].inputs[0])
save("enamel")
b.inputs["Roughness"].default_value = 0.2
save("different")
mix.inputs[0].default_value = 0
save("endpoint")
link(a.outputs[0], mix.inputs[2])
mix.inputs[0].default_value = 0.35
save("identical")
link(a.outputs[0], nodes["Material Output"].inputs[0])
a.inputs["Base Color"].default_value = (0.3, 0.3, 0.25, 1)
save("equivalent")
