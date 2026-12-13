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


def prepare():
    ROOT.mkdir(exist_ok=True, parents=True)
    seed = ROOT / "split.key"
    if not seed.exists():
        with seed.open("xb") as f:
            f.write(secrets.token_bytes(32))
    key = seed.read_bytes()
    digests = set()
    for pack, expected in PACKS.items():
        dest = ROOT / (pack + ".zip")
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
            if pack == "food-kit":
                textures = ROOT / "Textures"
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
                    digests.add(digest)
                    model = ROOT / (digest + ".glb")
                    if (
                        not model.is_file()
                        or hashlib.sha256(model.read_bytes()).hexdigest() != digest
                    ):
                        model.write_bytes(data)
    ordered = sorted(digests, key=lambda d: hmac.digest(key, d.encode(), "sha256"))
    if len(ordered) < 600:
        raise ValueError("Corpus incomplete")
    return {"development": ordered[:60], "private": ordered[60:]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("split", choices=["prepare", "development", "private"])
    parser.add_argument("--name")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    sets = prepare()
    print({k: len(v) for k, v in sets.items()}, flush=True)
    if args.split != "prepare":
        if not args.name or not re.fullmatch("[a-zA-Z0-9_-]+", args.name):
            parser.error("Supply a fresh --name")
        if args.limit is not None and (args.split == "private" or args.limit < 1):
            parser.error("Use --limit only on development")
        dest = ROOT / args.name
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
