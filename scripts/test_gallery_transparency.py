"""Run inside Blender from the checkout to check the showcase coverage and tint.

blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python scripts/test_gallery_transparency.py
"""

import base64
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np

ROOT = Path.cwd()
sys.path[:0] = [
    str(ROOT / "scripts"),
    str(ROOT / "blender"),
]
from gallery_render import maps, setup


def texture(side, data):
    return {"size": side, "rgba": base64.b64encode(data).decode("ascii")}


def check():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = setup()
    scene.render.resolution_x = scene.render.resolution_y = 32
    scene.cycles.samples = 64
    scene.camera.data.ortho_scale = 2
    for light in scene.objects:
        if light.type == "LIGHT":
            light.data.energy = 0
    scene.world.color = (0, 0, 0)
    # Equal emissive colors, independent coverage. With a straight alpha
    # sampler and an unused Alpha socket the left side turns almost black.
    row = bytes([255, 96, 48, 31] * 4 + [255, 96, 48, 255] * 4)
    material = maps(
        {
            "ColorMap": texture(8, row * 8),
            "EmissiveMask": texture(1, bytes([255] * 4)),
        },
        transparency=True,
    )
    bpy.ops.mesh.primitive_plane_add(rotation=scene.camera.rotation_euler)
    bpy.context.object.data.materials.append(material)
    scratch = ROOT / ".local"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as folder:
        scene.render.filepath = str(Path(folder) / "probe.png")
        if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
            raise RuntimeError("Probe render failed")
        image = bpy.data.images.load(scene.render.filepath, check_existing=False)
        image.colorspace_settings.name = "Non-Color"
        image.alpha_mode = "CHANNEL_PACKED"
        pixels = np.array(image.pixels[:]).reshape((32, 32, 4))
    a, b = [pixels[8:24, x : x + 6].mean(axis=(0, 1)) for x in (4, 22)]
    print("Transparency tint check", a, b)
    if (
        abs(a[3] - 31 / 255) > 0.02
        or b[3] < 0.99
        or b[0] < 0.6
        or b[0] - b[2] < 0.2
        or np.max(np.abs(a[:3] - b[:3])) > 0.03
    ):
        raise AssertionError(
            "Coverage must track alpha without dimming the straight tint"
        )


if __name__ == "__main__":
    check()
