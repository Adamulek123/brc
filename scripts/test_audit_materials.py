"""Run with blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P scripts/test_audit_materials.py."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "blender"))
import light_fit
import material_audit
import scene_materials as materials


class MaterialTests(unittest.TestCase):
    def setUp(self):
        if not bpy.app.background:
            self.fail("Use a fresh background Blender process")
        bpy.ops.mesh.primitive_plane_add()
        self.obj = bpy.context.object
        self.mat = bpy.data.materials.new("Test")
        self.mat.use_nodes = True
        self.obj.data.materials.append(self.mat)
        self.nodes = self.mat.node_tree.nodes
        self.link = self.mat.node_tree.links.new
        _, self.shader = materials.surface(self.mat)
        self.images = materials.TileImages(2, None, [self.obj])
        self.issues = []
        self.api = SimpleNamespace(
            ops=Mock(wraps=bpy.ops), data=bpy.data, context=bpy.context
        )

    def evaluate(self):
        return materials.evaluate(
            self.mat, self.shader, [self.obj], 2, self.issues, "", self.images
        )

    def multiply(self):
        mix = self.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        result = next(s for s in mix.outputs if s.enabled)
        self.link(result, self.shader.inputs["Base Color"])
        a, b = [s for s in mix.inputs if s.enabled and s.type == "RGBA"]
        return mix, a, b

    def test_plain_uv_guards(self):
        tex = self.nodes.new("ShaderNodeTexImage")
        with self.assertRaises(NotImplementedError):
            self.images.texture(tex)
        tex.image = bpy.data.images.new("Color", 2, 2)
        self.assertEqual(self.images.texture(tex).shape, (2, 2, 4))
        tex.projection = "BOX"
        with self.assertRaises(NotImplementedError):
            self.images.texture(tex)
        tex.projection = "FLAT"
        tex.mute = True
        with self.assertRaises(NotImplementedError):
            self.images.texture(tex)

    def test_mix_clamps(self):
        mix, a, b = self.multiply()
        factor = self.nodes.new("ShaderNodeMath")
        factor.operation = "SUBTRACT"
        factor.inputs[0].default_value = 2
        factor.inputs[1].default_value = 0
        self.link(factor.outputs[0], mix.inputs[0])
        a.default_value = (1, 1, 1, 1)
        b.default_value = (0.75, 0.25, 1, 1)
        for clamp, result, expected in [
            (True, False, (0.75, 0.25, 1)),
            (False, False, (0.5, -0.5, 1)),
            (False, True, (0.5, 0, 1)),
        ]:
            mix.clamp_factor, mix.clamp_result = clamp, result
            np.testing.assert_array_equal(self.evaluate()[0, 0, :3], expected)

    def test_normal_basis(self):
        layers = self.obj.data.uv_layers
        name = layers.active.name
        other = layers.new(name="Render")
        layers.active = layers[name]
        other.active_render = True
        uv = self.nodes.new("ShaderNodeUVMap")
        uv.uv_map = name
        tex = self.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.new("Normals", 2, 2)
        normal = self.nodes.new("ShaderNodeNormalMap")
        self.link(uv.outputs[0], tex.inputs[0])
        self.link(tex.outputs[0], normal.inputs["Color"])
        self.link(normal.outputs[0], self.shader.inputs["Normal"])
        with patch.object(materials, "bake", return_value=np.ones(4)) as bake:
            self.evaluate()
            bake.assert_called_once()
            self.assertTrue(bake.call_args.args[4])
            normal.uv_map = name
            self.evaluate()
            bake.assert_called_once()

    def test_muted_surfaces(self):
        self.shader.mute = True
        self.assertIn(
            self.mat.name + " muted BSDF_PRINCIPLED",
            material_audit.audit("test.blend", [self.mat], []),
        )
        mix = self.nodes.new("ShaderNodeMixShader")
        for socket in list(mix.inputs)[1:]:
            self.link(self.shader.outputs[0], socket)
        self.shader = mix
        self.evaluate()
        self.assertEqual(
            [i["code"] for i in self.issues],
            ["fallback_surface", "fallback_surface", "flattened_mix"],
        )
        self.issues.clear()
        mix.mute = True
        self.evaluate()
        self.assertEqual([i["code"] for i in self.issues], ["fallback_surface"])

    def test_profile_diagnostics(self):
        self.shader.inputs["IOR"].default_value = 1.25
        blockers = material_audit.source_blockers("test.blend", [self.mat])
        first = [{"code": "approximate_lobe", "channel": "Coat Weight"}]
        self.assertEqual(
            material_audit.audit_issues(blockers, first),
            sorted([self.mat.name + " IOR", "approximate_lobe Coat Weight"]),
        )
        self.assertEqual(material_audit.audit_issues(blockers, []), [self.mat.name + " IOR"])

    def test_discarded_sampling(self):
        _, a, b = self.multiply()
        tex = self.nodes.new("ShaderNodeTexImage")
        with tempfile.TemporaryDirectory() as folder:
            seed = bpy.data.images.new("Seed", 2, 2)
            seed.filepath_raw = str(Path(folder) / "tile.png")
            seed.file_format = "PNG"
            seed.save()
            tex.image = bpy.data.images.load(seed.filepath_raw)
            tex.image.alpha_mode = "CHANNEL_PACKED"
            self.images.bounds = ((0, 0), (2, 2))
            self.link(tex.outputs[0], a)
            unsupported = self.nodes.new("ShaderNodeRGB")
            self.link(unsupported.outputs[0], b)
            with patch.object(materials, "bake", return_value=np.zeros(4)) as bake:
                self.evaluate()
                bake.assert_called_once()
                self.assertTrue(self.images)
                self.assertFalse(self.images.sampled)
                self.link(tex.outputs["Alpha"], self.shader.inputs["Alpha"])
                self.evaluate()
                self.assertTrue(self.images.sampled)
                self.mat.node_tree.links.remove(self.shader.inputs["Alpha"].links[0])
                self.evaluate()
                self.assertTrue(self.images.sampled)

    def test_shared_graph_budget(self):
        prev = None
        for _ in range(12):
            node = self.nodes.new("ShaderNodeMath")
            node.operation = "MULTIPLY"
            if prev:
                self.link(prev, node.inputs[0])
                self.link(prev, node.inputs[1])
            prev = node.outputs[0]
        self.link(prev, self.shader.inputs["Roughness"])
        with patch.object(materials, "bake", return_value=np.ones(4)) as bake:
            self.evaluate()
            bake.assert_called_once()
            self.assertEqual(self.issues[0]["channel"], "Roughness")

    def test_combined_without_surface(self):
        self.nodes.remove(self.shader)
        count = len(self.nodes)
        self.api.ops.object.bake.return_value = {"FINISHED"}
        with patch.object(materials, "bpy", self.api), tempfile.TemporaryDirectory() as out:
            tiles = materials.atlas(
                {self.mat: [self.obj]}, 2, Path(out), [], {self.mat: ""}, combined=True
            )
        self.assertEqual(
            tiles, [{"name": self.mat.name, "rect": [0, 0, 2], "double_sided": True}]
        )
        self.assertEqual(self.api.ops.object.bake.call_args.kwargs["type"], "COMBINED")
        self.assertEqual(len(self.nodes), count)

    def test_probe_depth(self):
        scene = bpy.context.scene
        settings = scene.render.image_settings
        settings.file_format = "PNG"
        settings.color_depth = "16"
        self.api.ops.object.bake.return_value = {"CANCELLED"}
        with patch.object(light_fit, "bpy", self.api), self.assertRaisesRegex(
            ValueError, "Light probe bake failed"
        ):
            light_fit.probes(
                scene, [self.mat], [self.obj], "", 2, None, Matrix.Identity(3), (0, 0, 0), 1
            )
        self.assertEqual(settings.color_depth, "8")


if __name__ == "__main__":
    if not unittest.main(argv=[__file__], exit=False).result.wasSuccessful():
        sys.exit(1)
