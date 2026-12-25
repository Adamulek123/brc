"""Verify large, static GLBs against compiled modules in background Blender."""

import hashlib
import io
import json
import struct
import sys
import xml.etree.ElementTree as ET
from functools import lru_cache
from math import radians
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mobile_views as mobile

CHUNK = 32768


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def indexed(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if bpy.ops.import_scene.gltf(filepath=str(path)) != {"FINISHED"}:
        raise ValueError("GLB import failed")
    if bpy.data.actions or bpy.data.armatures or bpy.data.shape_keys:
        raise ValueError("expected static GLB without skin or morph targets")
    bpy.context.view_layer.update()
    basis = Matrix.Rotation(radians(-72), 3, "X") @ Matrix.Rotation(
        radians(-28), 3, "Z"
    )
    meshes = []
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for obj in bpy.context.view_layer.objects:
        if obj.type != "MESH" or not obj.visible_get():
            continue
        mesh = obj.data
        mesh.calc_loop_triangles()
        if not mesh.loop_triangles:
            raise ValueError("source mesh has no triangles")
        coords = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        mesh.vertices.foreach_get("co", coords.ravel())
        faces = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", faces.ravel())
        world = np.asarray(obj.matrix_world)
        vertices = (coords @ world[:3, :3].T + world[:3, 3]) @ np.asarray(basis).T
        # Loose points do not affect the fit's centering and scale.
        used = np.zeros(len(vertices), dtype=bool)
        used[faces] = True
        surface = vertices if used.all() else vertices[used]
        lo = np.minimum(lo, surface.min(axis=0))
        hi = np.maximum(hi, surface.max(axis=0))
        meshes.append((vertices, faces))
    extent = (hi - lo).max()
    if not np.isfinite(extent) or extent <= 0:
        raise ValueError("empty or invalid source bounds")
    for vertices, _ in meshes:
        vertices -= (lo + hi) / 2
        vertices *= 3.65 / extent
    return meshes


def chunks(meshes):
    # Reuse a single expanded block, including across small mesh instances.
    block = np.empty((CHUNK, 3, 3))
    count = 0
    for vertices, faces in meshes:
        while len(faces):
            take = min(len(faces), CHUNK - count)
            block[count : count + take] = vertices[faces[:take]]
            faces = faces[take:]
            count += take
            if count == CHUNK:
                yield block
                count = 0
    if count:
        yield block[:count]


def edge_on(meshes, direction):
    valid = False
    for triangles in chunks(meshes):
        a, b, c = triangles.transpose(1, 0, 2)
        normals = np.cross(b - a, c - a)
        lengths = np.linalg.norm(normals, axis=1)
        if np.any(
            np.abs(normals @ direction) > 1e-6 * np.linalg.norm(direction) * lengths
        ):
            return False
        valid = valid or lengths.any()
    return valid


@lru_cache(maxsize=1)
def references(path, digest):
    meshes = indexed(path)
    if sha(path) != digest:
        raise ValueError("source changed during import")
    # Same scanline coverage as the small suite. Blocks of triangles are
    # independent since all triangles contribute with the same winding.
    masks = [np.zeros((mobile.SIZE, mobile.SIZE), bool) for _ in mobile.DIRECTIONS]
    axes = list(map(mobile.projection, mobile.DIRECTIONS))
    for triangles in chunks(meshes):
        for mask, axis in zip(masks, axes, strict=True):
            mask |= mobile.silhouette(triangles, axis)
    views = []
    for direction, backup, mask in zip(
        mobile.DIRECTIONS, mobile.OBLIQUE, masks, strict=True
    ):
        if not mask.any():
            if not edge_on(meshes, direction):
                raise ValueError("empty non-edge-on source silhouette")
            direction = backup
            for triangles in chunks(meshes):
                mask |= mobile.silhouette(triangles, mobile.projection(direction))
            if not mask.any():
                raise ValueError("empty oblique source silhouette")
        views.append((direction, mask))
    return sum(len(faces) for _, faces in meshes), views


def check(row, key, actual):
    if key in row and row[key] != actual:
        raise ValueError(f"{key} mismatch")
    return actual


def job_paths(row):
    source, module = Path(row["source"]), Path(row["module"])
    if (
        not source.is_absolute()
        or not module.is_absolute()
        or source.suffix.lower() != ".glb"
    ):
        raise ValueError("expected absolute GLB and module paths")
    return source, module


def compare(row):
    source, module = job_paths(row)
    digest = check(row, "source_sha256", sha(source))
    count, views = references(source, digest)
    data = module.read_bytes()
    module_sha = check(row, "module_sha256", hashlib.sha256(data).hexdigest())
    # candidate() independently verifies the embedded digest before decoding
    # the signed coordinates and indexing the first LOD of every part.
    triangles = mobile.candidate(io.BytesIO(data))
    key = ET.fromstring(data).findtext(
        "./Item[@class='ModuleScript']/Item[@class='StringValue']/Properties/string[@name='Name']"
    )
    packet_sha = check(row, "packet_sha256", key.removeprefix("model/1-"))
    scores = []
    for direction, ref in views:
        mask = mobile.silhouette(triangles, mobile.projection(direction))
        scores.append(np.count_nonzero(ref & mask) / np.count_nonzero(ref | mask))
    return {
        "source_sha256": digest,
        "module_sha256": module_sha,
        "packet_sha256": packet_sha,
        "source_triangles": count,
        "module_triangles": len(triangles),
        "ious": scores,
        "directions": [direction for direction, _ in views],
        "passed": min(scores) >= mobile.MIN_IOU,
    }


def run_jobs(rows, destination, compare_job, *, colors=False):
    errors = (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        RuntimeError,
        ET.ParseError,
    )
    if colors:
        errors += (OverflowError, AttributeError, struct.error)
    results = []
    for index, row in enumerate(rows):
        result = {"id": None, "ious": [], "passed": False}
        if colors:
            result["colors"] = []
        try:
            result["id"] = row["id"]
            result.update(compare_job(row, index))
        except errors as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        results.append(result)
    with destination.open("x", encoding="utf-8") as file:
        json.dump(results, file, indent=2, allow_nan=False)


def main():
    source, destination = map(Path, sys.argv[sys.argv.index("--") + 1 :])
    rows = json.loads(source.read_bytes())
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a nonempty list of jobs")
    run_jobs(rows, destination, lambda row, _: compare(row))


if __name__ == "__main__":
    main()
