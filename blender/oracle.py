"""Independent evaluation only. Render the original imported geometry and node colors."""

import hashlib
import json
import runpy
import sys
import traceback
from collections import defaultdict
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).parent))
from scene_export import export
from scene_materials import surface


def cull(scene):
    """Cycles ignores the viewport's material backface flag on emission.

    Explicitly remove backfaces for the reference camera. When a sheet has
    two coincident polygons with opposite winding, each side owns its own
    shading. Leaving both sides visible makes the ray hit order undefined.
    """
    bpy.context.view_layer.update()
    for obj in list(scene.objects):
        if obj.type != "MESH":
            continue
        if obj.data.users > 1:
            obj.data = obj.data.copy()
        mesh = bmesh.new()
        mesh.from_mesh(obj.data)
        position = (
            obj.matrix_world.inverted_safe() @ scene.camera.matrix_world.translation
        )
        groups = defaultdict(list)
        for face in mesh.faces:
            groups[tuple(sorted(tuple(v.co) for v in face.verts))].append(face)
        remove = []
        for faces in groups.values():
            for face in faces:
                mat = (
                    obj.material_slots[face.material_index].material
                    if obj.material_slots
                    else None
                )
                paired = any(
                    face.normal.dot(other.normal) < -0.99999 for other in faces
                )
                if (paired or (mat and mat.use_backface_culling)) and face.normal.dot(
                    position - face.verts[0].co
                ) < 0:
                    remove.append(face)
        if remove:
            bmesh.ops.delete(mesh, geom=remove, context="FACES_ONLY")
            mesh.to_mesh(obj.data)
        mesh.free()


def reference(stage, out):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    runpy.run_path(str(Path(__file__).with_name("cycles_device.py")))["configure"](
        scene
    )
    scene.cycles.samples = 4
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 0
    scene.view_settings.view_transform = "Standard"
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.dither_intensity = 0
    scene.world = None
    camera = bpy.data.cameras.new("Reference")
    camera.angle = 0.6283185307179586
    scene.camera = bpy.data.objects.new("Camera", camera)
    scene.collection.objects.link(scene.camera)
    scene.camera.matrix_world = Matrix(stage["basis"]).inverted() @ Matrix.Translation(
        Vector(stage["center"]) + Vector((0, 0, 8 / stage["scale"]))
    )
    cull(scene)
    for mat in bpy.data.materials:
        output, node = surface(mat)
        if not node or node.type != "BSDF_PRINCIPLED":
            continue
        tree = mat.node_tree
        unlit = tree.nodes.new("ShaderNodeEmission")
        color = node.inputs["Base Color"]
        if color.is_linked:
            tree.links.new(color.links[0].from_socket, unlit.inputs[0])
        else:
            unlit.inputs[0].default_value = color.default_value
        alpha = node.inputs["Alpha"]
        result = unlit.outputs[0]
        if alpha.is_linked or alpha.default_value < 1:
            scene.cycles.samples = 32
            mix = tree.nodes.new("ShaderNodeMixShader")
            transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
            if alpha.is_linked:
                tree.links.new(alpha.links[0].from_socket, mix.inputs[0])
            else:
                mix.inputs[0].default_value = alpha.default_value
            tree.links.new(transparent.outputs[0], mix.inputs[1])
            tree.links.new(result, mix.inputs[2])
            result = mix.outputs[0]
        tree.links.new(result, output.inputs["Surface"])
    scene.render.filepath = str(out / "reference.png")
    bpy.ops.render.render(write_still=True)


root = Path(sys.argv[-1])
for i, digest in enumerate(json.loads((root / "sources.json").read_text())):
    out = root / str(i)
    out.mkdir()
    try:
        record = export(root.parent / (digest + ".glb"), out, [1], 128)
        reference(record, out)
        manifest = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in out.iterdir()
            if p.is_file()
        }
        (out / "integrity.json").write_text(
            json.dumps({"source": digest, "files": manifest}, sort_keys=True)
        )
    except Exception:  # noqa: BLE001 - record individual failures and finish the full batch
        (out / "error.txt").write_text(traceback.format_exc(), encoding="utf8")
    (root / "progress").write_text(str(i + 1))
