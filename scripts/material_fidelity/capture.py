"""Blender-only worker. Imports the original GLB or the exact verified result."""

import json
import sys
import time
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.dont_write_bytecode = True


def load(path, gallery, module_to_world):
    if path.suffix == ".rbxmx":
        gallery.module(path, module_to_world, transparency=True)
    else:
        if bpy.ops.import_scene.gltf(filepath=str(path)) != {"FINISHED"}:
            raise RuntimeError(f"Failed to load {path}")
        bpy.context.view_layer.update()
        # Keep both GLBs in authored meters, including optical path length.
        # Only the packet needs BRC's normalization reversed. Its origin
        # and scale come exclusively from the source, never the candidate.
        if module_to_world is None:
            xyz = [
                gallery.BASIS @ o.matrix_world @ v.co
                for o in bpy.context.scene.objects
                if o.type == "MESH"
                for v in o.data.vertices
            ]
            lo, hi = (Vector([op(p[i] for p in xyz) for i in range(3)]) for op in (min, max))
            module_to_world = (
                gallery.BASIS.inverted()
                @ Matrix.Translation((lo + hi) / 2)
                @ Matrix.Scale(max(hi - lo) / 3.65, 4)
            )
    bpy.context.view_layer.update()
    triangles = []
    for obj in bpy.context.scene.objects:
        if obj.type == "MESH":
            mesh = obj.data
            mesh.calc_loop_triangles()
            points = np.array([obj.matrix_world @ v.co for v in mesh.vertices])
            triangles.append(points[[list(t.vertices) for t in mesh.loop_triangles]])
    return module_to_world, np.concatenate(triangles)


def world_setup(scene):
    # Keep environment lighting fixed. Only eye rays, including transmission
    # paths, see the changing card. Transparent BSDF paths retain ray type.
    scene.world.use_nodes = True
    tree = scene.world.node_tree
    tree.nodes.clear()
    light_path = tree.nodes.new("ShaderNodeLightPath")
    visible = tree.nodes.new("ShaderNodeMath")
    visible.operation = "MAXIMUM"
    for i, ray in enumerate(("Is Camera Ray", "Is Transmission Ray")):
        tree.links.new(light_path.outputs[ray], visible.inputs[i])
    mix = tree.nodes.new("ShaderNodeMixRGB")
    tree.links.new(visible.outputs[0], mix.inputs[0])
    bg = tree.nodes.new("ShaderNodeBackground")
    tree.links.new(mix.outputs[0], bg.inputs["Color"])
    output = tree.nodes.new("ShaderNodeOutputWorld")
    tree.links.new(bg.outputs[0], output.inputs["Surface"])
    return mix.inputs[1], mix.inputs[2]


def capture(job, config, gallery, mobile, module_to_world):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = gallery.setup()  # calls cycles_device.configure(scene) after reset
    n = config["size"]
    scene.render.resolution_x = scene.render.resolution_y = n
    scene.render.film_transparent = False
    scene.render.use_persistent_data = True
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.image_settings.color_depth = "32"
    scene.cycles.samples = config["samples"]
    scene.cycles.seed = config["seed"]
    scene.cycles.max_bounces = 12
    scene.cycles.transmission_bounces = 10
    scene.cycles.transparent_max_bounces = 12
    scene.camera.data.ortho_scale = config["width"]
    fill, card = world_setup(scene)
    lamps = [(o.data, o.data.energy) for o in scene.objects if o.type == "LIGHT"]
    module_to_world, triangles = load(Path(job["path"]), gallery, module_to_world)
    audit = {
        "triangles": len(triangles),
        "device": scene.cycles.device,
        "blender": bpy.app.version_string,
        "nodes": {
            m.name: sorted(node.type for node in m.node_tree.nodes)
            for m in bpy.data.materials
            if m.use_nodes and m.users
        },
    }
    work = Path(job["folder"])
    work.mkdir()
    for view, direction in config["views"].items():
        scene.camera.location = Vector(direction).normalized() * 10
        scene.camera.rotation_euler = (-scene.camera.location).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        axes = np.array(scene.camera.matrix_world)[:3, :2] * n / config["width"]
        if np.max(np.abs(triangles @ axes)) >= n / 2 - 2:
            raise ValueError(f"{view} clipped geometry")
        offset = (mobile.SIZE - n) // 2
        mask = mobile.silhouette(triangles, axes)[offset : offset + n, offset : offset + n]
        np.save(work / (view + ".npy"), mask[::-1])
        for light, value in config["backgrounds"].items():
            if light == "unlit" and job["case"] not in config["unlit_cases"]:
                continue
            for lamp, power in lamps:
                lamp.energy = 0 if light == "unlit" else power * 0.28
            fill.default_value = (0, 0, 0, 1) if light == "unlit" else (0.17, 0.17, 0.17, 1)
            card.default_value = (value, value, value, 1)
            path = work / f"{view}-{light}.exr"
            scene.render.filepath = str(path)
            if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
                raise RuntimeError(f"Failed to render {path}")
            image = bpy.data.images.load(str(path), check_existing=False)
            try:
                if tuple(image.size) != (n, n):
                    raise ValueError("Wrong render size")
                pixels = np.empty(n * n * 4, dtype=np.float32)
                image.pixels.foreach_get(pixels)
                np.save(path.with_suffix(".npy"), pixels.reshape(n, n, 4)[::-1, :, :3])
            finally:
                bpy.data.images.remove(image)
    return audit, module_to_world


def main(spec):
    config = json.loads(spec.read_bytes())
    sys.path[:0] = [str(Path(config["repo"]) / "scripts"), str(Path(config["repo"]) / "blender")]
    import gallery_render
    import mobile_views

    transforms = {}
    for job in config["jobs"]:
        start = time.monotonic()
        result, transforms[job["case"]] = capture(
            job, config, gallery_render, mobile_views, transforms.get(job["case"])
        )
        result.update(seconds=time.monotonic() - start)
        Path(job["folder"], "capture.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]))
