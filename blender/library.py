"""Build the pinned glTF turntables in factory-startup Blender, with -- OUT."""
import hashlib
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
ASSETS = ROOT / "assets/library"
CACHE = ROOT / ".local/library/glb"
FOV = 36
DISTANCE = 8


def load_scene(model):
    path = CACHE / (model["name"] + ".glb")
    if hashlib.sha256(path.read_bytes()).hexdigest() != model["sha256"]:
        raise ValueError(f"Unexpected GLB digest for {path}")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(path))
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    from pathlib import Path as DevicePath
    import runpy
    runpy.run_path(str(DevicePath(__file__).resolve().parents[0] / 'cycles_device.py'))['configure'](scene)
    scene.cycles.samples = 32
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 0
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '8'
    scene.render.dither_intensity = 0
    scene.view_settings.view_transform = 'Standard'
    scene.world = bpy.data.worlds.new("Black")
    scene.world.color = (0, 0, 0)
    bpy.ops.object.camera_add(location=(0, -DISTANCE, 0), rotation=(math.pi / 2, 0, 0))
    scene.camera = bpy.context.object
    scene.camera.data.angle = math.radians(FOV)
    return scene, [o for o in scene.objects if o.type == 'MESH']


def use_albedo(objects, path, scene):
    # All four imports use a single shared base color, including the three-part lamp.
    mat, = {o.data.materials[0] for o in objects}
    tree = mat.node_tree
    bsdf = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
    image = bsdf.inputs["Base Color"].links[0].from_node.image
    assert image.colorspace_settings.name == 'sRGB'
    image.scale(512, 512)
    image.save_render(str(path), scene=scene)

    # Read back the quantized RGB file so both renderers receive the same pixels.
    tree.nodes.clear()
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(path))
    shader = tree.nodes.new("ShaderNodeEmission")
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(tex.outputs["Color"], shader.inputs["Color"])
    tree.links.new(shader.outputs[0], output.inputs["Surface"])


def turntable(objects, model, frames):
    # Bake the entire node hierarchy before centering, preserving part offsets.
    points = []
    for obj in objects:
        obj.data.transform(obj.matrix_world)
        obj.parent = None
        points.extend(v.co.copy() for v in obj.data.vertices)
    lo, hi = (Vector([fn(p[i] for p in points) for i in range(3)]) for fn in (min, max))
    center = (lo + hi) / 2
    tilt = Matrix.Rotation(math.radians(model["pitch"]), 4, 'X')
    poses = [tilt @ Matrix.Rotation(math.radians(model["yaw"] + 55 * (f - 1)), 4, 'Z')
             @ Matrix.Translation(-center) for f in frames]
    # One scale for all views. Require |x|, |z| <= slope * (distance + y).
    slope = .88 * math.tan(math.radians(FOV / 2))
    extent = max(max(abs(x), abs(z)) - slope * y
                 for pose in poses for x, y, z in (pose @ p for p in points))
    scale = Matrix.Scale(DISTANCE * slope / extent, 4)
    return [scale @ pose for pose in poses]


def extract(obj, deps):
    evaluated = obj.evaluated_get(deps)
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        corners = mesh.uv_layers.active.data
        uv = [[list(corners[i].uv) for i in t.loops] for t in mesh.loop_triangles]
        assert len(mesh.materials) == 1 and uv
        assert all(0 <= c <= 1 for tri in uv for pair in tri for c in pair)
        return dict(vertices=[list(evaluated.matrix_world @ v.co) for v in mesh.vertices],
                    triangles=[[*t.vertices, t.material_index] for t in mesh.loop_triangles],
                    colors=[[1, 1, 1]], uv=uv)
    finally:
        evaluated.to_mesh_clear()


def capture(case, model):
    folder = OUT / case["id"]
    folder.mkdir(parents=True, exist_ok=True)
    scene, objects = load_scene(model)
    use_albedo(objects, folder / "albedo.png", scene)
    poses = turntable(objects, model, case["frames"])
    for frame, pose in zip(case["frames"], poses):
        scene.frame_set(frame)
        for obj in objects:
            obj.matrix_world = pose
        deps = bpy.context.evaluated_depsgraph_get()
        meshes = [extract(obj, deps) for obj in objects]
        assert 0 < sum(len(m["triangles"]) for m in meshes) < 9000
        source = dict(meshes=meshes, lights=[], fov=FOV, distance=DISTANCE)
        data = json.dumps(source, separators=(",", ":"), allow_nan=False)
        assert len(data) < 3_000_000
        (folder / f"{frame}.json").write_text(data)
        scene.render.filepath = str(folder / f"{frame}.png")
        bpy.ops.render.render(write_still=True)


models = json.loads((ASSETS / "sources.json").read_text())["models"]
for case in json.loads((ASSETS / "cases.json").read_text()):
    capture(case, models[case["id"]])
