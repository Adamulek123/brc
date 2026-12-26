"""Sample imported glTF armature actions in factory-startup Blender 4.5."""
import hashlib
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_setup import evaluated_mesh, loop_uv, quantized_albedo, setup_render

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets/rigs"
CACHE = ROOT / ".local/rigs/glb"
OUT = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
LOCK = json.loads((ASSETS / "sources.json").read_text())
FOV = 36
DISTANCE = 8


def load_clip(clip, frames):
    name = clip["model"]
    path = CACHE / f"{name}.glb"
    if hashlib.sha256(path.read_bytes()).hexdigest() != LOCK["models"][name]:
        raise ValueError(f"Unexpected digest for {path}")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 24
    bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True)
    obj, = [o for o in scene.objects if o.type == 'MESH']
    armature, = [m.object for m in obj.modifiers if m.type == 'ARMATURE']
    anim = armature.animation_data
    anim.use_nla = False
    anim.action = bpy.data.actions[clip["action"]]
    anim.action_slot, = anim.action.slots
    start, end = anim.action.frame_range
    assert all(start <= f <= end for f in frames)
    return scene, obj


def emission(obj, path, scene):
    mat, = obj.data.materials
    tree = mat.node_tree
    bsdf, = [n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED']
    base = bsdf.inputs["Base Color"]
    color = list(base.default_value[:3])
    image = base.links[0].from_node.image if base.is_linked else None
    tree.nodes.clear()
    shader = tree.nodes.new("ShaderNodeEmission")
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(shader.outputs[0], output.inputs["Surface"])
    if image:
        albedo = quantized_albedo(image, path, scene)
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = albedo
        tree.links.new(tex.outputs["Color"], shader.inputs["Color"])
        return [1, 1, 1]
    shader.inputs["Color"].default_value = (*color, 1)
    return color


def evaluated(obj):
    return obj.evaluated_get(bpy.context.evaluated_depsgraph_get())


def fit_clip(scene, obj, clip, frames):
    rotation = (Matrix.Rotation(math.radians(clip["pitch"]), 4, 'X')
                @ Matrix.Rotation(math.radians(clip["yaw"]), 4, 'Z'))
    points = []
    for frame in frames:
        scene.frame_set(frame)
        pose = evaluated(obj)
        transform = rotation @ pose.matrix_world
        points.extend(transform @ v.co for v in pose.data.vertices)
    # Balance the margins against the four perspective planes over the entire clip.
    depth = (min(p.y for p in points) + max(p.y for p in points)) / 2
    center = Vector((0, depth, 0))
    slope = .88 * math.tan(math.radians(FOV / 2))
    extent = 0
    for axis in (0, 2):
        lo = min(p[axis] + slope * (p.y - depth) for p in points)
        hi = max(p[axis] - slope * (p.y - depth) for p in points)
        center[axis] = (lo + hi) / 2
        extent = max(extent, (hi - lo) / 2)
    scale = Matrix.Scale(DISTANCE * slope / extent, 4)
    # Apply one transform above the imported roots, preserving all skin bind matrices.
    roots = [o for o in scene.objects if not o.parent]
    parent = bpy.data.objects.new("Clip framing", None)
    scene.collection.objects.link(parent)
    for root in roots:
        root.parent = parent
    parent.matrix_world = scale @ Matrix.Translation(-center) @ rotation


def extract(obj, color):
    with evaluated_mesh(evaluated(obj)) as (mesh, source):
        assert 0 < len(source["triangles"]) <= 9000
        source["colors"] = [color]
        if mesh.uv_layers.active:
            uv = loop_uv(mesh)
            assert all(0 <= c <= 1 for tri in uv for pair in tri for c in pair)
            source["uv"] = uv
        return source


def capture(case):
    folder = OUT / case["id"]
    folder.mkdir(parents=True)
    clip = LOCK["clips"][case["id"]]
    frames = case["frames"]
    scene, obj = load_clip(clip, frames)
    fit_clip(scene, obj, clip, frames)
    setup_render(scene, case["samples"], distance=DISTANCE, fov=FOV)
    color = emission(obj, folder / "albedo.png", scene)
    for frame in frames:
        scene.frame_set(frame)
        mesh = extract(obj, color)
        source = dict(meshes=[mesh], lights=[], fov=FOV, distance=DISTANCE)
        data = json.dumps(source, separators=(",", ":"), allow_nan=False)
        assert len(data) < 3_000_000
        (folder / f"{frame}.json").write_text(data)
        scene.render.filepath = str(folder / f"{frame}.png")
        bpy.ops.render.render(write_still=True)


for case in json.loads((ASSETS / "cases.json").read_text()):
    capture(case)
