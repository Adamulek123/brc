"""Generate a small original Blender loop with a held pose for the motion challenge."""
import sys
import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.fps = 30
scene.frame_start, scene.frame_end = 2, 17
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, -1))
bpy.context.object.name = "Pedestal"
bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=10, radius=0.4)
lamp = bpy.context.object
lamp.name = "Signal"
for frame, x, z in [(2, 0, 0), (5, 1, 1), (8, 1, 1), (11, 0, 2), (14, -1, 1), (17, 0, 0)]:
    lamp.location = (x, 0, z)
    lamp.keyframe_insert(data_path="location", frame=frame)
scene.frame_set(8)
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])
