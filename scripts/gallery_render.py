"""Blender side of gallery.py. Render the original and the three final packets."""

import base64
import json
import sys
from math import radians
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "blender")]
from cycles_device import configure
from mobile_views import packet
from production_colors import compare

BASIS = Matrix.Rotation(radians(-72), 4, "X") @ Matrix.Rotation(radians(-28), 4, "Z")


def setup():
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    configure(scene)
    scene.cycles.samples = 32
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 2
    scene.cycles.seed = 7
    scene.render.resolution_x = scene.render.resolution_y = 448
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.render.film_transparent = True
    scene.render.dither_intensity = 0
    scene.view_settings.view_transform = "AgX"
    scene.world = bpy.data.worlds.new("Fill")
    scene.world.color = (0.50, 0.53, 0.60)
    for position, width, power, tint in (
        ((-4, -4, 5), 4, 530, (1, 0.91, 0.84)),
        ((4, -2, 1), 2, 225, (0.77, 0.88, 1)),
        ((2, 3, 5), 3, 800, (1, 0.89, 0.74)),
    ):
        bpy.ops.object.light_add(type="AREA", location=position)
        light = bpy.context.object
        light.rotation_euler = (-light.location).to_track_quat("-Z", "Y").to_euler()
        light.data.energy = power
        light.data.size = width
        light.data.color = tint
    bpy.ops.object.camera_add(location=(0, -9, 0), rotation=(radians(90), 0, 0))
    scene.camera = bpy.context.object
    scene.camera.data.type = "ORTHO"
    return scene


def maps(packet_maps, *, transparency=False):
    material = bpy.data.materials.new("Decoded surface")
    material.use_nodes = True
    tree = material.node_tree
    bsdf = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    targets = {
        "ColorMap": "Base Color",
        "RoughnessMap": "Roughness",
        "MetalnessMap": "Metallic",
        "NormalMap": "Normal",
        "EmissiveMask": "Emission Strength",
    }
    for key, entry in packet_maps.items():
        side = entry["size"]
        rgba = np.frombuffer(base64.b64decode(entry["rgba"], validate=True), np.uint8)
        pixels = rgba.reshape(side, side, 4)[::-1].astype(np.float32) / 255
        image = bpy.data.images.new(key, width=side, height=side, alpha=True)
        image.colorspace_settings.name = "sRGB" if key == "ColorMap" else "Non-Color"
        image.pixels.foreach_set(pixels.ravel())
        image.update()
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        node.extension = "EXTEND"
        output = node.outputs["Color"]
        if key == "NormalMap":
            normal = tree.nodes.new("ShaderNodeNormalMap")
            tree.links.new(output, normal.inputs["Color"])
            output = normal.outputs["Normal"]
        elif key == "ColorMap":
            # Consuming alpha separately keeps Cycles from folding opacity
            # into RGB. Preserve the historical opaque benchmark by default.
            if transparency:
                tree.links.new(node.outputs["Alpha"], bsdf.inputs["Alpha"])
            # The compiler packs one shared tint plus a grayscale emissive mask.
            tree.links.new(output, bsdf.inputs["Emission Color"])
        tree.links.new(output, bsdf.inputs[targets[key]])
    return material


def module(path, orientation, *, transparency=False):
    data = packet(path)
    material = maps(data["maps"], transparency=transparency)
    for part in data["parts"]:
        (pose,) = part["poses"]
        points = np.frombuffer(base64.b64decode(pose, validate=True), "<i2").reshape(
            -1, 6
        )
        faces = np.array(part["levels"][0]).reshape(-1, 3)
        mesh = bpy.data.meshes.new("Decoded")
        mesh.from_pydata(
            (points[:, :3] / 16383.0).tolist(), [], faces.tolist(), shade_flat=False
        )
        mesh.update()
        layer = mesh.uv_layers.new()
        uv = np.array(part["uv"], dtype=np.float32)[faces]
        uv[..., 1] = 1 - uv[..., 1]
        layer.data.foreach_set("uv", uv.ravel())
        mesh.normals_split_custom_set_from_vertices(
            [Vector(row).normalized() for row in points[:, 3:] / 32767.0]
        )
        obj = bpy.data.objects.new(part["name"], mesh)
        bpy.context.scene.collection.objects.link(obj)
        mesh.materials.append(material)
        obj.matrix_world = orientation


def source(path, orientation):
    if bpy.ops.import_scene.gltf(filepath=str(path)) != {"FINISHED"}:
        raise ValueError(f"Failed to import {path}")
    bpy.context.view_layer.update()
    world = [
        (o, BASIS @ o.matrix_world)
        for o in bpy.context.scene.objects
        if o.type == "MESH"
    ]
    xyz = [matrix @ v.co for obj, matrix in world for v in obj.data.vertices]
    lo, hi = (Vector([op(p[i] for p in xyz) for i in range(3)]) for op in (min, max))
    factor = 3.65 / max(hi - lo)
    normalize = Matrix.Scale(factor, 4) @ Matrix.Translation(-(lo + hi) / 2)
    for obj, matrix in world:
        obj.parent = None
        obj.matrix_world = orientation @ normalize @ matrix
    # Fit the shared camera using only the source.
    projected = [(orientation @ normalize) @ p for p in xyz]
    return 2 * max(max(abs(p.x), abs(p.z)) for p in projected) / 0.90


def main(folder):
    specs = json.loads((folder / "jobs.json").read_text())
    source_costs = {}
    for item in specs:
        model = item["model"]
        orientation = (
            Matrix.Rotation(radians(model["pitch"]), 4, "X")
            @ Matrix.Rotation(radians(model["yaw"]), 4, "Z")
            @ BASIS.inverted()
        )
        for row in item["jobs"]:
            row["scoring"] = compare(row, None)
        captures = [(model["name"] + "_original", item["jobs"][0]["source"])]
        for job in item["jobs"]:
            captures.append((job["id"], job["module"]))
            if "intermediate" in job:
                captures.append((job["id"] + "_raw", job["intermediate"]))
        for i, (tag, path) in enumerate(captures):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = setup()
            if i == 0:
                scale = source(path, orientation)
                images = {
                    n.image
                    for m in bpy.data.materials
                    if m.use_nodes
                    for n in m.node_tree.nodes
                    if n.type == "TEX_IMAGE" and n.image
                }
                source_costs[model["name"]] = sum(
                    4 * im.size[0] * im.size[1] for im in images
                )
            elif Path(path).suffix == ".glb":
                source(path, orientation)
            else:
                module(path, orientation)
            scene.camera.data.ortho_scale = scale
            scene.render.filepath = str(folder / (tag + ".png"))
            if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
                raise RuntimeError(f"Render failed for {tag}")
    report = {
        "colors": {r["id"]: r["scoring"] for item in specs for r in item["jobs"]},
        "blender": bpy.app.version_string,
        "source_rgba_bytes": source_costs,
    }
    (folder / "scores.json").write_text(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]))
