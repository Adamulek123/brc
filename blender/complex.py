"""Full detail Cycles oracle vs a separate triangle-budgeted export."""
import hashlib
import json
import math
from pathlib import Path
import runpy
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(sys.argv[sys.argv.index('--') + 1]).resolve()
PACK = ROOT / 'assets/complex'
SOURCES = json.loads((PACK / 'sources.json').read_text())['models']
configure = runpy.run_path(str(ROOT / 'blender/cycles_device.py'))['configure']
LIGHT = Vector((-.4, -.6, .7)).normalized()
BUDGET = 8600


def load(model):
    path = ROOT / '.local/complex' / (model['name'] + '.glb')
    if hashlib.sha256(path.read_bytes()).hexdigest() != model['sha256']:
        raise ValueError(f'Bad source digest for {path}')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(path))
    scene = bpy.context.scene
    bpy.context.view_layer.update()
    objects = [o for o in scene.objects if o.type == 'MESH']
    if model['name'] == 'TrafficCone':
        for o in objects:
            o.hide_render = o.name != 'Cone Normal'
        objects = [o for o in objects if not o.hide_render]
    matrices = [o.matrix_world.copy() for o in objects]
    for o, matrix in zip(objects, matrices):
        o.parent = None
        o.data = o.data.copy()
        o.data.transform(matrix)
        o.matrix_world = Matrix.Identity(4)
        o.data.update()
    scene.render.engine = 'CYCLES'
    configure(scene)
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
    bpy.ops.object.camera_add(location=(0, -8, 0), rotation=(math.pi / 2, 0, 0))
    scene.camera = bpy.context.object
    scene.camera.data.angle = math.radians(36)
    return scene, objects


def emission(mat):
    tree = mat.node_tree
    tree.nodes.clear()
    emit = tree.nodes.new("ShaderNodeEmission")
    dest = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(emit.outputs[0], dest.inputs["Surface"])
    return tree, emit


def base_color(mat):
    nodes = mat.node_tree.nodes
    socket = next(n for n in nodes if n.type == 'BSDF_PRINCIPLED').inputs['Base Color']
    images = [n.image for n in nodes if n.type == 'TEX_IMAGE' and n.image.colorspace_settings.name == 'sRGB']
    image = socket.links[0].from_node.image if socket.is_linked and socket.links[0].from_node.type == 'TEX_IMAGE' else None
    if socket.is_linked and not image and images:
        image = images[0]
    return np.array(socket.default_value[:3]), image


