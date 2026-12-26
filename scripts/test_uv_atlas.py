"""Headless Blender regression tests for tiled and mapped material textures."""

import math
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "blender"), str(ROOT / "scripts")]
import scene_export as export
import scene_materials as materials
from test_blend import check_profile_images


def scalar(data, size, mode, srgb, transform):
    """Reference using complex coordinates and explicit four-corner weights."""
    h, w, _ = data.shape
    u, v, du, dv, tx, ty, angle, sx, sy = transform

    def texel(i, j):
        values = data[j % h, i % w].astype(float)
        if srgb:
            for k, x in enumerate(values[:3]):
                values[k] = x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
        return values

    result = np.empty((size, size, 4), dtype=float)
    for row in range(size):
        for col in range(size):
            point = complex(
                (u + du * (col + 0.5) / size) * sx,
                (v + dv * (size - row - 0.5) / size) * sy,
            )
            point *= complex(math.cos(angle), math.sin(angle))
            x, y = (point.real + tx) * w, (point.imag + ty) * h
            if mode == "Closest":
                result[row, col] = texel(math.floor(x), math.floor(y))
            else:
                i, j = math.floor(x - 0.5), math.floor(y - 0.5)
                a, b = x - 0.5 - i, y - 0.5 - j
                result[row, col] = (
                    (1 - a) * (1 - b) * texel(i, j)
                    + a * (1 - b) * texel(i + 1, j)
                    + (1 - a) * b * texel(i, j + 1)
                    + a * b * texel(i + 1, j + 1)
                )
    return result


def check_sampling():
    data = (np.arange(5 * 7 * 4, dtype=np.float32) * 31 % 256 / 255).reshape(5, 7, 4)
    original = data.copy()
    transform = (-0.2, 0.5, 2.5, 1.25, 0.02, -0.35, 0.741, -1.5, 1.02)
    for color in ("sRGB", "Non-Color"):
        image = SimpleNamespace(
            is_float=False, colorspace_settings=SimpleNamespace(name=color)
        )
        for mode in ("Linear", "Closest"):
            result = materials.sample_pixels(image, data, 7, 5, 35, (transform, mode))
            expected = scalar(data, 35, mode, color == "sRGB", transform)
            np.testing.assert_allclose(result, expected, rtol=0, atol=4e-7)
            np.testing.assert_array_equal(original, data)
        repeated = (*transform[:7], 31.7, -28.8)
        dense = scalar(data, 70, "Linear", color == "sRGB", repeated)
        expected = dense.reshape(35, 2, 35, 2, 4).mean(axis=(1, 3))
        observed = materials.sample_pixels(image, data, 7, 5, 35, (repeated, "Linear"))
        np.testing.assert_allclose(observed, expected, rtol=0, atol=4e-7)


def check_graph(folder):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.active_object
    original = obj.data.uv_layers.active
    for item in original.data:
        item.uv = (item.uv.x * 2 - 0.5, item.uv.y * 1.5)
    mat = bpy.data.materials.new("Tiled glass")
    mat.use_nodes = True
    obj.data.materials.append(mat)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    shader = materials.surface(mat)[1]
    shader.inputs["Transmission Weight"].default_value = 0.5
    tex = nodes.new("ShaderNodeTexImage")
    path = folder / "channels.png"
    seed = bpy.data.images.new("channels", width=4, height=3, alpha=True)
    seed.pixels[:] = np.linspace(0.05, 1, 48, dtype=np.float32)
    seed.filepath_raw = str(path)
    seed.file_format = "PNG"
    seed.save()
    tex.image = bpy.data.images.load(str(path))
    tex.image.alpha_mode = "CHANNEL_PACKED"
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = original.name
    point = nodes.new("ShaderNodeMapping")
    point.inputs["Scale"].default_value = (1, -2, 1)
    links.new(uv.outputs[0], point.inputs[0])
    links.new(point.outputs[0], tex.inputs[0])
    links.new(tex.outputs["Color"], shader.inputs["Base Color"])
    cutoff = nodes.new("ShaderNodeMath")
    cutoff.operation = "LESS_THAN"
    links.new(tex.outputs["Alpha"], cutoff.inputs[0])
    cutoff.inputs[1].default_value = 0.5
    mask = nodes.new("ShaderNodeMath")
    mask.operation = "SUBTRACT"
    mask.inputs[0].default_value = 1
    links.new(cutoff.outputs[0], mask.inputs[1])
    links.new(mask.outputs[0], shader.inputs["Alpha"])
    issues = []
    users = {mat: [obj]}
    tiled, _, bounds = export.unwrap_repeats(users, issues)
    profiles = materials.ProfileImages([(None, 48), (None, 32)], 1)
    for size in (48, 32):
        materials.atlas(
            users, size, folder, issues, tiled, profiles=profiles, bounds=bounds
        )
        pixels = np.fromfile(folder / "atlas.bin", np.uint8).reshape(size, size, 10)
        expected = scalar(
            np.array(tex.image.pixels).reshape(3, 4, 4),
            size - 4,
            "Linear",
            True,
            (-0.5, 0, 2, 1.5, 0, 0, 0, 1, -2),
        )
        alpha = (expected[..., 3] >= 0.5) * 143
        np.testing.assert_array_equal(pixels[2:-2, 2:-2, 3], alpha)
        assert alpha.max() and alpha.min() == 0
        srgb = np.where(
            expected[..., :3] <= 0.0031308,
            12.92 * expected[..., :3],
            1.055 * expected[..., :3] ** (1 / 2.4) - 0.055,
        )
        np.testing.assert_allclose(
            pixels[2:-2, 2:-2, :3], srgb * 255, rtol=0, atol=0.501
        )
    assert not profiles.pending and profiles.remaining == 8 * 1024 * 1024
    assert {item["code"] for item in issues} == {
        "tiled_uv",
        "sampled_uv_texture",
        "approximate_lobe",
    }
    blockers = export.audit("test.blend", users, issues)
    assert "Tiled glass Transmission Weight" in blockers
    for prop, name, value in (
        (tex, "projection", "BOX"),
        (uv, "uv_map", tiled[mat]),
        (point, "vector_type", "NORMAL"),
    ):
        old = getattr(prop, name)
        setattr(prop, name, value)
        with np.testing.assert_raises(NotImplementedError):
            materials.TileImages(32, None, [obj], bounds[mat]).texture(tex)
        setattr(prop, name, old)


