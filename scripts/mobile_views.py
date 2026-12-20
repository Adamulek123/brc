"""Compare static GLB silhouettes with the selected module in headless Blender."""

import base64
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from functools import lru_cache
from math import radians
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

SIZE = 512
MIN_IOU = 0.95
DIRECTIONS = ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 1), (-2, 1, 1))
OBLIQUE = ((1, -2, 3), (3, 1, -2), (-2, 3, 1), (2, 1, 3), (1, 3, 2))


def original(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if bpy.ops.import_scene.gltf(filepath=str(path)) != {"FINISHED"}:
        raise ValueError("GLB import failed")
    if bpy.data.actions or bpy.data.armatures or bpy.data.shape_keys:
        raise ValueError("expected static GLB without skin or morph targets")
    bpy.context.view_layer.update()
    # Blender already converts glTF Y-up to Z-up. Match the fixed module axes.
    basis = Matrix.Rotation(radians(-72), 3, "X") @ Matrix.Rotation(
        radians(-28), 3, "Z"
    )
    meshes = []
    for obj in bpy.context.view_layer.objects:
        if obj.type != "MESH" or not obj.visible_get():
            continue
        mesh = obj.data
        mesh.calc_loop_triangles()
        if not mesh.loop_triangles:
            raise ValueError("source mesh has no triangles")
        xyz = np.empty(3 * len(mesh.vertices), dtype=np.float32)
        mesh.vertices.foreach_get("co", xyz)
        indices = np.empty(3 * len(mesh.loop_triangles), dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", indices)
        world = np.asarray(obj.matrix_world)
        points = xyz.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
        meshes.append((points @ np.asarray(basis).T)[indices])
    if not meshes:
        raise ValueError("no source geometry")
    points = np.concatenate(meshes)
    lo, hi = points.min(axis=0), points.max(axis=0)
    extent = (hi - lo).max()
    if not np.isfinite(extent) or extent <= 0:
        raise ValueError("invalid source bounds")
    # The runtime consumes positions in this normalized space directly.
    return ((points - (lo + hi) / 2) * (3.65 / extent)).reshape(-1, 3, 3)


def packet(path):
    root = ET.parse(path)
    (first,) = root.findall("./Item[@class='ModuleScript']/Item[@class='StringValue']")
    name = "Properties/string[@name='Name']"
    value = "Properties/string[@name='Value']"
    chunks = [first.findtext(value)]
    rest = sorted(
        first.findall("Item[@class='StringValue']"), key=lambda x: int(x.findtext(name))
    )
    for index, chunk in enumerate(rest, 1):
        if chunk.findtext(name) != str(index):
            raise ValueError("missing or duplicate packet chunk")
        chunks.append(chunk.findtext(value))
    data = "".join(chunks).encode("utf-8")
    if first.findtext(name) != "model/1-" + hashlib.sha256(data).hexdigest():
        raise ValueError("packet digest mismatch")
    return json.loads(data)


def candidate(path):
    scene = packet(path)
    if scene["version"] != 1 or len(scene["times"]) != 1 or not scene["parts"]:
        raise ValueError("expected nonempty static version 1 packet")
    meshes = []
    for part in scene["parts"]:
        if not isinstance(part, dict):
            raise TypeError("expected a mesh part")
        if part.get("skin") or part.get("cloth") or part["keys"] != [1]:
            raise ValueError("expected static part")
        (pose,) = part["poses"]
        raw = base64.b64decode(pose, validate=True)
        vertices = np.frombuffer(raw, dtype="<i2").reshape(-1, 6)
        indices = np.asarray(part["levels"][0])
        if (
            indices.ndim != 1
            or indices.dtype.kind not in "iu"
            or not indices.size
            or indices.size % 3
            or indices.min() < 0
            or indices.max() >= len(vertices)
        ):
            raise ValueError("invalid level 1 triangle indices")
        meshes.append(vertices[indices, :3] / 16383.0)
    return np.concatenate(meshes).reshape(-1, 3, 3)


def projection(direction):
    normal = np.asarray(direction) / np.linalg.norm(direction)
    right = np.cross(normal, (0, 0, 1) if normal[2] == 0 else (0, 1, 0))
    right /= np.linalg.norm(right)
    # A 7-unit square covers even the full signed 16-bit position cube.
    return np.column_stack((right, np.cross(normal, right))) * (SIZE / 7)


def silhouette(triangles, axes):
    # Accumulate signed scanline crossings, with all faces wound alike so
    # overlapping triangles add coverage even on opposite sides of a mesh.
    crossings = np.zeros((SIZE, SIZE), dtype=np.int32)
    for start in range(0, len(triangles), 4096):
        xy = triangles[start : start + 4096] @ axes + (SIZE - 1) / 2
        u, v = xy[:, 1] - xy[:, 0], xy[:, 2] - xy[:, 0]
        area = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
        winding = np.sign(area).astype(np.int32)
        for i in range(3):
            a, b = xy[:, i], xy[:, (i + 1) % 3]
            low = a[:, 1] < b[:, 1]
            bot = np.where(low[:, None], a, b)
            top = np.where(low[:, None], b, a)
            begin = np.ceil(bot[:, 1]).astype(np.int32)
            counts = np.ceil(top[:, 1]).astype(np.int32) - begin
            # One entry per integer row in [bottom, top). Horizontal edges
            # produce no entries, so the interpolation never divides by zero.
            edge = np.repeat(np.arange(len(counts)), counts)
            rows = np.arange(len(edge)) + (begin + counts - counts.cumsum())[edge]
            x, y = bot[edge].T
            dx, dy = (top[edge] - bot[edge]).T
            cols = np.ceil(x + (rows - y) * dx / dy).astype(np.int32)
            np.add.at(crossings, (rows, cols), np.where(low, winding, -winding)[edge])
    return crossings.cumsum(axis=1, dtype=np.int32) != 0


@lru_cache(maxsize=1)
def references(path):
    triangles = original(path)
    views = []
    for direction, backup in zip(DIRECTIONS, OBLIQUE, strict=True):
        mask = silhouette(triangles, projection(direction))
        if not mask.any():
            # A plane exactly edge-on has no projected area. Require geometric
            # proof from the original alone before substituting a fixed view.
            a, b, c = triangles.transpose(1, 0, 2)
            normals = np.cross(b - a, c - a)
            lengths = np.linalg.norm(normals, axis=1)
            visible = (
                np.abs(normals @ direction) > 1e-6 * np.linalg.norm(direction) * lengths
            )
            if visible.any() or not lengths.any():
                raise ValueError("empty non-edge-on source silhouette")
            direction = backup
            mask = silhouette(triangles, projection(direction))
            if not mask.any():
                raise ValueError("empty oblique source silhouette")
        views.append((direction, mask))
    return views


def compare(row):
    source, module = Path(row["source"]), Path(row["module"])
    if (
        not source.is_absolute()
        or not module.is_absolute()
        or source.suffix.lower() != ".glb"
    ):
        raise ValueError("expected absolute GLB and module paths")
    views = references(source)
    triangles = candidate(module)
    scores = []
    for direction, ref in views:
        mask = silhouette(triangles, projection(direction))
        scores.append(np.count_nonzero(ref & mask) / np.count_nonzero(ref | mask))
    return scores, [direction for direction, _ in views]


def main():
    src, dst = map(Path, sys.argv[sys.argv.index("--") + 1 :])
    rows = json.loads(src.read_bytes())
    if not isinstance(rows, list):
        raise TypeError("expected a list of jobs")
    results = []
    for row in rows:
        result = {"id": None, "ious": [], "passed": False}
        try:
            result["id"] = row["id"]
            scores, directions = compare(row)
            result.update(
                ious=scores, directions=directions, passed=min(scores) >= MIN_IOU
            )
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            RuntimeError,
            ET.ParseError,
        ) as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        results.append(result)
    dst.write_text(json.dumps(results, indent=2, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