def atlas(scene, objects, folder):
    # Repack each object's UVs into a padded tile. The same quantized map
    # feeds the original high-poly render and the independently decimated export.
    grid = math.ceil(math.sqrt(len(objects)))
    side = 512
    step = side // grid
    atlas = np.ones((side, side, 4), dtype=np.float32)
    for i, o in enumerate(objects):
        mat, = o.data.materials
        color, image = base_color(mat)
        if image:
            image.scale(step, step)
            tile = np.empty(step * step * 4, dtype=np.float32)
            image.pixels.foreach_get(tile)
            rgb = tile.reshape(step, step, 4)[:, :, :3]
        else:
            rgb = color
        x, y = (i % grid) * step, (i // grid) * step
        atlas[y:y + step, x:x + step, :3] = rgb
        uv = o.data.uv_layers.active or o.data.uv_layers.new()
        for loop in uv.data:
            u, v = loop.uv if image else (.5, .5)
            assert 0 <= u <= 1 and 0 <= v <= 1
            loop.uv = ((x + .5 + u * (step - 1)) / side, (y + .5 + v * (step - 1)) / side)
    merged = bpy.data.images.new('atlas', width=side, height=side, float_buffer=True)
    merged.pixels.foreach_set(atlas.ravel())
    path = str(folder / 'albedo.png')
    merged.save_render(path, scene=scene)
    img = bpy.data.images.load(path)
    for mat in {o.data.materials[0] for o in objects}:
        tree, emit = emission(mat)
        node = tree.nodes.new('ShaderNodeTexImage')
        node.image = img
        tree.links.new(node.outputs['Color'], emit.inputs['Color'])


def normal_study(objects):
    # A two-sided directional field reveals folds, seams and silhouette loss.
    # Cycles evaluates continuous normals. Export samples each triangle once.
    colors = {}
    for mat in {o.data.materials[0] for o in objects}:
        color, image = base_color(mat)
        if image:
            image.scale(16, 16)
            color = color * np.array(image.pixels[:]).reshape(-1, 4)[:, :3].mean(axis=0)
        color = np.maximum(color, .015)
        color = color / max(color.max(), .05) * .75
        colors[mat.name] = Vector(color)
        tree, emit = emission(mat)
        emit.inputs['Color'].default_value = (*color, 1)
        normal = tree.nodes.new('ShaderNodeNewGeometry').outputs['Normal']
        dot = tree.nodes.new('ShaderNodeVectorMath')
        dot.operation = 'DOT_PRODUCT'
        dot.inputs[1].default_value = LIGHT
        tree.links.new(normal, dot.inputs[0])
        absolute = tree.nodes.new('ShaderNodeMath')
        absolute.operation = 'ABSOLUTE'
        tree.links.new(dot.outputs['Value'], absolute.inputs[0])
        field = tree.nodes.new('ShaderNodeMath')
        field.operation = 'MULTIPLY_ADD'
        field.inputs[1].default_value = .72
        field.inputs[2].default_value = .28
        tree.links.new(absolute.outputs[0], field.inputs[0])
        tree.links.new(field.outputs[0], emit.inputs['Strength'])
    return colors


def views(objects, frames):
    points = [v.co.copy() for o in objects for v in o.data.vertices]
    lo, hi = (Vector([fn(p[i] for p in points) for i in range(3)]) for fn in (min, max))
    poses = [Matrix.Rotation(math.radians(10 + 7 * (f % 3)), 4, 'X')
             @ Matrix.Rotation(math.radians(24 + (f - 1) * 67), 4, 'Z')
             @ Matrix.Translation(-(lo + hi) / 2) for f in frames]
    slope = .88 * math.tan(math.radians(18))
    extent = max(max(abs(x), abs(z)) - slope * y for pose in poses for x, y, z in (pose @ p for p in points))
    return [Matrix.Scale(8 * slope / extent, 4) @ pose for pose in poses]


def snapshot(mesh, pose, colors):
    mesh.calc_loop_triangles()
    faces, palette, uv = [], [], []
    rotation = pose.to_3x3().normalized()
    for t in mesh.loop_triangles:
        faces.append([*t.vertices, len(palette)])
        if colors:
            n = sum((mesh.corner_normals[i].vector for i in t.loops), Vector()).normalized()
            factor = .28 + .72 * abs(LIGHT.dot(rotation @ n))
            palette.append(list(colors[mesh.materials[t.material_index].name] * factor))
        else:
            uv.append([list(mesh.uv_layers.active.data[i].uv) for i in t.loops])
    result = dict(vertices=[list(pose @ v.co) for v in mesh.vertices],
                  triangles=faces, colors=palette or [[1, 1, 1]])
    if uv:
        result['uv'] = uv
    return result


def render_ordered(scene, path):
    # HIP can schedule different samples of a pixel concurrently. Preserve all
    # 32 rays and accumulate scene-linear samples in a fixed order in float64.
    scene.cycles.use_sample_subset = True
    scene.cycles.sample_subset_length = 1
    scene.render.use_persistent_data = True
    scene.render.image_settings.file_format = 'OPEN_EXR'
    scene.render.image_settings.color_depth = '32'
    scene.render.image_settings.exr_codec = 'NONE'
    tmp = path.with_suffix('.exr')
    scene.render.filepath = str(tmp)
    total = np.zeros(256 * 256 * 4, dtype=np.float64)
    values = np.empty_like(total, dtype=np.float32)
    for i in range(scene.cycles.samples):
        scene.cycles.sample_offset = i
        bpy.ops.render.render(write_still=True)
        image = bpy.data.images.load(str(tmp), check_existing=False)
        image.pixels.foreach_get(values)
        total += values
        bpy.data.images.remove(image)
    tmp.unlink()
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_depth = '8'
    image = bpy.data.images.new('resolved', width=256, height=256, float_buffer=True)
    image.pixels.foreach_set((total / scene.cycles.samples).astype(np.float32))
    image.save_render(str(path), scene=scene)
    bpy.data.images.remove(image)


def generate(case):
    model = SOURCES[case['id']]
    folder = OUT / case['id']
    folder.mkdir(parents=True, exist_ok=False)
    scene, objects = load(model)
    colors = None
    if model['mode'] == 'normal':
        colors = normal_study(objects)
    else:
        atlas(scene, objects, folder)
    poses = views(objects, case['frames'])
    count = sum(len(o.data.polygons) for o in objects)
    for o in objects:
        if count > BUDGET:
            # glTF often splits vertices at UV/normal seams. Restore adjacency
            # before simplifying, exclusively on the export path.
            if colors:
                weld = o.modifiers.new('join seams', 'WELD')
                weld.merge_threshold = max(o.dimensions) * .000002
                weld.show_render = False
            mod = o.modifiers.new('export budget', 'DECIMATE')
            mod.ratio = BUDGET / count
            mod.use_collapse_triangulate = True
            mod.show_render = False
    deps = bpy.context.evaluated_depsgraph_get()
    meshes = [bpy.data.meshes.new_from_object(o.evaluated_get(deps)) for o in objects]
    if colors:
        for mesh in meshes:
            mesh.shade_smooth()
    for f, pose in zip(case['frames'], poses):
        for o in objects:
            o.matrix_world = pose
        packets = [snapshot(m, pose, colors) for m in meshes]
        triangles = sum(len(m['triangles']) for m in packets)
        assert 0 < triangles < 10000, triangles
        print('EXPORT', case['id'], f, count, triangles, flush=True)
        data = dict(meshes=packets, lights=[], fov=36, distance=8)
        (folder / f'{f}.json').write_text(json.dumps(data, separators=(',', ':'), allow_nan=False))
        render_ordered(scene, folder / f'{f}.png')


for case in json.loads((PACK / 'cases.json').read_text()):
    generate(case)
