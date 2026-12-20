"""Headless Blender 4.5 GLB reduction for scripts/mobile_compare.py."""

import sys

import bpy


def main(source, output, triangles, target):
    if bpy.app.version[:2] != (4, 5):
        raise RuntimeError("Expected Blender 4.5")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=source):
        raise RuntimeError("GLB import failed")
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    count = sum(len(obj.data.loop_triangles) for obj in meshes)
    if count != int(triangles) or not count:
        raise ValueError(f"Imported {count} triangles, expected {triangles}")
    for obj in meshes:
        modifier = obj.modifiers.new("Mobile", "DECIMATE")
        modifier.decimate_type = "COLLAPSE"
        modifier.ratio = min(1.0, int(target) / count)
        modifier.use_collapse_triangulate = True
    status = bpy.ops.export_scene.gltf(
        filepath=output, export_format="GLB", export_apply=True, export_animations=False
    )
    if "FINISHED" not in status:
        raise RuntimeError("GLB export failed")


if __name__ == "__main__":
    main(*sys.argv[sys.argv.index("--") + 1 :])
