"""Colored disk lights moving around a torus and a cluster of faceted stones."""
import json
import math
from pathlib import Path
import sys

import bpy

out = Path(sys.argv[sys.argv.index("--") + 1])
add = bpy.ops.mesh


def paint(obj, color):
    mat = bpy.data.materials.new("Stone")
    mat.diffuse_color = (*color, 1)
    mat.use_nodes = True
    tree = mat.node_tree
    shader = tree.nodes.new("ShaderNodeBsdfDiffuse")
    shader.inputs["Color"].default_value = mat.diffuse_color
    tree.links.new(shader.outputs[0], tree.nodes["Material Output"].inputs[0])
    obj.data.materials.append(mat)
    mesh = obj.data
    mesh.calc_loop_triangles()
    return dict(colors=[list(color)],
                vertices=[list(obj.matrix_world @ v.co) for v in mesh.vertices],
                triangles=[[*t.vertices, 0] for t in mesh.loop_triangles])


def capture(name):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine = 'CYCLES'
    from pathlib import Path as DevicePath
    import runpy
    runpy.run_path(str(DevicePath(__file__).resolve().parents[0] / 'cycles_device.py'))['configure'](s)
    s.cycles.samples = 48
    s.cycles.use_denoising = False
    s.cycles.use_adaptive_sampling = False
    s.cycles.max_bounces = 0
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
    meshes = []
    if name == "halo":
        add.primitive_torus_add(major_segments=52, minor_segments=24, major_radius=1.35,
                                minor_radius=.49, rotation=(1.03,.22,-.28))
        meshes.append(paint(bpy.context.object, (.57,.51,.78)))
        add.primitive_ico_sphere_add(subdivisions=3,radius=.61)
        meshes.append(paint(bpy.context.object, (.9,.45,.12)))
    else:
        for location, radius, color in [
                ((.65,.18,.05),1.27,(.47,.66,.82)), ((-.87,-.45,.52),.87,(.79,.4,.65)),
                ((-.62,-.54,-.84),.60,(.35,.8,.55)), ((.23,-1.23,.57),.47,(.86,.55,.18))]:
            add.primitive_ico_sphere_add(subdivisions=3,location=location,radius=radius)
            meshes.append(paint(bpy.context.object,color))
    lights=[]
    for energy, size, color in [(330,2.1,(1.,.53,.29)),(265,1.3,(.25,.58,1.))]:
        bpy.ops.object.light_add(type='AREA')
        light=bpy.context.object
        light.data.energy, light.data.shape, light.data.size = energy, 'DISK', size
        light.data.color=color
        lights.append(light)
    folder=out/name
    folder.mkdir(parents=True,exist_ok=True)
    for frame in [1,6,11,16,21]:
        s.frame_set(frame)
        t=(frame-1)*math.pi/12
        for i,light in enumerate(lights):
            angle=t+i*2.7
            light.location=(4.25*math.cos(angle),-2.5+1.6*math.sin(2*angle),4.25*math.sin(angle))
            light.rotation_euler=(-light.location).to_track_quat('-Z','Y').to_euler()
        data=[dict(position=list(o.location),energy=o.data.energy,size=o.data.size,color=list(o.data.color))
              for o in lights]
        (folder/f"{frame}.json").write_text(json.dumps(dict(meshes=meshes, lights=data, fov=36, distance=8),
                                                      separators=(',',':'),allow_nan=False))
        s.render.filepath=str((folder/f"{frame}.png").resolve())
        bpy.ops.render.render(write_still=True)


for case in ("halo","cluster"):
    capture(case)
