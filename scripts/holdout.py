"""Build a reproducible local split without exposing the private assignment to the compiler."""

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(".local/holdout")
PACKS = {
    "furniture-kit": "e67652d0932cee41683f74711c03d3e192a2af9979ef8e6b237711f5482d46b0",
    "food-kit": "cdad90853682499b94c9fda2f87678b24bfd8f3264e0ed323f6b6a27fd7c6f6f",
    "nature-kit": "fa7974a0d342bfe63c38664ba9f8ec1a4aab8ea25f099bdc56870e33588c4d9d",
}


FRESH = {
    "city-kit-commercial": "f8b09b081c2bb88bcc126e2dec1cb40fd0dad7e7e591b6c26aaefe96fb35276b",
    "watercraft-kit": "cd1470c1cf441c7f46d0944ae6d0d897242365dc97677c5079b3238965d659f3",
    "city-kit-suburban": "5869c35cf30b1c87bdb2d197b6d325eebadd2ef08ea27f04797e8e08d77a9a39",
    "fantasy-town-kit": "1a7530c09f4d2fa2cdee259876f089334f8b1f27fa86a0c4f54ef86cdd8676ef",
    "castle-kit": "921f3f73927bb23106cae34bc21d5ab4b033a9fc120475e96f714a406e3169df",
    "car-kit": "fac7dacac5c7874348cf19729af3ef205f3d366493edaf0a827d93f4fdf3d0c4",
}


def directory(fresh):
    return Path(".local/fresh") if fresh else ROOT


def prepare(fresh=False):
    root = directory(fresh)
    root.mkdir(exist_ok=True, parents=True)
    seed = root / "split.key"
    if not seed.exists():
        with seed.open("xb") as f:
            f.write(secrets.token_bytes(32))
    key = seed.read_bytes()
    if len(key) != 32:
        raise ValueError(f"Damaged split key at {seed}, expected 32 bytes")
    digests = set()
    seen = set()
    for pack, expected in (FRESH if fresh else PACKS).items():
        dest = root / (pack + ".zip")
        if not dest.exists():
            url = "https://kenney.nl/assets/" + pack
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
            page = opener.open(url, timeout=60).read().decode()
            code = re.search("data-download-id='([0-9a-f]+)'", page)[1]
            req = urllib.request.Request(
                "https://kenney.nl/download-link/" + code, headers={"Referer": url}
            )
            link = json.load(opener.open(req, timeout=60))["url"]
            data = opener.open(link, timeout=120).read()
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f"Unreviewed release on {url}")
            dest.write_bytes(data)
        if hashlib.sha256(dest.read_bytes()).hexdigest() != expected:
            raise ValueError("Invalid archive " + pack)
        with zipfile.ZipFile(dest) as z:
            base = root / pack if fresh else root
            base.mkdir(exist_ok=True)
            if pack == "food-kit" or fresh:
                textures = base / "Textures"
                textures.mkdir(exist_ok=True)
                (textures / "colormap.png").write_bytes(
                    z.read("Models/GLB format/Textures/colormap.png")
                )
            if b"CC0" not in z.read("License.txt"):
                raise ValueError("Missing CC0 license")
            for name in z.namelist():
                if name.lower().endswith(".glb"):
                    data = z.read(name)
                    digest = hashlib.sha256(data).hexdigest()
                    if digest in seen:
                        continue
                    seen.add(digest)
                    digests.add(pack + "/" + digest if fresh else digest)
                    model = base / (digest + ".glb")
                    if (
                        not model.is_file()
                        or hashlib.sha256(model.read_bytes()).hexdigest() != digest
                    ):
                        model.write_bytes(data)
    ordered = sorted(digests, key=lambda d: hmac.digest(key, d.encode(), "sha256"))
    if fresh:
        if len(ordered) != 420:
            raise ValueError("Incomplete new pool")
        # Entire libraries stay outside development, including their palettes.
        dev = [
            s
            for s in ordered
            if s.startswith(("watercraft-kit/", "city-kit-commercial/"))
        ]
        return {"development": dev, "private": [s for s in ordered if s not in dev]}
    if len(ordered) < 600:
        raise ValueError("Corpus incomplete")
    return {"development": ordered[:60], "private": ordered[60:]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("split", choices=["prepare", "development", "private"])
    parser.add_argument("--name")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()
    sets = prepare(args.fresh)
    print({k: len(v) for k, v in sets.items()}, flush=True)
    if args.split != "prepare":
        if not args.name or not re.fullmatch("[a-zA-Z0-9_-]+", args.name):
            parser.error("Supply a fresh --name")
        if args.limit is not None and (args.split == "private" or args.limit < 1):
            parser.error("Use --limit only on development")
        dest = directory(args.fresh) / args.name
        dest.mkdir()
        sources = sets[args.split][: args.limit]
        (dest / "sources.json").write_text(json.dumps(sources))
        with (dest / "blender.log").open("wb") as log:
            subprocess.run(
                [
                    os.environ.get("BLENDER", "blender"),
                    "-b",
                    "--factory-startup",
                    "--disable-autoexec",
                    "-t",
                    "4",
                    "--python-exit-code",
                    "1",
                    "--python",
                    "blender/oracle.py",
                    "--",
                    str(dest.resolve()),
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
