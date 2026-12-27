"""Run with headless Blender, factory startup and auto-execution disabled."""

import itertools
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bpy
import numpy as np
from mathutils import Matrix, Vector

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "blender"))
import light_fit
import material_audit
import scene_export as bridge
import scene_materials as materials
from scene_dynamics import collider_sample, verify_skin
from scene_lamps import finish_lamps


class SavedPoseTests(unittest.TestCase):
    def test_integer_sample_resets_saved_subframe(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add()
        bpy.ops.mesh.primitive_plane_add()
        plane = bpy.context.object
        for frame, hidden in [(1, False), (1.5, True), (3, False)]:
            plane.hide_render = hidden
            plane.keyframe_insert("hide_render", frame=frame)
        bpy.context.scene.frame_set(1, subframe=0.75)
        self.assertTrue(plane.hide_render)
        scratch = ROOT / "runs"
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as directory:
            path = Path(directory) / "subframe.blend"
            bpy.ops.wm.save_as_mainfile(filepath=str(path))
            stage = bridge.export(path, Path(directory), [1, 2, 3], 16)
        self.assertCountEqual([o["name"] for o in stage["objects"]], ["Cube", "Plane"])
        self.assertEqual(
            stage["issues"],
            [{"code": "unsupported_animated_visibility", "object": "Plane", "frame": 2}],
        )


class ExportTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_plane_add()
        self.obj = bpy.context.object
        self.enterContext(patch.object(bridge, "load", return_value=bpy.context.scene))
        scratch = ROOT / "runs"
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
        self.assertEqual([k for _, k in obj["samples"]], [0, 1])
        for j, k in obj["samples"]:
            name = f"{j}-{k}.bin"
            self.assertEqual((self.out / name).read_bytes(), (other / name).read_bytes())
            rows = np.fromfile(self.out / name, "<f4").reshape(len(obj["uv"]), 6)
            np.testing.assert_array_equal(rows[a[1], :3], rows[b[1], :3])
            self.assertEqual(np.allclose(rows[a[1], 3:], rows[b[1], 3:]), k == 0)

    def test_bending_cloth_keeps_bind_vertices_and_pins(self):
        mesh = bpy.data.meshes.new("cloth")
        mesh.from_pydata(
            [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)],
            [], [(0, 1, 2), (2, 1, 3)],
        )
        self.obj.data = mesh
        pins = self.obj.vertex_groups.new(name="Pins")
        pins.add([0, 1, 2], 1, "REPLACE")
        sim = self.obj.modifiers.new("Cloth", "CLOTH")
        sim.settings.vertex_group_mass = pins.name
        stage = bridge.export(Path("test.blend"), self.out, [1, 6], 16)
        obj, = stage["objects"]
        j, k = obj["samples"][-1]
        rows = np.fromfile(self.out / f"{j}-{k}.bin", "<f4").reshape(-1, 6)
        self.assertFalse(np.allclose(rows[0, 3:], rows[-1, 3:]))
        self.assertEqual(len(rows), 4)
        self.assertEqual(obj["cloth"], [[0, 1], [1, 1], [2, 1], [3, 0]])
        self.assertEqual(obj["groups"][0]["indices"], [0, 1, 2, 2, 1, 3])

    def test_mesh_visibility_uses_first_sample(self):
        bpy.ops.mesh.primitive_cube_add()
        cube = bpy.context.object
        for obj, hidden in [(self.obj, False), (cube, True)]:
            obj.hide_render = hidden
            obj.keyframe_insert("hide_render", frame=1)
            obj.hide_render = not hidden
            obj.keyframe_insert("hide_render", frame=2)
        bpy.context.scene.frame_set(2)
        stage = self.export()
        self.assertEqual([o["name"] for o in stage["objects"]], [self.obj.name])
        self.assertCountEqual(
            stage["issues"],
            [
                {"code": "unsupported_animated_visibility", "object": o.name, "frame": 2}
                for o in (self.obj, cube)
            ],
        )

    def test_animated_uv_warning(self):
        warp = self.obj.modifiers.new("Shift", "UV_WARP")
        warp.keyframe_insert("offset", frame=1)
        warp.offset = (0.25, 0)
        warp.keyframe_insert("offset", frame=2)
        stage = bridge.export(Path("test.blend"), self.out, [1, 2, 3], 16)
        self.assertEqual(
            stage["issues"],
            [{"code": "unsupported_animated_uv", "object": self.obj.name, "frame": 2}],
        )

    def test_lamp_clipping(self):
        for size, radius, clipped in [
            ([3000, 1], 12, True),
            ([1, 0.0001], 12, True),
            ([1, 1], 0.001, True),
            ([0.001, 2048], 0.01, False),
            ([1, 1], 0, False),
        ]:
            with self.subTest(size=size, radius=radius):
                key = dict(energy=0, angle=180, size=size, range=radius)
                area = dict(name="Panel", kind="AREA", visible=True, keys=[key])
                issues = []
                finish_lamps({"Panel": area}, 1, issues)
                self.assertEqual(issues[0]["clipped"], clipped)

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

    def test_cylinder_uses_mesh_collider(self):
        bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=1, depth=2)
        cylinder = bpy.context.object
        cylinder.modifiers.new("Collision", "COLLISION")
        stage = self.export()
        self.assertEqual(stage["obstacles"], [])
        obj = next(o for o in stage["objects"] if o["name"] == cylinder.name)
        self.assertTrue(obj["mesh_collider"])

    def test_applied_rotation_preserves_collider_kind(self):
        rotation = Vector((0, 0, 1)).rotation_difference(Vector((1, 1, 1)).normalized())
        bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=1, depth=2)
        cylinder = bpy.context.object
        bpy.ops.mesh.primitive_uv_sphere_add()
        sphere = bpy.context.object
        for obj in (cylinder, sphere):
            obj.rotation_euler = rotation.to_euler()
            obj.modifiers.new("Collision", "COLLISION")
            obj.select_set(True)
        for applied in (False, True):
            with self.subTest(applied=applied):
                if applied:
                    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)
                stage = self.export()
                self.assertEqual(
                    [(o["name"], o["shape"]) for o in stage["obstacles"]],
                    [(sphere.name, "sphere")],
                )
                obj = next(o for o in stage["objects"] if o["name"] == cylinder.name)
                self.assertTrue(obj["mesh_collider"])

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
        color.default_value = (0, 1, 0, 1)
        image.image = bpy.data.images.new("Red", 2, 2)
        image.image.generated_color = (1, 0, 0, 1)
        link = tree.links.new(image.outputs["Color"], color)
        self.assertTrue(bridge.uses_image(mat))
        link.is_muted = True
        self.assertFalse(bridge.uses_image(mat))
        self.export()
        atlas = np.fromfile(self.out / "atlas.bin", np.uint8).reshape(16, 16, 10)
        self.assertTrue(np.all(atlas[..., :3] == [0, 255, 0]))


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

    def test_muted_links_do_not_block_native_materials(self):
        fresnel = self.nodes.new("ShaderNodeFresnel")
        output, _ = materials.surface(self.mat)
        for socket in [
            self.shader.inputs["Base Color"],
            self.shader.inputs["IOR"],
            self.shader.inputs["Specular Tint"],
            self.shader.inputs["Emission Color"],
            output.inputs["Displacement"],
        ]:
            with self.subTest(socket=socket.name):
                link = self.link(fresnel.outputs[0], socket)
                self.assertTrue(material_audit.source_blockers("test.blend", [self.mat]))
                link.is_muted = True
                self.assertFalse(material_audit.source_blockers("test.blend", [self.mat]))
        self.shader.inputs["IOR"].default_value = 1.25
        self.assertEqual(
            material_audit.source_blockers("test.blend", [self.mat]),
            {self.mat.name + " IOR"},
        )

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

    def test_mapping_budget(self):
        tex = self.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.new("Color", 2, 2)
        self.link(tex.outputs["Color"], self.shader.inputs["Base Color"])
        chain = [self.nodes.new("ShaderNodeUVMap").outputs[0]]
        for _ in range(129):
            mapping = self.nodes.new("ShaderNodeMapping")
            self.link(chain[-1], mapping.inputs[0])
            chain.append(mapping.outputs[0])
        # The image and UV sockets take two of the 128 visits.
        for count, expected in ((126, 0), (127, 1), (129, 1)):
            self.link(chain[count], tex.inputs["Vector"])
            with self.subTest(count=count), patch.object(
                materials, "bake", return_value=np.ones(4)
            ) as bake:
                self.evaluate()
                self.assertEqual(bake.call_count, expected)
                if expected:
                    self.assertEqual(self.issues[-1]["channel"], "Base Color")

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
        raise RuntimeError("Export regression tests failed")
