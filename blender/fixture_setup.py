"""Shared setup and evaluated geometry for offline benchmark generators."""
from contextlib import contextmanager
import math

import bpy
from mathutils import Matrix, Vector

from cycles_device import configure


def setup_render(scene, samples, *, bounces=0, adaptive=False, distance=8, fov=36):
    scene.render.engine = 'CYCLES'
    configure(scene)
    scene.cycles.samples = samples
    if adaptive is not None:  # None preserves Blender's factory policy.
        scene.cycles.use_adaptive_sampling = adaptive
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = bounces
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '8'
    scene.render.dither_intensity = 0
    scene.view_settings.view_transform = 'Standard'
    scene.world = bpy.data.worlds.new("Black")
    scene.world.color = (0, 0, 0)
    bpy.ops.object.camera_add(location=(0, -distance, 0), rotation=(math.pi / 2, 0, 0))
    scene.camera = bpy.context.object
    scene.camera.data.angle = math.radians(fov)


def stage_camera(scene, stage, label):
    camera = bpy.data.cameras.new(label)
    camera.angle = 0.6283185307179586
    scene.camera = bpy.data.objects.new("Camera", camera)
    scene.collection.objects.link(scene.camera)
    scene.camera.matrix_world = Matrix(stage["basis"]).inverted() @ Matrix.Translation(
        Vector(stage["center"]) + Vector((0, 0, 8 / stage["scale"]))
    )


def fit_poses(poses, points, *, distance=8, fov=36):
    # One scale for all views. Require |x|, |z| <= slope * (distance + y).
    slope = .88 * math.tan(math.radians(fov / 2))
    extent = max(max(abs(x), abs(z)) - slope * y
                 for pose in poses for x, y, z in (pose @ p for p in points))
    scale = Matrix.Scale(distance * slope / extent, 4)
    return [scale @ pose for pose in poses]


def emission(hex_rgb):
    def linear(v):
        return v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4

    mat = bpy.data.materials.new(hex_rgb)
    mat.diffuse_color = (*[linear(v/255) for v in bytes.fromhex(hex_rgb)], 1)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    shader = nodes.new("ShaderNodeEmission")
    shader.inputs["Color"].default_value = mat.diffuse_color
    mat.node_tree.links.new(shader.outputs[0], nodes["Material Output"].inputs[0])
    return mat


def quantized_albedo(image, path, scene):
    # Read back the quantized RGB file so both renderers receive the same pixels.
    assert image.colorspace_settings.name == 'sRGB'
    image.scale(512, 512)
    image.save_render(str(path), scene=scene)
    return bpy.data.images.load(str(path))


@contextmanager
def evaluated_mesh(pose):
    try:
        mesh = pose.to_mesh()
        mesh.calc_loop_triangles()
        yield mesh, dict(vertices=[list(pose.matrix_world @ v.co) for v in mesh.vertices],
                         triangles=[[*t.vertices, t.material_index] for t in mesh.loop_triangles])
    finally:
        pose.to_mesh_clear()


def loop_uv(mesh):
    corners = mesh.uv_layers.active.data
    return [[list(corners[i].uv) for i in t.loops] for t in mesh.loop_triangles]


def colored_mesh(pose, *, materials=None, textured=False):
    with evaluated_mesh(pose) as (mesh, geometry):
        if materials is None:
            materials = mesh.materials
        source = dict(colors=[list(mat.diffuse_color[:3]) for mat in materials], **geometry)
        if textured:
            source["uv"] = loop_uv(mesh)
        return source
