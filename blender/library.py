"""Build the pinned glTF turntables in factory-startup Blender, with -- OUT."""
import hashlib
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_setup import evaluated_mesh, fit_poses, loop_uv, quantized_albedo, setup_render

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
    setup_render(scene, 32, distance=DISTANCE, fov=FOV)
    return scene, [o for o in scene.objects if o.type == 'MESH']


def use_albedo(objects, path, scene):
    # All four imports use a single shared base color, including the three-part lamp.
    mat, = {o.data.materials[0] for o in objects}
    tree = mat.node_tree
    bsdf = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
    image = bsdf.inputs["Base Color"].links[0].from_node.image
    albedo = quantized_albedo(image, path, scene)
    tree.nodes.clear()
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = albedo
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
    return fit_poses(poses, points, distance=DISTANCE, fov=FOV)


def extract(obj, deps):
    with evaluated_mesh(obj.evaluated_get(deps)) as (mesh, source):
        uv = loop_uv(mesh)
        assert len(mesh.materials) == 1 and uv
        assert all(0 <= c <= 1 for tri in uv for pair in tri for c in pair)
        return dict(**source, colors=[[1, 1, 1]], uv=uv)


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
