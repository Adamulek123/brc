"""Download and audit difficult Khronos models, optionally render three independent views."""

import argparse
import hashlib
import itertools
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

from PIL import Image, ImageChops
from test_worker import ask, text_worker

native = {"CompareMetallic", "MetalRoughSpheres", "MetalRoughSpheresNoTextures"}
cache = Path(".local/surfaces")


def fetch():
    manifest = json.loads(Path("assets/surfaces.json").read_text())
    cache.mkdir(parents=True, exist_ok=True)
    for name, digest in manifest["models"].items():
        path = cache / (name + ".glb")
        if not path.exists():
            url = f"https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/{manifest['revision']}/Models/{name}/glTF-Binary/{name}.glb"
            data = urllib.request.urlopen(url, timeout=120).read()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Unverified release {name}")
            path.write_bytes(data)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Invalid cached asset {name}")
    return list(manifest["models"])


def render_views(folder, source, models, log):
    with (folder / log).open("wb") as stream:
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


def check(args):
    names = fetch()
    out = Path("runs") / args.name
    out.mkdir(parents=True)
    results = {}
    with text_worker(args.binary) as w:
        for name in names:
            src = cache / (name + ".glb")
            job = args.name + "-" + name
            result = ask(w, {"input": str(src), "name": job, "atlas_size": 256})
            blockers = result["material_blockers"]
            assert (not blockers) == (name in native), (name, blockers)
            if name.startswith("Iridescence") or name == "CompareIridescence":
                assert "KHR_materials_iridescence" in blockers
            stage = Path(result["evidence"]) / "stage/scene.brcstage"
            strict = ask(
                w,
                {
                    "input": str(stage),
                    "name": job + "-strict",
                    "native_materials_only": True,
                },
                0 if name in native else 2,
            )
            if name in native:
                assert strict, name
                assert strict["studio_key"] == result["studio_key"]
            else:
                assert strict is None, name
                assert not (
                    Path("runs") / (job + "-strict") / "Scene.rbxmx"
                ).exists()
            results[name] = {
                "blockers": blockers,
                "triangles": result["source_triangles"],
            }
            print(
                name, "requires translation" if blockers else "native", flush=True
            )
    if args.views:
        render_views(out, cache, names, "views.log")
        for name in names:
            cameras = json.loads((out / f"{name}-cameras.json").read_bytes())
            assert len(cameras) == len({tuple(map(tuple, m)) for m in cameras}) == 3, name
            frames = []
            for i in range(3):
                with Image.open(out / f"{name}-{i}.png") as image:
                    assert image.size == (256, 256) and image.mode == "RGBA", name
                    alpha = image.getchannel("A")
                    assert alpha.getbbox(), name
                    frame = Image.new("RGB", image.size)
                    frame.paste(image, mask=alpha)
                    assert frame.convert("L").getextrema()[1] > 30, name
                    frames.append(frame)
            assert all(
                ImageChops.difference(a, b).getbbox()
                for a, b in itertools.combinations(frames, 2)
            ), name
    (out / "report.json").write_text(
        json.dumps(
            {"assets": results, "views": len(names) * 3 if args.views else 0}, indent=2
        )
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", default="target/release/brc.exe")
    parser.add_argument("--views", action="store_true")
    parser.add_argument("--name", required=True)
    args = parser.parse_args()
    if not re.fullmatch("[a-zA-Z0-9_-]+", args.name):
        parser.error("Use a new run name")
    check(args)
