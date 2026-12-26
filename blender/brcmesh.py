"""BRCMESH1 producer for evaluated snapshots. Needs NumPy, included in Blender."""
import struct
from pathlib import Path

import numpy as np


_LIMIT = 64 * 1024 * 1024


def _rows(data, shape, *, indices=False):
    a = np.asarray(data)
    if a.shape == (0,):
        a = a.reshape(0, *shape)
    if a.ndim != len(shape) + 1 or a.shape[1:] != shape:
        raise ValueError(f"expected rows of shape {shape}, got {a.shape}")
    if indices:
        if a.size and (a.dtype.kind not in "iu" or a.min() < 0 or a.max() > 0xffffffff):
            raise ValueError("expected unsigned 32-bit triangle indices")
        return np.ascontiguousarray(a, dtype="<u4")
    if a.dtype.kind not in "iuf":
        raise ValueError("expected real numbers")
    with np.errstate(over="raise", invalid="raise"):
        a = np.ascontiguousarray(a, dtype="<f4")
    if not np.isfinite(a).all():
        raise ValueError("nonfinite values in snapshot")
    return a


def write(path, source):
    """Write a new file from an evaluated source dict. Arrays can be lists or NumPy."""
    meshes, lights = source["meshes"], source["lights"]
    if not 0 < len(meshes) <= 65536 or len(lights) > 65536:
        raise ValueError("invalid mesh or light count")
    fov, distance = source["fov"], source["distance"]
    header = struct.pack("<8sffII", b"BRCMESH1", fov, distance, len(meshes), len(lights))
    fov, distance = struct.unpack_from("<ff", header, 8)
    if not (0 < fov < 120 and 0 < distance < float("inf")):
        raise ValueError("invalid camera")
    chunks = [header]
    size = len(header)
    if lights:
        rows = []
        for lamp in lights:
            color = lamp.get("color")
            if color is None:
                color = (1, 1, 1)
            if len(lamp["position"]) != 3 or len(color) != 3:
                raise ValueError("expected light position and color triples")
            rows.append((*lamp["position"], lamp["energy"], lamp["size"], *color))
        lamps = _rows(rows, (8,))
        chunks.append(lamps)
        size += lamps.nbytes
    faces = 0
    for mesh in meshes:
        v = _rows(mesh["vertices"], (3,))
        t = _rows(mesh["triangles"], (4,), indices=True)
        c = _rows(mesh["colors"], (3,))
        uv = _rows(mesh.get("uv", []), (3, 2))
        if len(uv) and len(uv) != len(t):
            raise ValueError("UV count mismatch")
        if len(t) and (t[:, :3].max() >= len(v) or t[:, 3].max() >= len(c)):
            raise ValueError("invalid vertex or palette index")
        size += 16 + v.nbytes + t.nbytes + c.nbytes + uv.nbytes
        if size > _LIMIT:
            raise ValueError("binary snapshot exceeds 64 MiB")
        chunks.append(struct.pack("<4I", len(v), len(t), len(c), len(uv)))
        chunks.extend(a for a in (v, t, c, uv) if len(a))
        faces += len(t)
    if not faces:
        raise ValueError("snapshot must contain at least one triangle")
    with Path(path).open("xb") as file:
        for chunk in chunks:
            file.write(chunk)


def _read(collection, field, width, dtype):
    data = np.empty((len(collection), width), dtype=dtype)
    collection.foreach_get(field, data.ravel())
    return data


def _indices(triangles, field, width, limit):
    # Keep Blender's signed indices until validated, including before UV lookup.
    ids = _read(triangles, field, width, np.int32)
    if ids.min() < 0 or ids.max() >= limit:
        raise ValueError(f"Triangle {field} outside [0, {limit})")
    return ids


def _world_positions(vertices, matrix):
    local = _read(vertices, "co", 3, np.float32)
    world = np.empty_like(local)
    rows = np.asarray(matrix, dtype=np.float32)
    dot = np.empty(len(local), dtype=np.float64)
    # Match mathutils_Vector.cc column_vector_multiplication. Round each
    # product to float32 before summing in float64, with translation last.
    for axis in range(3):
        dot.fill(0.0)
        for column in range(3):
            dot += rows[axis, column] * local[:, column]
        dot += rows[axis, 3]
        world[:, axis] = dot
    return world


