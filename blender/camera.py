"""Calibrate camera sampling with an emissive XY plane, without any test assets."""
import bpy, math, sys, numpy as np
from pathlib import Path
from tempfile import TemporaryDirectory
bpy.ops.wm.read_factory_settings(use_empty=True)
s=bpy.context.scene
s.render.engine='CYCLES'
from pathlib import Path as DevicePath
import runpy
runpy.run_path(str(DevicePath(__file__).resolve().parents[0] / 'cycles_device.py'))['configure'](s)
s.cycles.samples=4
s.cycles.use_sample_subset=True
s.cycles.sample_subset_length=1
s.cycles.use_denoising=False
s.cycles.use_adaptive_sampling=True
s.render.resolution_x=s.render.resolution_y=256
s.render.resolution_percentage=100
s.render.image_settings.file_format='OPEN_EXR'
s.render.image_settings.color_depth='32'
bpy.ops.object.camera_add(location=(0,-8,0), rotation=(math.pi/2,0,0))
s.camera=bpy.context.object
s.camera.data.angle=math.radians(36)
bpy.ops.mesh.primitive_plane_add(size=7,rotation=(math.pi/2,0,0))
obj=bpy.context.object
mat=bpy.data.materials.new('probe')
obj.data.materials.append(mat)
mat.use_nodes=True
nodes=mat.node_tree.nodes
shader=nodes.new("ShaderNodeEmission")
tex=nodes.new("ShaderNodeTexCoord")
mat.node_tree.links.new(tex.outputs['Window'],shader.inputs["Color"])
mat.node_tree.links.new(shader.outputs[0],nodes['Material Output'].inputs[0])
out=Path(sys.argv[sys.argv.index("--")+1]).resolve()
out.mkdir(parents=True,exist_ok=True)
points=[]
with TemporaryDirectory(dir=out) as scratch:
    path=Path(scratch) / 'probe.exr'
    s.render.filepath=str(path)
    for i in range(4):
        s.cycles.sample_offset=i
        bpy.ops.render.render(write_still=True)
        img=bpy.data.images.load(str(path),check_existing=False)
        pixels=np.array(img.pixels[:]).reshape(256,256,4)[::-1,:,:2]
        bpy.data.images.remove(img)
        pixels[:,:,1]=1-pixels[:,:,1]
        xy=pixels*256-np.mgrid[0:256,0:256][::-1].transpose(1,2,0)
        points.append(xy)
# Four XY pairs per pixel, measured relative to pixel centers. No colors.
offsets = np.stack(points,axis=2) - 0.5
assert abs(offsets).max() < 1.51
np.rint(offsets*84).astype('i1').tofile(out / "cycles4.bin")
