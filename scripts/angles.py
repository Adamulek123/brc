"""Fresh, camera-matched Cycles and Studio comparisons for opaque models."""

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image
from runtime_probe import assemble_modules, run
from test_scene import verify
from test_worker import ask


def build(name, models, fit=True):
    source = Path(".local/surfaces")
    hashes = json.loads(Path("assets/surfaces.json").read_text())["models"]
    folder = run(name)
    if folder.exists() or not models or len(set(models)) != len(models):
        raise ValueError("Use a fresh run and distinct models")
    jobs = []
    with subprocess.Popen(
        [str(Path("target/release/brc").resolve()), "--worker"],
        text=True,
        encoding="utf-8",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as w:
        try:
            for model in models:
                src = source / (model + ".glb")
                assert hashlib.sha256(src.read_bytes()).hexdigest() == hashes[model]
                r = ask(
                    w,
                    {
                        "input": str(src),
                        "name": name + "-" + model,
                        "atlas_size": 512 if fit else 256,
                        "fit_studio_lighting": fit,
                    },
                )
                jobs.append(verify(r)[0])
        finally:
            w.stdin.close()
    assemble_modules(
        jobs[0], folder, [(f, "Angle" + str(i)) for i, f in enumerate(jobs)]
    )
    with (folder / "cycles.log").open("wb") as stream:
        subprocess.run(
            [
                os.environ.get("BLENDER", "blender"),
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                "blender/surface_views.py",
                "--",
                str(folder.resolve()),
                str(source.resolve()),
                *models,
            ],
            check=True,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
    views = []
    for i, (job, model) in enumerate(zip(jobs, models)):
        stage = json.loads((job / "stage/scene.brcstage").read_bytes())
        key = json.loads((job / "manifest.json").read_bytes())["studio_key"]
        module = "Angle" + str(i)
        cameras = json.loads((folder / (model + "-cameras.json")).read_bytes())
        for j, camera in enumerate(cameras):
            # Studio's Edit camera can remove roll. Align world up once for
            # the entire orbit, keeping the model and lighting fixed.
            basis = np.array(stage["basis"])[:3, :3]
            up = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])
            pivot = up @ basis.T
            pose = up @ np.array(camera)[:3]
            pose[:, 3] = (pose[:, 3] - pivot @ stage["center"]) * stage["scale"]
            views.append(
                {
                    "name": model + "-" + str(j),
                    "module": module,
                    "lighting": "neutral" if fit else "default",
                    "key": key,
                    "pivot": list(pivot.flatten()),
                    "pose": [*pose[:3, 3], *pose[:3, :3].flatten()],
                }
            )
    (folder / "views.json").write_text(json.dumps(views, indent=2))


def image(path):
    with Image.open(path) as im:
        w, h = im.size
        if w < h or h < 256 or w > 4096:
            raise ValueError("Invalid viewport")
        crop = im.crop(((w - h) // 2, 0, (w + h) // 2, h))
        return np.asarray(
            crop.convert("RGB").resize((256, 256), Image.Resampling.LANCZOS), float
        ) / 255, (w, h)


def score(folder):
    scores = {}
    viewport = None
    views = json.loads((folder / "views.json").read_bytes())
    if not views or len({v["name"].rsplit("-", 1)[0] for v in views}) * 3 != len(views):
        raise ValueError("Missing camera views")
    for v in views:
        name = v["name"]
        model, idx = name.rsplit("-", 1)
        if name in scores or idx not in {"0", "1", "2"}:
            raise ValueError("Invalid sample name")
        packet = run(folder.name + "-" + model) / "model/1.json"
        if v["key"] != "model/1-" + hashlib.sha256(packet.read_bytes()).hexdigest():
            raise ValueError("Changed packet for " + name)
        ref = (
            np.asarray(Image.open(folder / (name + ".png")).convert("RGBA"), float)
            / 255
        )
        dark, size = image(folder / (name + "-dark.jpg"))
        light, other = image(folder / (name + "-light.jpg"))
        viewport = viewport or size
        if size != other or size != viewport or ref.shape != (256, 256, 4):
            raise ValueError("Mismatched images")
        # White and black backdrops separate even black metal from the background.
        diff = np.mean(light - dark, axis=2)
        contrast = np.median(diff[:8])
        if contrast < 0.4:
            raise ValueError("Missing or stale backdrop " + name)
        actual = diff < contrast * 0.5
        target = ref[:, :, 3] >= 0.5
        if any(
            m.sum() < 100 or m[[0, -1]].any() or m[:, [0, -1]].any()
            for m in (actual, target)
        ):
            raise ValueError("Blank or clipped " + name)
        mask = actual & target
        if mask.sum() < 100:
            raise ValueError("No matching foreground " + name)
        delta = np.abs(dark - ref[:, :, :3])
        scores[name] = {
            "iou": float(mask.sum() / (actual | target).sum()),
            "rgb_mae": float(delta[mask].mean()),
            "pixels": int(mask.sum()),
            "key": v["key"],
        }
        heat = np.where(
            mask[:, :, None],
            delta,
            np.where((actual ^ target)[:, :, None], [1, 0, 1], 0),
        )
        Image.fromarray((heat * 255).astype("uint8")).save(
            folder / (name + "-diff.png")
        )
    failures = [k for k, v in scores.items() if v["iou"] < 0.95 or v["rgb_mae"] > 0.06]
    failures.sort(
        key=lambda k: max(0.95 - scores[k]["iou"], scores[k]["rgb_mae"] - 0.06),
        reverse=True,
    )
    report = {
        "backend": "Studio Edit vs Cycles",
        "lighting": sorted({v.get("lighting", "default") for v in views}),
        "viewport": viewport,
        "views": scores,
        "limits": {"min_iou": 0.95, "max_rgb_mae": 0.06},
        "failures": failures,
        "gate_passed": not failures,
    }
    (folder / "angles.json").write_text(json.dumps(report, indent=2))
    for k, v in scores.items():
        print(k, round(v["iou"], 4), round(v["rgb_mae"], 4))
    return not failures


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["build", "score"])
    p.add_argument("name")
    p.add_argument("models", nargs="*")
    p.add_argument("--gate", action="store_true")
    p.add_argument(
        "--fit-studio-lighting", action=argparse.BooleanOptionalAction, default=True
    )
    args = p.parse_args()
    if args.mode == "build":
        build(
            args.name,
            args.models or ["CompareMetallic", "CompareClearcoat", "CompareSheen"],
            args.fit_studio_lighting,
        )
    else:
        try:
            passed = score(run(args.name))
        except (OSError, ValueError, KeyError, TypeError) as error:
            p.error(str(error))
        if not passed and args.gate:
            raise SystemExit(1)
