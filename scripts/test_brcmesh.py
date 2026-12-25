"""Run in factory-startup headless Blender with -- <release brc path>."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def reference(obj, textured):
    pose = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = pose.to_mesh()
    try:
        mesh.calc_loop_triangles()
        result = dict(vertices=[list(pose.matrix_world @ v.co) for v in mesh.vertices],
                      triangles=[[*t.vertices, t.material_index] for t in mesh.loop_triangles],
                      colors=[[1, 1, 1], [1, 1, 1]] if textured else [[1, 0, 0], [0, 1, 0]])
        if textured:
            corners = mesh.uv_layers.active.data
            result["uv"] = [[list(corners[i].uv) for i in t.loops] for t in mesh.loop_triangles]
        return dict(meshes=[result], lights=[], fov=36, distance=8)
    finally:
        pose.to_mesh_clear()


def run(exe, temp):
    scene = bpy.context.scene
    obj = bpy.data.objects["Cube"]
    obj.data.materials.clear()
    for i in range(2):
        obj.data.materials.append(bpy.data.materials.new(str(i)))
    obj.data.polygons[0].material_index = 1
    obj.modifiers.new("Round", "SUBSURF").levels = 2
    obj.scale = (.72, .6, .8)
    obj.rotation_euler = (.7, -.21, 1.24)
    for frame, x in ((1, -.36), (5, .47)):
        obj.location = (x, .12, -.03)
        obj.keyframe_insert(data_path="location", frame=frame)
    frames = [5, 1, 3]
    for textured in (True, False):
        name = "uv" if textured else "flat"
        folder = temp / name
        albedo = ROOT / "fixtures/sneaker/albedo.png"
        options = ["--albedo", str(albedo)] if textured else ["--palette", "[[1,0,0],[0,1,0]]"]
        args = ["--object", obj.name, "--out", str(folder), "--prefix", name,
                "--frames", *map(str, frames), *options]
        scene.frame_set(2, subframe=.25)
        brcmesh.main(args)
        assert (scene.frame_current, scene.frame_subframe) == (2, .25)
        try:
            brcmesh.main(args)
        except FileExistsError:
            pass
        else:
            raise AssertionError("existing export was overwritten")
        result = json.loads(subprocess.check_output([exe, "--batch", folder / "batch.json"], cwd=temp))
        keys = set()
        for row, frame in zip(result["jobs"], frames, strict=True):
            scene.frame_set(frame)
            src = reference(obj, textured)
            expected = temp / "reference.brcmesh"
            brcmesh.write(expected, src)
            assert expected.read_bytes() == (folder / f"{frame}.brcmesh").read_bytes()
            expected.unlink()
            path = temp / "reference.json"
            path.write_text(json.dumps(src, allow_nan=False))
            cmd = [exe, "--input", path, "--name", f"ref-{name}-{frame}"]
            if textured:
                cmd.extend(["--albedo", albedo])
            original = json.loads(subprocess.check_output(cmd, cwd=temp))
            assert row["studio_key"] == original["studio_key"]
            assert row["source_sha256"] == hashlib.sha256((folder / f"{frame}.brcmesh").read_bytes()).hexdigest()
            keys.add(row["studio_key"])
            for part in ("model/1.png", "model/1.json", "Benchmark.rbxlx"):
                assert (temp / row["evidence"] / part).read_bytes() == (temp / original["evidence"] / part).read_bytes()
        assert len(keys) == len(frames)

    src["lights"] = [dict(position=[1, 0, 0], energy=1, size=.5, color=None)]
    brcmesh.write(temp / "null.brcmesh", src)
    del src["lights"][0]["color"]
    brcmesh.write(temp / "missing.brcmesh", src)
    src["lights"][0]["color"] = [1, 1, 1]
    brcmesh.write(temp / "white.brcmesh", src)
    white = (temp / "white.brcmesh").read_bytes()
    for path in ("null.brcmesh", "missing.brcmesh"):
        assert (temp / path).read_bytes() == white
    vertices = np.array(src["meshes"][0]["vertices"])
    vertices[0, 0] = np.nan
    for key, data in [("vertices", vertices), ("triangles", [[0, 1, 2, -1]]),
                      ("triangles", [[0, 1, 2, 1.5]]), ("uv", [[1, 2]])]:
        source = dict(src, meshes=[dict(src["meshes"][0], **{key: data})])
        bad = temp / "invalid.brcmesh"
        try:
            brcmesh.write(bad, source)
        except ValueError as exc:
            if key == "vertices":
                assert "nonfinite values" in str(exc), exc
            assert not bad.exists()
        else:
            raise AssertionError(f"invalid {key} accepted")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for brcmesh checks")
    import bpy
    import numpy as np

    sys.path.insert(0, str(ROOT / "blender"))
    import brcmesh

    exe = Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        run(exe, Path(folder))
    print("BRCMESH1 producer, evaluated transforms, UVs and packet parity passed")
