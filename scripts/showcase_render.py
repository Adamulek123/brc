"""Build the production showcase from verified GLBs and a local brc release.

Python 3.11+ with Pillow, after the production_polyhaven and production_khronos
fetchers. Run from the checkout with a new work folder, for example:
python scripts/showcase_render.py --exe target/release/brc.exe --blender PATH_TO_BLENDER --work .local/showcase-new
The work folder contains images/ and data.json, plus local-only build evidence.
Only copy images/ and data.json into docs/showcase after inspecting both sides.

With HIP active, automatic CPU threading is limited to four threads for the
render, including OpenImageDenoise. This leaves capacity for concurrent work
but can increase wall time. A fixed Blender thread setting takes precedence.
CPU-only renders keep Blender's thread settings.
"""

import argparse
import io
import json
import statistics
import subprocess
import sys
import time
from math import radians
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "drill": ("ph-drill-press-01", "Drill Press", 15, -36),
    "helmet": ("khronos-flighthelmet", "Flight Helmet", 12, 32),
    "lamp": ("khronos-stainedglasslamp", "Stained Glass Lamp", 10, -25),
}
CREDITS = {
    "helmet": ["Gary Hsu, Maya conversion 2018"],
    "lamp": ["Eric Chadwick © Wayfair 2021"],
}
EDGE = "docs/measurements/edge-windows.json"


def texture_cost(path):
    """Count each embedded image once, including material variants."""
    from PIL import Image

    raw = path.read_bytes()
    end = 20 + int.from_bytes(raw[12:16], "little")
    gltf = json.loads(raw[20:end])
    sizes = []
    for image in gltf["images"]:
        view = gltf["bufferViews"][image["bufferView"]]
        start = end + 8 + view.get("byteOffset", 0)
        with Image.open(io.BytesIO(raw[start : start + view["byteLength"]])) as im:
            sizes.append(im.size)
    return sum(4 * w * h for w, h in sizes), len(sizes)


def measure(exe, work, key, report):
    from mobile_suite import require, sha, verify_fit

    model_id, name, pitch, yaw = CASES[key]
    collection = "polyhaven" if model_id.startswith("ph-") else "khronos"
    manifest = ROOT / "assets/production" / (collection + ".json")
    require(sha(manifest) == report["manifests"][collection], "changed manifest")
    data = json.loads(manifest.read_bytes())
    model = next(m for m in data["models"] if m["id"] == model_id)
    src = ROOT / model["path"]
    require(sha(src) == model["sha256"], "changed GLB")
    rgba, count = texture_cost(src)
    require(count == model["images"], "image inventory changed")
    folder = work / key
    folder.mkdir()
    module = folder / "selected.rbxmx"
    strict = report["rows"][model_id]
    require(strict["source_sha256"] == model["sha256"], "wrong input digest")
    options = [
        "--triangles",
        "6000",
        "--parts",
        "24",
        "--texture-bytes",
        "1310720",
        "--packet-bytes",
        "3200000",
        "--coverage-control",
        "--brief",
        "--json",
    ]
    command = [exe, "fit", src, *options]
    subprocess.run([*command, "--plan"], cwd=folder, check=True, stdout=subprocess.PIPE)
    times = []
    for trial in range(3):
        dest = folder / str(trial)
        dest.mkdir()
        start = time.perf_counter_ns()
        raw = subprocess.check_output(command, cwd=dest)
        times.append(round((time.perf_counter_ns() - start) / 1e6, 3))
        (dest / "reply.json").write_bytes(raw)
        fit = json.loads(raw)["result"]
        require(fit["visual"] == "coverage_control", "wrong visual gate")
        row = verify_fit(model, "standard", dest, module, 0, fit)
        for field in ("module_sha256", "source_triangles", "actual"):
            require(row[field] == strict[field], f"changed {field}")
        require(row["source_triangles"] == model["triangles"], "wrong input count")
        require(row["issues"] == strict["issues"], "changed compiler warnings")
    require(strict["independent_only"] == "passed", "opaque check failed")
    print(name, times, rgba, flush=True)
    license_id = model.get("license", data.get("license"))
    url = model.get("source") or model["provenance"].replace(
        "/blob/", "/tree/"
    ).removesuffix("/LICENSE.md")
    cycles = strict["cycles"]
    return {
        "id": key,
        "name": name,
        "model_id": model_id,
        "source": {
            "image": f"images/{key}-source.png",
            "path": model["path"],
            "sha256": model["sha256"],
            "triangles": model["triangles"],
            "texture_rgba_bytes": rgba,
            "images": count,
            "url": url,
            "license": license_id,
            "license_url": "https://creativecommons.org/licenses/by/4.0/"
            if license_id == "CC-BY-4.0"
            else "https://creativecommons.org/publicdomain/zero/1.0/",
            "provenance": model.get("provenance", url),
            "authors": model.get("authors") or CREDITS[key],
        },
        "module": {
            "image": f"images/{key}-module.png",
            "sha256": row["module_sha256"],
            "packet_sha256": strict["packet_sha256"],
            **row["actual"],
        },
        "trials_ms": times,
        "median_ms": statistics.median(times),
        "command": " ".join(["brc", "fit", model["path"], *options]),
        "pitch": pitch,
        "yaw": yaw,
        "review": {
            "status": "passed" if cycles["passed"] else "lighting_failed",
            "min_iou": min(strict["views"]),
            "max_color_mae": max(strict["base_color"]["colors"]),
            "views": strict["views"],
            "directions": strict["directions"],
            "base_color": strict["base_color"],
            "cycles": cycles,
            "max_lit_mae": max(v["color"] for v in cycles["views"]),
            "issues": row["issues"],
        },
    }


