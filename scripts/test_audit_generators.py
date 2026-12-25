"""Offline regression checks for Blender generators. Requires NumPy."""
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

BLENDER = Path(__file__).resolve().parents[1] / "blender"
sys.path.insert(0, str(BLENDER))
import brcmesh


class GeneratorTests(unittest.TestCase):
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
        bpy = MagicMock()

        def render(write_still):
            Path(bpy.context.scene.render.filepath).write_bytes(b"partial")
            raise RuntimeError("render failed")

        bpy.ops.render.render.side_effect = render
        with TemporaryDirectory() as folder, patch.dict(sys.modules, bpy=bpy):
            probe = Path(folder) / "probe.exr"
            probe.write_bytes(b"original")
            with patch.object(sys, "argv", ["camera.py", "--", folder]):
                with self.assertRaisesRegex(RuntimeError, "render failed"):
                    runpy.run_path(str(BLENDER / "camera.py"))
            self.assertEqual(probe.read_bytes(), b"original")
            self.assertEqual(list(Path(folder).iterdir()), [probe])

    def test_projection_rejects_near_and_behind_vertices(self):
        with patch.dict(sys.modules, bpy=MagicMock()):
            extent = runpy.run_path(str(BLENDER / "fabrics.py"))["projected_extent"]
        visible = (1, 0, 0)
        self.assertAlmostEqual(extent(*visible), .38471044)
        for y in (-9, -8, -7.995):
            with self.subTest(y=y), self.assertRaisesRegex(ValueError, "camera plane"):
                max(extent(*v) for v in [visible, (0, y, 0)])


if __name__ == "__main__":
    unittest.main()
