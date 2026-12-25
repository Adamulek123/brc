"""Copy only verified, explicitly selected Studio evidence into a fresh preview."""
import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import re
import shutil

from PIL import Image


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def folder(name):
    if not re.fullmatch(r"[\w-]+", name):
        raise ValueError("invalid run name")
    return Path("runs") / name


def environment(root, version, profile):
    # Hash the actual embedded renderer, including for previously built binaries.
    with (root / "Benchmark.rbxlx").open("rb") as place:
        prefix = place.read(1024 * 1024)
    module, end, _ = prefix.partition(b"]]></ProtectedString>")
    if not end:
        raise ValueError("missing embedded renderer")
    return dict(studio=version, profile=profile, renderer=hashlib.sha256(module).hexdigest(),
                adapter=digest(Path("scripts/studio-capture.js")),
                manager=digest(Path("scripts/managed-capture.js")),
                policy=digest(Path(__file__)))


def main(args):
    root = folder(args.run)
    scores = json.loads((root / "scores.json").read_bytes())
    if scores["backend"] != "preview":
        raise ValueError("expected preview")
    env = environment(root, args.version, args.profile)
    output = root / "captures"
    output.mkdir(exist_ok=True)
    plan = output / "plan.json"
    manifest = output / "verified.json"
    if manifest.exists():
        raise ValueError("use a fresh run")
    old = {}
    if args.reuse:
        source = folder(args.reuse) / "captures"
        prior = json.loads((source / "verified.json").read_bytes())
        if prior["environment"] == env:
            old = prior["frames"]
    frames = {}
    hits = []
    sizes = set()
    for key, record in scores["frames"].items():
        if args.only and not key.startswith(args.only + "/"):
            continue
        if not re.fullmatch(r"[a-zA-Z0-9_-]+/[0-9]+", key):
            raise ValueError(key)
        packet = digest(root / (key + ".json"))
        if record["packet"] != packet:
            raise ValueError("packet changed: " + key)
        identity = dict(packet=packet, fixture=record["fixture"])
        frames[key] = identity
        name = f"{key}-{packet}.b64"
        target = output / name
        previous = old.get(key, {})
        if all(previous.get(k) == v for k, v in identity.items()):
            original = source / name
            if original.is_file() and digest(original) == previous["bytes"]:
                hits.append(key)
                identity["from"] = args.reuse
        if args.action == "plan":
            if target.exists():
                raise ValueError("use a fresh capture directory")
            if "from" in identity:
                target.parent.mkdir(exist_ok=True)
                shutil.copyfile(original, target)
        else:
            encoded = target.read_bytes()
            raw = base64.b64decode(encoded.strip(), validate=True)
            with Image.open(io.BytesIO(raw)) as image:
                if image.format not in ("JPEG", "PNG") or not 256 <= image.height <= image.width <= 4096:
                    raise ValueError("invalid viewport")
                image.load()
                sizes.add(image.size)
            identity["bytes"] = hashlib.sha256(encoded).hexdigest()
            if "from" in identity and identity["bytes"] != previous["bytes"]:
                raise ValueError("changed cached image")
    if not frames or len(sizes) > 1:
        raise ValueError("empty selection or mixed viewport sizes")
    selection = dict(environment=env, reuse=args.reuse, hits=hits,
                     inputs={k: [v["packet"], v["fixture"]] for k, v in frames.items()})
    if args.action == "plan":
        with plan.open("x") as stream:
            json.dump(selection, stream)
        print(json.dumps(hits))
    else:
        if selection != json.loads(plan.read_bytes()):
            raise ValueError("capture inputs changed during run")
        with manifest.open("x") as stream:
            json.dump(dict(environment=env, frames=frames, viewport=sizes.pop()), stream, indent=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["plan", "finish"])
    parser.add_argument("run")
    parser.add_argument("version")
    parser.add_argument("profile")
    parser.add_argument("--reuse")
    parser.add_argument("--only")
    main(parser.parse_args())
