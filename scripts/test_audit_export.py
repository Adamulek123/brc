"""Run with headless Blender, factory startup and auto-execution disabled."""

import itertools
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Matrix

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "blender"))
import scene_export as bridge
from scene_dynamics import collider_sample, verify_skin


class ExportTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_plane_add()
        self.obj = bpy.context.object
        self.enterContext(patch.object(bridge, "load", return_value=bpy.context.scene))
        scratch = ROOT / "runs" / "repair" / "export"
        scratch.mkdir(parents=True, exist_ok=True)
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory(dir=scratch)))

    def export(self, **kw):
        return bridge.export(Path("test.blend"), self.out, [1, 2], 16, **kw)

    def test_all_atlases_too_small(self):
        other = self.out / "small"
        other.mkdir()
        for i in range(5):
            self.obj.data.materials.append(bpy.data.materials.new(str(i)))
        result = self.export(profiles=[(other, 8)], fit_search=True)
        self.assertIsNone(result)
        for folder in (self.out, other):
            self.assertTrue((folder / "atlas-too-small").is_file())
            self.assertFalse((folder / "scene.brcstage").exists())

    def test_profile_audits(self):
        other = self.out / "small"
        other.mkdir()

        def atlas(materials, size, directory, issues, *args):
            issues.append({"code": "approximate_lobe", "channel": str(size)})
            return []

        with patch.object(bridge, "atlas", atlas), patch.object(
            bridge, "source_blockers", return_value={"source"}
        ) as audit:
            last = self.export(profiles=[(other, 8)])
        audit.assert_called_once()
        first = json.loads((self.out / "scene.brcstage").read_bytes())
        self.assertEqual(first["material_audit"], ["approximate_lobe 16", "source"])
        self.assertEqual(last["material_audit"], ["approximate_lobe 8", "source"])

    def test_polygon_boundaries(self):
        def mesh(length):
            data = bpy.data.meshes.new("partition")
            points = [(i, i * i, 0) for i in range(7)]
            data.from_pydata(points, [], [range(length), range(length, 7)])
            return data

        identity = Matrix.Identity(4)
        _, topology = bridge.extract(self.obj, mesh(3), identity, {None: 0}, [], None)
        with self.assertRaisesRegex(ValueError, "Changing topology"):
            topology.check(mesh(4), identity, "partition", 2)

    def test_mirror(self):
        self.obj.scale.x = -1
        self.export()
        self.obj.keyframe_insert("scale", frame=1)
        self.obj.scale.x = 1
        self.obj.keyframe_insert("scale", frame=2)
        with self.assertRaisesRegex(ValueError, "Changing winding"):
            self.export()

    def test_hinge(self):
        mesh = bpy.data.meshes.new("hinge")
        mesh.from_pydata(
            [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)],
            [], [(0, 1, 2), (2, 1, 3)],
        )
        mesh.uv_layers.new(do_init=False)
        self.obj.data = mesh
        self.obj.shape_key_add(name="Bind")
        bend = self.obj.shape_key_add(name="Bend")
        bend.data[3].co.z = 1
        bend.keyframe_insert("value", frame=1)
        bend.value = 1
        bend.keyframe_insert("value", frame=2)
        other = self.out / "other"
        other.mkdir()
        obj = self.export(profiles=[(other, 8)])["objects"][0]
        a, b = np.array(obj["groups"][0]["indices"]).reshape(2, 3)
        for j, k in obj["samples"]:
            name = f"{j}-{k}.bin"
            self.assertEqual((self.out / name).read_bytes(), (other / name).read_bytes())
            rows = np.fromfile(self.out / name, "<f4").reshape(len(obj["uv"]), 6)
            np.testing.assert_array_equal(rows[a[1], :3], rows[b[1], :3])
            self.assertEqual(np.allclose(rows[a[1], 3:], rows[b[1], 3:]), k == 0)

    def test_lamp_visibility(self):
        bpy.ops.object.light_add(type="POINT")
        lamp = bpy.context.object
        lamp.hide_render = True
        lamp.keyframe_insert("hide_render", frame=1)
        lamp.hide_render = False
        lamp.keyframe_insert("hide_render", frame=2)
        bpy.ops.object.light_add(type="POINT")
        bpy.context.object.hide_render = True
        bpy.context.scene.frame_set(1)
        (light,) = self.export()["lamps"]
        self.assertEqual(light["keys"][0]["brightness"], 0)
        self.assertGreater(light["keys"][1]["brightness"], 0)

    def test_ambiguous_bones(self):
        for rig, bone in [("A/B", "C"), ("A", "B/C")]:
            bpy.ops.object.armature_add()
            bpy.context.object.name = rig
            bpy.context.object.data.bones[0].name = bone
        with self.assertRaisesRegex(ValueError, "Ambiguous bone track A/B/C"):
            self.export()

    def test_packed_weights(self):
        bind = np.eye(4)[:3]
        pose = bind.copy()
        pose[0, 3] = 100
        bones = {"a": {"poses": [pose]}, "b": {"poses": [bind]}}
        skin = dict(
            names=["a", "b"], rest=[bind, bind], vertices=[[0.0] * 6],
            weights=[[(1, 1 / 6), (2, 5 / 6)]],
        )
        track = dict(name="rig", skin=skin, samples=[[0, 0]])
        expected = 100 * 10923 / (10923 + 54613)
        np.array([expected, 0, 0, 0, 0, 1], "<f4").tofile(self.out / "0-0.bin")
        issues = []
        verify_skin(track, bones, np.zeros(3), 1, self.out, issues)
        self.assertEqual(issues, [])
        self.assertLess(skin["max_error"], 1e-5)

    def test_collider_corners(self):
        def sample(points):
            return collider_sample(np.array(points, np.float32), Matrix.Rotation(0.5, 4, "X"))

        corners = list(itertools.product((-1, 1), repeat=3))
        self.assertIsNone(sample(corners[:-1] + corners[:1]))
        self.assertIsNone(sample(corners[:-1] * 3))
        self.assertEqual(sample(corners * 3)[0], "box")
        bpy.ops.mesh.primitive_uv_sphere_add()
        sphere = [tuple(v.co) for v in bpy.context.object.data.vertices]
        self.assertEqual(sample(sphere + sphere[:8])[0], "sphere")

    def test_unlinked_image(self):
        mat = bpy.data.materials.new("Plain")
        mat.use_nodes = True
        self.obj.data.materials.append(mat)
        tree = mat.node_tree
        image = tree.nodes.new("ShaderNodeTexImage")
        for loop in self.obj.data.uv_layers.active.data:
            loop.uv *= 2
        codes = {issue["code"] for issue in self.export()["issues"]}
        self.assertFalse(codes & {"tiled_uv", "uv_clamped"})
        color = tree.nodes["Principled BSDF"].inputs["Base Color"]
        link = tree.links.new(image.outputs["Color"], color)
        self.assertTrue(bridge.uses_image(mat))
        link.is_muted = True
        self.assertFalse(bridge.uses_image(mat))


if __name__ == "__main__":
    if not unittest.main(argv=[__file__], exit=False).result.wasSuccessful():
        raise RuntimeError("Export regression tests failed")
