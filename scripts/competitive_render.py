"""Independent Cycles reimport of the original and each directly produced GLB."""

import hashlib
import json
import struct
import sys
import traceback
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
from cycles_device import configure

DIRECTIONS = [(1, -2, 1), (-2, 1, 1), (1, 2, -1)]


def duplicate_faces(data):
    """Blender validates imported meshes and removes repeated index triples."""
    size = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20 : 20 + size])
    pending = list(doc["scenes"][doc.get("scene", 0)]["nodes"])
    duplicates = 0
    while pending:
        node = doc["nodes"][pending.pop()]
        pending.extend(node.get("children", []))
        if "mesh" not in node:
            continue
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            if "indices" not in prim:
                continue
            acc = doc["accessors"][prim["indices"]]
            view = doc["bufferViews"][acc["bufferView"]]
            if "sparse" in acc or "byteStride" in view:
                raise ValueError("unexpected index layout")
            fmt = "<3" + {5121: "B", 5123: "H", 5125: "I"}[acc["componentType"]]
            offset = 28 + size + view.get("byteOffset", 0) + acc.get("byteOffset", 0)
            count = acc["count"] // 3
            raw = data[offset : offset + struct.calcsize(fmt) * count]
            unique = {tuple(sorted(face)) for face in struct.iter_unpack(fmt, raw)}
            duplicates += count - len(unique)
    return duplicates


def load(path, costs):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != costs["sha256"]:
        raise ValueError(f"GLB changed: {path}")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    configure(scene)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(path)):
        raise ValueError("import failed")
    meshes = [o for o in scene.objects if o.type == "MESH"]
    for obj in scene.objects:
        if obj.type == "LIGHT":
            obj.hide_render = True
    imported = sum(len(o.data.loop_triangles) for o in meshes)
    removed = costs["triangles"] - imported
    if removed and (not imported or removed != duplicate_faces(data)):
        raise ValueError(f"unexplained triangle count change on import: {removed}")
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.render.film_transparent = True
    scene.view_settings.view_transform = "Standard"
    scene.render.use_persistent_data = True
    scene.cycles.samples = 32
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.cycles.seed = 13
    scene.world = bpy.data.worlds.new("Fill")
    scene.world.color = (0.55, 0.55, 0.55)
    sun = bpy.data.lights.new("Key", "SUN")
    sun.energy = 2.0
    key = bpy.data.objects.new("Key", sun)
    key.rotation_euler = Vector((-1, 2, -3)).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(key)
    cam = bpy.data.cameras.new("Camera")
    cam.type = "ORTHO"
    scene.camera = bpy.data.objects.new("Camera", cam)
    scene.collection.objects.link(scene.camera)
    bpy.context.view_layer.update()
    return scene, meshes, removed


def framing(meshes):
    corners = [o.matrix_world @ Vector(v) for o in meshes for v in o.bound_box]
    lo = Vector(tuple(map(min, zip(*corners))))
    hi = Vector(tuple(map(max, zip(*corners))))
    return dict(center=list((lo + hi) / 2), diameter=(hi - lo).length)


def render(scene, frame, output):
    camera = scene.camera
    span = frame["diameter"]
    camera.data.ortho_scale = 1.06 * span
    camera.data.clip_start = 0.01 * span
    camera.data.clip_end = 10 * span
    output.mkdir(parents=True)
    for i, direction in enumerate(DIRECTIONS):
        delta = Vector(direction).normalized() * (2 * span)
        camera.location = Vector(frame["center"]) + delta
        camera.rotation_euler = (-delta).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(output / f"{i}.png")
        if "FINISHED" not in bpy.ops.render.render(write_still=True):
            raise RuntimeError("render failed")


def main(root):
    if bpy.app.version[:2] != (4, 5):
        raise ValueError("Expected Blender 4.5")
    report = json.loads((root / "builds.json").read_bytes())
    for model in report["models"]:
        folder = root / model["asset"]
        info = dict(directions=DIRECTIONS, errors={}, removed_duplicates={})
        for method, row in model["rows"].items():
            if row["status"] != "built":
                continue
            try:
                scene, meshes, removed = load(folder / row["file"], row["costs"])
                info["removed_duplicates"][method] = removed
                if method == "original":
                    info.update(framing(meshes), device=scene.cycles.device)
                render(scene, info, folder / "images" / method)
            except Exception:
                info["errors"][method] = traceback.format_exc()
                if method == "original":
                    break
        (folder / "camera.json").write_text(json.dumps(info, indent=2), encoding="utf8")
        print("Rendered", model["asset"], info["errors"], flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[-1]).resolve())
