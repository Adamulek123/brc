"""Offline regression checks for Blender generators. Requires NumPy."""
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

BLENDER = Path(__file__).resolve().parents[1] / "blender"
with patch.object(sys, "path", [str(BLENDER), *sys.path]):
    import brcmesh


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, "path", [str(BLENDER), *sys.path]))
        self.enterContext(patch.dict(sys.modules, bpy=MagicMock(), mathutils=MagicMock()))

    def test_pack_verifiers_require_cases_frames_and_staging(self):
        with TemporaryDirectory() as folder:
            script = Path(folder) / "verify.py"
            for pack in ("library", "rigs"):
                script.write_bytes((BLENDER.parent / "assets" / pack / "verify.py").read_bytes())
                for cases, error in [
                    ("[]", "nonempty pack"),
                    ('[{"id":"empty","frames":[]}]', "nonempty pack"),
                    ('[{"id":"one","frames":[1]}]', "Missing staging directory"),
                ]:
                    with self.subTest(pack=pack, cases=cases):
                        script.with_name("cases.json").write_text(cases)
                        result = subprocess.run([sys.executable, script, "absent"], cwd=folder,
                                                capture_output=True, text=True)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(error, result.stderr)

    def test_snapshot_requires_a_face_across_all_meshes(self):
        empty = dict(vertices=[], triangles=[], colors=[])
        triangle = dict(vertices=[[0, 0, 0], [1, 0, 0], [0, 0, 1]],
                        triangles=[[0, 1, 2, 0]], colors=[[1, 1, 1]])
        source = dict(meshes=[empty, empty], lights=[], distance=8, fov=36)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "snapshot.brcmesh"
            with self.assertRaisesRegex(ValueError, "at least one triangle"):
                brcmesh.write(path, source)
            self.assertFalse(path.exists())
            source["meshes"][0] = triangle
            brcmesh.write(path, source)
            self.assertTrue(path.is_file())

    def test_calibration_leaves_existing_probe_on_render_failure(self):
        import bpy

        def render(write_still):
            Path(bpy.context.scene.render.filepath).write_bytes(b"partial")
            raise RuntimeError("render failed")

        bpy.ops.render.render.side_effect = render
        with TemporaryDirectory() as folder:
            probe = Path(folder) / "probe.exr"
            probe.write_bytes(b"original")
            with patch.object(sys, "argv", ["camera.py", "--", folder]):
                with self.assertRaisesRegex(RuntimeError, "render failed"):
                    runpy.run_path(str(BLENDER / "camera.py"))
            self.assertEqual(probe.read_bytes(), b"original")
            self.assertEqual(list(Path(folder).iterdir()), [probe])

    def test_projection_rejects_near_and_behind_vertices(self):
        extent = runpy.run_path(str(BLENDER / "fabrics.py"))["projected_extent"]
        visible = (1, 0, 0)
        self.assertAlmostEqual(extent(*visible), .38471044)
        for y in (-9, -8, -7.995):
            with self.subTest(y=y), self.assertRaisesRegex(ValueError, "camera plane"):
                max(extent(*v) for v in [visible, (0, y, 0)])

    def test_evaluated_mesh_palette_uv_and_cleanup(self):
        from fixture_setup import colored_mesh

        pose = MagicMock()
        pose.matrix_world.__matmul__.side_effect = lambda v: (v, 0, 1)
        mesh = pose.to_mesh.return_value
        mesh.vertices = [SimpleNamespace(co=i) for i in range(3)]
        mesh.loop_triangles = [SimpleNamespace(vertices=(0, 1, 2), material_index=0, loops=(2, 0, 1))]
        mesh.materials = [SimpleNamespace(diffuse_color=(1, 0, 0, 1))]
        mesh.uv_layers.active.data = [SimpleNamespace(uv=(i, 0)) for i in range(3)]
        self.assertEqual(colored_mesh(pose)["colors"], [[1, 0, 0]])
        materials = [SimpleNamespace(diffuse_color=(0, 1, 0, 1))]
        source = colored_mesh(pose, materials=materials, textured=True)
        self.assertEqual(list(source), ["colors", "vertices", "triangles", "uv"])
        self.assertEqual(source["colors"], [[0, 1, 0]])
        self.assertEqual(source["vertices"], [[0, 0, 1], [1, 0, 1], [2, 0, 1]])
        self.assertEqual(source["triangles"], [[0, 1, 2, 0]])
        self.assertEqual(source["uv"], [[[2, 0], [0, 0], [1, 0]]])
        mesh.uv_layers.active.data = []
        with self.assertRaises(IndexError):
            colored_mesh(pose, textured=True)
        self.assertEqual(pose.to_mesh_clear.call_count, 3)


if __name__ == "__main__":
    unittest.main()
