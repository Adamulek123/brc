"""Run in factory-startup Blender. Write reference PNGs and evaluated source meshes only."""
import bpy
import json
import math
import hashlib
import sys
from pathlib import Path
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
CASES = [case for case in json.loads((ROOT / "cases.json").read_text())
         if case.get("generator", "reference") == "reference"]
colors = [(0.08, .53, .86), (.98, .28, .04), (.28, .88, .33)]
add = bpy.ops.mesh


def paint(obj, index, lit=False):
    mat = bpy.data.materials.new("test")
    mat.diffuse_color = (*colors[index], 1)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    shader = nodes.new("ShaderNodeBsdfDiffuse" if lit else "ShaderNodeEmission")
    shader.inputs["Color"].default_value = mat.diffuse_color
    mat.node_tree.links.new(shader.outputs[0], nodes["Material Output"].inputs[0])
    obj.data.materials.append(mat)
    return obj


def drape(fold):
    # Real pinned cloth, initially angled toward the viewer. Advance every physics tick.
    n = 17
    add.primitive_grid_add(x_subdivisions=n-1, y_subdivisions=n-1, size=3.0)
    obj = bpy.context.object
    for v in obj.data.vertices:
        x, y, _ = v.co
        v.co = (x, (y-1.5)*.8, 1.4+(y-1.5)*.6 + .06*math.sin(5*x))
    pin = obj.vertex_groups.new(name="Pins")
    pin.add([v.index for v in obj.data.vertices if v.co.y > -.001
             and (abs(v.co.x) > 1.35 or (not fold and abs(v.co.x)<.2))], 1, 'REPLACE')
    cloth = obj.modifiers.new("Cloth", 'CLOTH')
    cloth.settings.vertex_group_mass = pin.name
    cloth.settings.quality = 5
    paint(obj, int(fold))
    paint(obj, 2)
    for face in obj.data.polygons:
        face.material_index = int(face.index % (n-1) in (1, 7, 8, 14) or face.index // (n-1) in (1, 14))
    return obj


def burst(spray):
    add.primitive_plane_add(size=.55, location=(0,0,-1.25))
    emitter = bpy.context.object
    bpy.ops.object.particle_system_add()
    system = emitter.particle_systems[0]
    system.seed = 17
    ps = system.settings
    ps.count = 40 if spray else 24
    ps.frame_start, ps.frame_end, ps.lifetime = 1, (12 if spray else 3), 28
    ps.normal_factor, ps.factor_random = 5.3, 2.5
    ps.render_type = 'NONE'
    emitter.show_instancer_for_render = False
    return emitter


def scene_for(case):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine = 'CYCLES'
    from pathlib import Path as DevicePath
    import runpy
    runpy.run_path(str(DevicePath(__file__).resolve().parents[0] / 'cycles_device.py'))['configure'](s)
    s.cycles.samples = 4
    s.cycles.use_denoising = False
    s.cycles.max_bounces = 1
    s.render.resolution_x = s.render.resolution_y = 256
    s.render.resolution_percentage = 100
    s.render.image_settings.file_format = 'PNG'
    s.render.image_settings.color_mode = 'RGB'
    s.render.image_settings.color_depth = '8'
    s.render.dither_intensity = 0
    s.view_settings.view_transform = 'Standard'
    s.world = bpy.data.worlds.new("Black")
    s.world.color = (0,0,0)
    bpy.ops.object.camera_add(location=(0,-8,0), rotation=(math.pi/2,0,0))
    s.camera = bpy.context.object
    s.camera.data.angle = math.radians(36)
    name = case["id"]
    group = case["group"]
    objects = []
    emitter = None
    if group == "textures":
        path = ROOT / "assets/Avocado.glb"
        assert hashlib.sha256(path.read_bytes()).hexdigest() == "ccc9c3ce56423720b09399c2351537207cd5a65f859f9e6e2f30922762f3abd4"
        bpy.ops.import_scene.gltf(filepath=str(path))
        obj, = [o for o in s.objects if o.type == 'MESH']
        obj.data.transform(obj.matrix_world)
        obj.parent = None
        obj.matrix_world.identity()
        lo, hi = (Vector([fn(v.co[i] for v in obj.data.vertices) for i in range(3)])
                  for fn in (min,max))
        for v in obj.data.vertices:
            p = (v.co-(lo+hi)/2)*(3.7/max(hi-lo))
            v.co = (p.x, p.y, p.z)
        mat = obj.data.materials[0]
        nodes = mat.node_tree.nodes
        tex = next(n for n in nodes if n.type == 'TEX_IMAGE' and n.image.colorspace_settings.name == 'sRGB')
        shader = nodes.new("ShaderNodeEmission")
        mat.node_tree.links.new(tex.outputs[0], shader.inputs[0])
        mat.node_tree.links.new(shader.outputs[0], next(n for n in nodes if n.type=='OUTPUT_MATERIAL').inputs[0])
        tex.image.scale(256,256)
        (OUT / name).mkdir(exist_ok=True)
        tex.image.save_render(str(OUT / name / "albedo.png"), scene=s)
        objects.append(obj)
    elif group == "cloth":
        objects.append(drape(name == "fold"))
    elif group == "particles":
        emitter = burst(name == "spray")
    elif group == "lighting":
        bpy.ops.object.light_add(type='AREA', location=((-3,-4,4) if name=="key" else (3,.1,3)))
        light = bpy.context.object
        light.rotation_euler = (-light.location).to_track_quat('-Z','Y').to_euler()
        light.data.energy, light.data.shape, light.data.size = 420, 'DISK', 2
        add.primitive_ico_sphere_add(subdivisions=3, radius=1.6)
        objects.append(paint(bpy.context.object, 0, True))
    else:
        add.primitive_cube_add(size=1.9, location=(-.6,0,.2), rotation=(.2,.35,.55))
        objects.append(paint(bpy.context.object, 0))
        add.primitive_ico_sphere_add(subdivisions=2, radius=.84, location=(.86,-1 if name=="overlap" else 1,-.46))
        objects.append(paint(bpy.context.object, 1))
    return s, objects, emitter


def capture(case):
    s, objects, emitter = scene_for(case)
    folder = OUT / case["id"]
    folder.mkdir(parents=True, exist_ok=True)
    for frame in range(1, max(case["frames"])+1):
        s.frame_set(frame)
        if frame not in case["frames"]:
            continue
        particles = []
        if emitter:
            deps = bpy.context.evaluated_depsgraph_get()
            ps = emitter.evaluated_get(deps).particle_systems[0]
            points = [p.location.copy() for p in ps.particles if p.alive_state == 'ALIVE']
            assert points, (case, frame)
            for i, point in enumerate(points):
                add.primitive_ico_sphere_add(subdivisions=1, radius=.085, location=point)
                particles.append(paint(bpy.context.object, 1+i%2))
        deps = bpy.context.evaluated_depsgraph_get()
        meshes = []
        for obj in objects + particles:
            evaluated = obj.evaluated_get(deps)
            mesh = evaluated.to_mesh()
            mesh.calc_loop_triangles()
            meshes.append(dict(colors=[list(mat.diffuse_color[:3]) for mat in obj.data.materials],
                               vertices=[list(evaluated.matrix_world @ v.co) for v in mesh.vertices],
                               triangles=[[*t.vertices, t.material_index] for t in mesh.loop_triangles]))
            if case["group"] == "textures":
                meshes[-1]["uv"] = [[list(mesh.uv_layers.active.data[i].uv) for i in t.loops]
                                     for t in mesh.loop_triangles]
            evaluated.to_mesh_clear()
        stem = folder / str(frame)
        lights = [dict(position=list(o.location), energy=o.data.energy, size=o.data.size)
                  for o in s.objects if o.type == 'LIGHT']
        stem.with_suffix(".json").write_text(json.dumps(dict(meshes=meshes, lights=lights, fov=36, distance=8)))
        s.render.filepath = str(stem.with_suffix(".png"))
        bpy.ops.render.render(write_still=True)
        for obj in particles:
            bpy.data.objects.remove(obj, do_unlink=True)


OUT.mkdir(parents=True, exist_ok=True)
for case in CASES:
    capture(case)
(OUT / "version.txt").write_text(bpy.app.version_string)