def extract(obj, depsgraph, colors, *, textured=False):
    """Return world vertices (V, 3), triangles (T, 4), colors (M, 3) and
    optional active UVs (T, 3, 2). Triangle rows hold three vertex indices
    and the original index into the supplied RGB palette, all uint32.
    All other arrays are float32. UVs retain Blender's orientation and range.
    """
    palette = np.ascontiguousarray(colors, dtype=np.float32)
    if palette.ndim != 2 or palette.shape[1] != 3 or not len(palette):
        raise ValueError("Expected a nonempty palette of RGB triples")
    if not np.isfinite(palette).all():
        raise ValueError("Non-finite palette color")

    pose = obj.evaluated_get(depsgraph)
    try:
        mesh = pose.to_mesh()
        if mesh is None:
            raise ValueError("Evaluated object has no mesh")
        mesh.calc_loop_triangles()
        faces = mesh.loop_triangles
        if not len(faces):
            raise ValueError("Evaluated mesh has no triangles")

        triangles = np.empty((len(faces), 4), dtype=np.uint32)
        triangles[:, :3] = _indices(faces, "vertices", 3, len(mesh.vertices))
        triangles[:, 3:] = _indices(faces, "material_index", 1, len(palette))
        vertices = _world_positions(mesh.vertices, pose.matrix_world)
        if not np.isfinite(vertices).all():
            raise ValueError("Non-finite world position")
        result = dict(vertices=vertices, triangles=triangles, colors=palette)
        if textured:
            layer = mesh.uv_layers.active
            if layer is None or len(layer.data) != len(mesh.loops):
                raise ValueError("Missing or incomplete active UV layer")
            loops = _indices(faces, "loops", 3, len(layer.data))
            corners = _read(layer.data, "uv", 2, np.float32)
            uv = np.ascontiguousarray(corners[loops])
            if not np.isfinite(uv).all():
                raise ValueError("Non-finite UV coordinate")
            result["uv"] = uv
        return result
    finally:
        pose.to_mesh_clear()


def main(argv):
    """Export a named object in the loaded Blender scene and emit a batch file."""
    import argparse
    import json
    import re

    import bpy

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--object", required=True, help="mesh object in the active view layer")
    parser.add_argument("--out", type=Path, required=True, help="new directory")
    parser.add_argument("--prefix", required=True, help="output run prefix")
    parser.add_argument("--frames", type=int, nargs="+", required=True)
    parser.add_argument("--distance", type=float, default=8)
    parser.add_argument("--fov", type=float, default=36)
    surface = parser.add_mutually_exclusive_group(required=True)
    surface.add_argument("--albedo", type=Path, help="one RGB(A) PNG for all triangles")
    surface.add_argument("--palette", type=json.loads, help="linear RGB triples by material index")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", args.prefix):
        parser.error("use letters, digits, hyphens or underscores for the prefix")
    scene = bpy.context.scene
    max_frame = scene.bl_rna.functions["frame_set"].parameters["frame"].hard_max
    if (not 1 <= len(args.frames) <= 64 or len(set(args.frames)) != len(args.frames)
            or min(args.frames) < 0 or max(args.frames) > max_frame):
        parser.error("use 1–64 unique frames in Blender's nonnegative frame range")
    obj = bpy.context.view_layer.objects.get(args.object)
    if obj is None or obj.type != "MESH":
        parser.error("expected a mesh object in the active view layer")
    dest = args.out.resolve()
    sequence = dict(directory=str(dest), prefix=args.prefix, frames=args.frames, format="brcmesh")
    if args.albedo:
        if not args.albedo.is_file():
            parser.error("missing albedo file")
        sequence["albedo"] = str(args.albedo.resolve())
    frame, subframe = scene.frame_current, scene.frame_subframe
    dest.mkdir(parents=True, exist_ok=False)
    try:
        for f in args.frames:
            scene.frame_set(f)
            deps = bpy.context.evaluated_depsgraph_get()
            colors = args.palette
            if args.albedo:
                slots = len(obj.evaluated_get(deps).material_slots)
                colors = [(1, 1, 1)] * max(1, slots)
            mesh = extract(obj, deps, colors, textured=args.albedo is not None)
            write(dest / f"{f}.brcmesh", dict(meshes=[mesh], lights=[], fov=args.fov,
                                             distance=args.distance))
            del mesh
    finally:
        scene.frame_set(frame, subframe=subframe)
    batch = dest / "batch.json"
    with batch.open("x", encoding="utf-8") as file:
        json.dump({"sequence": sequence}, file)
    print(json.dumps({"batch": str(batch), "frames": len(args.frames)}))


if __name__ == "__main__":
    import sys

    main(sys.argv[sys.argv.index("--") + 1:])