def build(exe, work):
    from mobile_suite import sha

    report = json.loads((ROOT / EDGE).read_bytes())
    info = {
        "binary_sha256": sha(exe),
        "texture_basis": "Each embedded GLB image once, including variants, versus every decoded module map. Width × height × 4 bytes, RGBA8 without mipmaps. Not device memory.",
        "triangle_basis": "Default GLB scene triangle instances versus module level 1 triangles.",
        "timing": "Three separate Windows brc fit processes per model. Wall time through process exit, including I/O and selection. Excludes planning, verification and Blender rendering. OS caches may be warm.",
        "changes": "Original GLBs packed and rendered in Blender. Compiled versions simplified, retextured and reconstructed from the selected modules for matching Cycles renders.",
        "reports": [EDGE],
        "cases": [measure(exe, work, k, report) for k in CASES],
    }
    (work / "data.json").write_text(
        json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def studio(side, samples):
    import bpy
    from cycles_device import configure

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    configure(scene)
    scene.cycles.samples = samples
    scene.cycles.seed = 7
    scene.cycles.use_denoising = True
    # HIP traces the rays, but OpenImageDenoise can still occupy every CPU thread.
    if scene.cycles.device == "GPU" and scene.render.threads_mode == "AUTO":
        scene.render.threads = min(4, scene.render.threads)
        scene.render.threads_mode = "FIXED"
    scene.cycles.max_bounces = 8
    scene.cycles.sample_clamp_indirect = 5
    scene.render.resolution_x = scene.render.resolution_y = side
    scene.render.resolution_percentage = 100
    scene.render.image_settings.compression = 80
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.render.film_transparent = True
    # Avoid adding RGB noise to the transparent background.
    scene.render.dither_intensity = 0
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.world = bpy.data.worlds.new("Ambient")
    scene.world.color = (0.32, 0.37, 0.46)
    # Large key, vertical strip, warm kicker, cool edge and a low bounce card.
    for position, width, height, power, tint in (
        ((-3.5, -4, 4.5), 3.5, 3, 665, (1, 0.91, 0.8)),
        ((4.5, -3, 1.5), 1.6, 4, 340, (0.65, 0.82, 1)),
        ((2, 2, 4), 2.8, 1.3, 700, (1, 0.8, 0.56)),
        ((-3, 2.5, 1), 1, 3, 430, (0.5, 0.75, 1)),
        ((0, -4, -2.5), 4, 2, 100, (1, 0.84, 0.75)),
    ):
        bpy.ops.object.light_add(type="AREA", location=position)
        light = bpy.context.object
        light.rotation_euler = (-light.location).to_track_quat("-Z", "Y").to_euler()
        light.data.energy = power
        light.data.shape = "RECTANGLE"
        light.data.size = width
        light.data.size_y = height
        light.data.color = tint
    bpy.ops.object.camera_add(location=(0, -9, 0), rotation=(radians(90), 0, 0))
    scene.camera = bpy.context.object
    scene.camera.data.type = "ORTHO"
    return scene


def framing(models):
    import numpy as np

    projected = []
    for obj, _ in models:
        vertices = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
        obj.data.vertices.foreach_get("co", vertices.ravel())
        matrix = np.asarray(obj.matrix_world)[[0, 2]]
        projected.append(vertices @ matrix[:, :3].T + matrix[:, 3])
    xy = np.concatenate(projected)
    lo, hi = xy.min(axis=0), xy.max(axis=0)
    return (lo + hi) / 2, max(hi - lo) / 0.93


def render(work, side=1024, samples=64):
    sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "blender")]
    import bpy
    from gallery_render import BASIS
    from mathutils import Matrix
    from mobile_suite import require, sha
    from verify_lighting import geometry

    (work / "images").mkdir(exist_ok=True)
    data = json.loads((work / "data.json").read_bytes())
    for item in data["cases"]:
        key = item["id"]
        job = {
            "source": str(ROOT / item["source"]["path"]),
            "module": str(work / key / "selected.rbxmx"),
        }
        pitch, yaw = item["pitch"], item["yaw"]
        orientation = (
            Matrix.Rotation(radians(pitch), 4, "X")
            @ Matrix.Rotation(radians(yaw), 4, "Z")
            @ BASIS.inverted()
        )
        for label in ("source", "module"):
            require(
                sha(Path(job[label])) == item[label]["sha256"], "changed render input"
            )
            scene = studio(side, samples)
            models = geometry(scene, job, label == "source", transparency=True)
            for obj, local in models:
                obj.matrix_world = orientation @ local
            bpy.context.view_layer.update()
            if label == "source":
                (x, z), scale = framing(models)
            scene.camera.location = (x, -9, z)
            scene.camera.data.ortho_scale = scale
            scene.render.filepath = str(work / item[label]["image"])
            if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
                raise RuntimeError(f"Render failed for {key} {label}")

    data["render"] = {
        "blender": bpy.app.version_string,
        "engine": "Cycles",
        "device": scene.cycles.device,
        "samples": samples,
        "size": side,
        "method": "Each pair shares an orthographic camera fitted to the source, five area lights and AgX Medium High Contrast. The module routes ColorMap alpha separately into Principled Alpha. These showcase views are separate from the historical opaque tests.",
    }
    (work / "data.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--blender", required=True, type=Path)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True)
    build(args.exe.resolve(), work)
    subprocess.run(
        [
            args.blender,
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            Path(__file__).resolve(),
            "--",
            work,
        ],
        check=True,
    )


if __name__ == "__main__":
    if "--" in sys.argv:
        params = sys.argv[sys.argv.index("--") + 1 :]
        render(Path(params[0]).resolve(), *map(int, params[1:]))
    else:
        main()
