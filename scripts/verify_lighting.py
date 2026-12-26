"""Blender-only, independent relighting of a static native fit and its GLB."""

import hashlib
import json
import sys
from math import radians
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gallery_render import BASIS, module, setup

ANGLES = ((-15, 20), (35, 115), (60, 230))
POWERS = (0.25, 1.0)


def geometry(scene, job, original, *, transparency=False):
    if not original:
        module(job["module"], Matrix.Identity(4), transparency=transparency)
        return [
            (obj, obj.matrix_world.copy())
            for obj in scene.objects
            if obj.type == "MESH"
        ]
    before = set(scene.objects)
    if bpy.ops.import_scene.gltf(filepath=job["source"]) != {"FINISHED"}:
        raise ValueError("GLB import failed")
    bpy.context.view_layer.update()
    world = []
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for obj in scene.objects:
        if obj in before:
            continue
        if obj.type != "MESH":
            obj.hide_render = True
            continue
        m = BASIS @ obj.matrix_world
        xyz = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
        obj.data.vertices.foreach_get("co", xyz.ravel())
        idx = np.empty(len(obj.data.loops), dtype=np.int32)
        obj.data.loops.foreach_get("vertex_index", idx)
        if not len(idx):
            continue
        used = np.zeros(len(xyz), dtype=bool)
        used[idx] = True
        points = xyz[used] @ np.asarray(m)[:3, :3].T + np.asarray(m)[:3, 3]
        lo = np.minimum(lo, points.min(axis=0))
        hi = np.maximum(hi, points.max(axis=0))
        world.append((obj, m))
    if not np.isfinite(hi - lo).all() or max(hi - lo) <= 0:
        raise ValueError("empty source")
    normalize = Matrix.Scale(3.65 / max(hi - lo), 4) @ Matrix.Translation(
        -(lo + hi) / 2
    )
    for obj, _ in world:
        obj.parent = None
    return [(obj, normalize @ m) for obj, m in world]


def read_png(path, side=256):
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        if tuple(img.size) != (side, side):
            raise ValueError(f"unexpected render dimensions for {path}")
        # Read stored AgX code values without a second color transform.
        img.colorspace_settings.name = "Non-Color"
        img.alpha_mode = "CHANNEL_PACKED"
        pixels = np.empty((side, side, 4), dtype=np.float32)
        img.pixels.foreach_get(pixels.ravel())
        if not np.isfinite(pixels).all():
            raise ValueError("invalid render")
        return pixels
    finally:
        bpy.data.images.remove(img)


def measure(a, b):
    # Alpha coverage preserves black surfaces even in the dim exposure.
    left, right = a[:, :, 3:], b[:, :, 3:]
    if left.sum() < 1:
        raise ValueError("empty lit source")
    union = np.maximum(left, right).sum(dtype=np.float64)
    overlap = np.minimum(left, right).sum(dtype=np.float64)
    err = np.abs(a[:, :, :3] * left - b[:, :, :3] * right)
    return float(overlap / union), float(err.sum(dtype=np.float64) / (3 * union))


def orientation(pitch, yaw):
    return (
        Matrix.Rotation(radians(pitch), 4, "X")
        @ Matrix.Rotation(radians(yaw), 4, "Z")
        @ BASIS.inverted()
    )


def setup_trial(samples, *, seed=None, bounces=None):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = setup()
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.cycles.samples = samples
    if bounces is not None:
        scene.cycles.max_bounces = bounces
    if seed is not None:
        scene.cycles.seed = seed
    scene.camera.data.ortho_scale = 7.2
    # Capture the studio lights before the GLB import adds any objects.
    lights = [(o.data, o.data.energy) for o in scene.objects if o.type == "LIGHT"]
    return scene, lights, scene.world.color.copy()


def render_views(scene, lights, fill, models, work, label, angles):
    for i, (pitch, yaw) in enumerate(angles, 1):
        orient = orientation(pitch, yaw)
        for obj, local in models:
            obj.matrix_world = orient @ local
        for j, power in enumerate(POWERS, 1):
            for light, energy in lights:
                light.energy = energy * power
            scene.world.color = tuple(v * power for v in fill)
            path = work / f"{label}-{i}-{j}.png"
            scene.render.filepath = str(path)
            if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
                raise RuntimeError("render failed")
            view = {"pitch": pitch, "yaw": yaw, "light_scale": power}
            yield path, f"source-{i}-{j}.png", view


def compare(
    job,
    work,
    *,
    transparency=False,
    samples=16,
    source_repeat_seed=None,
    diagnostic_bounces=None,
    angles=ANGLES,
    shared=None,
):
    if (
        source_repeat_seed is not None
        or diagnostic_bounces is not None
        or angles is not ANGLES
    ):
        shared = None
    pairs = []
    reused = {}
    pending = {}
    for label in ("source", "module"):
        if shared is not None:
            # Only the standalone quality search opts in. Bind each image set
            # to the actual input bytes before sharing it with another trial.
            with Path(job[label]).open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            if digest != job[label + "_sha256"]:
                raise ValueError(f"{label} changed before rendering")
            key = (label, digest, transparency, samples)
            if key in shared:
                reused[label], images, views = shared[key]
                for name, data in images.items():
                    with (work / name).open("xb") as file:
                        file.write(data)
                if label == "module":
                    pairs = views
                continue
            images = {}
        repeat = label == "module" and source_repeat_seed is not None
        scene, lights, fill = setup_trial(
            samples, seed=source_repeat_seed if repeat else None, bounces=diagnostic_bounces
        )
        models = geometry(
            scene, job, label == "source" or repeat, transparency=transparency
        )
        for path, source, view in render_views(
            scene, lights, fill, models, work, label, angles
        ):
            if shared is not None:
                images[path.name] = path.read_bytes()
            if label == "module":
                pairs.append((path.name, source, view))
        if shared is not None:
            pending[key] = job["id"], images, tuple(pairs)

    rows = []
    for name, source, view in pairs:
        iou, mae = measure(read_png(work / source), read_png(work / name))
        rows.append(dict(view, iou=iou, color=mae, passed=iou >= 0.95 and mae <= 0.06))
    if shared is not None:
        shared.update(pending)
    return {
        "scope": (
            "bounce_diagnostic"
            if diagnostic_bounces is not None
            else "source_repeat"
            if source_repeat_seed is not None
            else "cycles_agx_straight_alpha"
            if transparency
            else "cycles_agx_rgba"
        ),
        **({"renders_from": reused} if reused else {}),
        "samples": samples,
        "views": rows,
        "passed": all(item["passed"] for item in rows),
    }


if __name__ == "__main__":
    root = Path(sys.argv[sys.argv.index("--") + 1])
    jobs = json.loads((root / "lights.json").read_bytes())
    options = sys.argv[sys.argv.index("--") + 2 :]
    shared = None
    if "--share-quality-renders" in options:
        if len(jobs) > 3 or len({job["source"] for job in jobs}) != 1:
            raise ValueError("expected up to three fits of a single source")
        shared = {}
    for spec in jobs:
        destination = root / spec["id"]
        lighting = compare(
            spec,
            destination,
            transparency="--straight-alpha" in options,
            shared=shared,
        )
        with (destination / "lighting.json").open("x", encoding="utf-8") as file:
            json.dump(lighting, file, allow_nan=False)
