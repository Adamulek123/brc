"""Blender-only source layer diagnostic. Never scores or selects a module.

Run with -- SCREEN OUTPUT MODEL_ID [MODEL_ID ...] [--regions]. Each trial imports the
original GLB afresh. Only the requested Principled weights change in memory.
"""

import argparse
import json
import sys
from math import radians
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lighting_angles
import verify_lighting as lighting
from lighting_depth import verify

SAMPLES = 16
ANGLES = lighting.ANGLES + lighting_angles.ANGLES
WEIGHTS = {"transmission": "Transmission Weight", "clearcoat": "Coat Weight"}
TRIALS = {
    "without_transmission": ("transmission",),
    "without_clearcoat": ("clearcoat",),
    "without_both": tuple(WEIGHTS),
}


def disable(models, layers):
    """Disconnect only weight inputs. Keep shared texture outputs intact."""
    counts = dict.fromkeys(layers, 0)
    seen = set()
    for obj, _ in models:
        for slot in obj.material_slots:
            material = slot.material
            if not material or not material.use_nodes or material in seen:
                continue
            seen.add(material)
            tree = material.node_tree
            for node in tree.nodes:
                if node.type != "BSDF_PRINCIPLED":
                    continue
                for layer in layers:
                    weight = node.inputs[WEIGHTS[layer]]
                    if not weight.is_linked and weight.default_value == 0:
                        continue
                    for link in list(weight.links):
                        tree.links.remove(link)
                    weight.default_value = 0.0
                    counts[layer] += 1
    return counts


def render(job, work, layers=()):
    # Match verify_lighting.compare's camera, lights, seed and image format.
    # Reset between trials so one removal cannot affect another.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = lighting.setup()
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.cycles.samples = SAMPLES
    scene.camera.data.ortho_scale = 7.2
    lights = [(o.data, o.data.energy) for o in scene.objects if o.type == "LIGHT"]
    fill = scene.world.color.copy()
    models = lighting.geometry(scene, job, original=True, transparency=True)
    counts = disable(models, layers) if layers else {}
    work.mkdir(parents=True)
    views = []
    for i, (pitch, yaw) in enumerate(ANGLES, 1):
        orient = (
            Matrix.Rotation(radians(pitch), 4, "X")
            @ Matrix.Rotation(radians(yaw), 4, "Z")
            @ lighting.BASIS.inverted()
        )
        for obj, local in models:
            obj.matrix_world = orient @ local
        for j, power in enumerate(lighting.POWERS, 1):
            for light, energy in lights:
                light.energy = energy * power
            scene.world.color = tuple(v * power for v in fill)
            path = work / f"source-{i}-{j}.png"
            scene.render.filepath = str(path)
            if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
                raise RuntimeError("render failed")
            if layers:
                reference = work.parent / "original" / path.name
                iou, color = lighting.measure(
                    lighting.read_png(reference), lighting.read_png(path)
                )
                views.append(
                    {
                        "pitch": pitch,
                        "yaw": yaw,
                        "light_scale": power,
                        "iou": iou,
                        "color": color,
                    }
                )
    return {"disabled_weights": counts, "views": views}


def detail_image(path):
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        if tuple(img.size) != (768, 768):
            raise ValueError("unexpected detail dimensions")
        img.colorspace_settings.name = "Non-Color"
        img.alpha_mode = "CHANNEL_PACKED"
        pixels = np.empty((768, 768, 4), dtype=np.float32)
        img.pixels.foreach_get(pixels.ravel())
        # Blender exposes scanlines bottom first. Policies use top-left pixels.
        return pixels[::-1]
    finally:
        bpy.data.images.remove(img)


def detail_box(rect):
    left, top, width, height = rect
    if not (
        all(type(v) is int for v in rect)
        and 0 <= left < left + width <= 768
        and 0 <= top < top + height <= 768
    ):
        raise ValueError(f"invalid detail region {rect}")
    return slice(top, top + height), slice(left, left + width)


def closeups(job, work, policy):
    """Measure layer loss separately from mesh reduction on the pinned detail camera."""
    from showcase_render import framing, studio

    view = policy["view"]
    if job["source_sha256"] != view["source_sha256"]:
        raise ValueError("region source changed")
    boxes = {k: detail_box(spec["xywh"]) for k, spec in policy["regions"].items()}
    orient = (
        Matrix.Rotation(radians(view["pitch"]), 4, "X")
        @ Matrix.Rotation(radians(view["yaw"]), 4, "Z")
        @ lighting.BASIS.inverted()
    )
    results = {}
    for label, layers in {"original": (), "new_seed": (), **TRIALS}.items():
        scene = studio(768, view["samples"])
        if label == "new_seed":
            scene.cycles.seed = 11
        models = lighting.geometry(scene, job, original=True, transparency=True)
        if layers:
            disable(models, layers)
        for obj, local in models:
            obj.matrix_world = orient @ local
        bpy.context.view_layer.update()
        if label == "original":
            (x, z), scale = framing(models)
        scene.camera.location = (x, -9, z)
        scene.camera.data.ortho_scale = scale
        path = work / f"{label}.png"
        scene.render.filepath = str(path)
        if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
            raise RuntimeError("close-up render failed")
        image = detail_image(path)
        if label == "original":
            reference = image
            continue
        regions = {}
        for name, box in boxes.items():
            iou, color = lighting.measure(reference[box], image[box])
            regions[name] = {"iou": iou, "color": color}
        results[label] = {"seed": scene.cycles.seed, "regions": regions}
    return {"view": view, "trials": results}


def run(screen, dest, keys, regions=False):
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("specify distinct model IDs")
    jobs = json.loads((screen / "lights.json").read_bytes())
    screened = json.loads((screen / "report.json").read_bytes())["rows"]
    policy = {}
    if regions:
        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root / "blender"))
        policy = json.loads((root / "docs/edge/detail-regions.json").read_bytes())
        if not any(key in policy for key in keys):
            raise ValueError("no named regions on these models")
    data = {
        "diagnostic": True,
        "scope": "original_glb_vs_disabled_principled_weights",
        "samples": SAMPLES,
        "rows": {},
    }
    dest.mkdir(parents=True)
    for key in keys:
        if Path(key).name != key or key in ("", ".", ".."):
            raise ValueError("invalid model ID")
        (job,) = [item for item in jobs if item["id"] == key]
        hashes = {
            field: screened[key][field] for field in ("source_sha256", "module_sha256")
        }
        verify(job, hashes)
        render(job, dest / key / "original")
        verify(job, hashes)
        row = {"source_sha256": hashes["source_sha256"]}
        for label, layers in TRIALS.items():
            row[label] = render(job, dest / key / label, layers)
            verify(job, hashes)
        if key in policy:
            row["closeups"] = closeups(job, dest / key, policy[key])
            verify(job, hashes)
        data["rows"][key] = row
        (dest / "layers.json").write_text(
            json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("screen", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("ids", nargs="+")
    parser.add_argument("--regions", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    run(args.screen.resolve(), args.output.resolve(), args.ids, args.regions)