def check_bakes():
    """Verify actual Cycles scalar conversion and remapping onto exported UVs."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.active_object
    layers = obj.data.uv_layers
    original = layers.active.name
    render = layers.new(name="Reverse")
    for item in render.data:
        item.uv.x = 1 - item.uv.x
    layers.active = layers[original]
    render.active_render = True
    mat = bpy.data.materials.new("Remapped")
    mat.use_nodes = True
    obj.data.materials.append(mat)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    shader = materials.surface(mat)[1]
    rgb = nodes.new("ShaderNodeRGB")
    rgb.outputs[0].default_value = (0, 1, 0, 1)
    links.new(rgb.outputs[0], shader.inputs["Roughness"])
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.new("Reverse", width=4, height=2, float_buffer=True)
    tex.image.pixels[:] = ([1, 0, 0, 1] * 2 + [0, 0, 1, 1] * 2) * 2
    tex.interpolation = "Closest"
    links.new(tex.outputs["Color"], shader.inputs["Base Color"])
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = render.name
    links.new(uv.outputs[0], tex.inputs[0])
    issues = []
    count = len(nodes)
    tile = materials.evaluate(
        mat, shader, [obj], 32, issues, "", materials.TileImages(32, None, [obj])
    )
    restored = materials.surface(mat)[1]
    assert len(nodes) == count and restored == shader
    assert {item["channel"] for item in issues} == {"Roughness", "Base Color"}
    np.testing.assert_allclose(tile[16, 8, 8], 0.7152, atol=0.002)
    np.testing.assert_allclose(tile[16, 8, :3], (0, 0, 1), atol=0.001)
    np.testing.assert_allclose(tile[16, 24, :3], (1, 0, 0), atol=0.001)
    links.remove(tex.inputs[0].links[0])
    with np.testing.assert_raises(NotImplementedError):
        materials.TileImages(32, None, [obj]).texture(tex)
    for item in layers.active.data:
        item.uv.x *= 2
    _, _, bounds = export.unwrap_repeats({mat: [obj]}, [])
    assert layers.active.name == original and layers["Reverse"].active_render
    with np.testing.assert_raises(NotImplementedError):
        materials.TileImages(32, None, [obj], bounds[mat]).check_uv("")


def check_production(folder):
    """Reopen packed Blender files and compare grouped and single-profile builds."""
    for model, optical in (
        ("StainedGlassLamp", "Transmission Weight"),
        ("GlassBrokenWindow", "Transmission Weight"),
        ("GlassVaseFlowers", "Transmission Weight"),
        ("SheenCloth", "Sheen Weight"),
        ("CarConcept", "Coat Weight"),
    ):
        export.load(ROOT / ".local/production/khronos" / (model + ".glb"), None)
        path = folder / (model + ".blend")
        bpy.ops.file.pack_all()
        bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=False)
        export.load(path, None)
        users = {}
        for obj in bpy.context.view_layer.objects:
            if obj.type == "MESH" and obj.visible_get() and not obj.hide_render:
                for mat in dict.fromkeys(slot.material for slot in obj.material_slots):
                    users.setdefault(mat, []).append(obj)
        issues = []
        tiled, _, bounds = export.unwrap_repeats(users, issues)
        profiles = materials.ProfileImages([(None, 128), (None, 64)], len(users))
        for side, profile in ((128, profiles), (64, profiles), (64, None)):
            diagnostics = list(issues)
            materials.atlas(
                users, side, folder, diagnostics, tiled, profiles=profile, bounds=bounds
            )
            codes = {entry["code"] for entry in diagnostics}
            assert "sampled_uv_texture" in codes and "cycles_bake" not in codes, (
                model,
                diagnostics,
            )
            blockers = export.audit(path, users, diagnostics)
            assert "approximate_lobe " + optical in blockers, (model, blockers)
            if side == 64:
                observed = (folder / "atlas.bin").read_bytes()
                if profile is not None:
                    grouped = observed
                else:
                    assert observed == grouped, model
        print("Verified", model, optical)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    check_profile_images()
    check_sampling()
    check_bakes()
    scratch = ROOT / ".local" / "production" / "atlas27"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as root:
        check_graph(Path(root))
        if "--production" in sys.argv:
            check_production(Path(root))
    print("UV atlas checks passed")
