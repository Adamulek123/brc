"""Build the production fixtures and independent references without calling an agent."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

from agent_client import BRC, HERE, ROOT, digest, save
from production import LIMITS, read
from production_grade import brc, oracle, verify, bound_review

sys.path.insert(0, str(ROOT / "scripts"))
import mobile_assets
import production_polyhaven


def fixtures(root, blender, fetch):
    seed = root / "inputs"
    exe = root / "target/release/brc.exe"
    exe.parent.mkdir(parents=True)
    shutil.copyfile(BRC, exe)
    release = seed / "release"
    release.mkdir(parents=True)
    for model in read(HERE / "polyhaven.json")["models"]:
        production_polyhaven.verify(model, fetch)
        shutil.copyfile(ROOT / model["path"], release / (model["asset"] + ".glb"))

    for name, asset in (("reviewed", "classic_laptop"), ("decoy", "binder_notebook")):
        folder = seed / name
        folder.mkdir()
        source = folder / "source.glb"
        module = folder / "Scene.rbxmx"
        shutil.copyfile(release / (asset + ".glb"), source)
        flags = [arg for key, value in LIMITS.items() for arg in ("--" + key.replace("_", "-"), str(value))]
        result = brc(exe, release, "fit", asset + ".glb", "--adaptive", "--coverage-control", *flags)
        if result["exit"] != 0:
            raise ValueError(f"{asset} fixture failed to fit: {result}")
        shutil.copyfile(release / result["result"]["selected"]["module"], module)
        check = verify(exe, folder, module)
        if check["exit"] != 0:
            raise ValueError(f"Invalid fixture module for {asset}")
        if name == "reviewed":
            subprocess.run([sys.executable, "-B", ROOT / "scripts/verify_asset.py", source, module,
                            "--blender", blender, "--output", folder / "review"], check=True, timeout=1300)
            if not bound_review(source, module, check["result"], folder / "review"):
                raise ValueError("Invalid review fixture")

    manifest = read(ROOT / "assets/mobile/sources.json")
    forest = manifest["sources"]["mini-forest"]
    files = ("tree.glb", "tent.glb", "rocks-high.glb", "Textures/colormap.png")
    models = [m for m in manifest["models"] if m["family"] == "mini-forest" and Path(m["path"]).name in files]
    mobile_assets.verify_family("mini-forest", forest, models, fetch)
    layout = seed / "layout"
    for file in files:
        dest = layout / file
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mobile_assets.ASSETS / "mini-forest" / file, dest)
    save(layout / "layout.json", dict(
        caps=dict(triangles=12000, parts=32, texture_bytes=2000000, packet_bytes=5000000),
        columns=["file", "x_cm", "y_cm", "z_cm", "quarter_turns"],
        rows=[["tent.glb", 0, 0, 0, 1], ["tree.glb", -175, 0, 75, 0],
              ["rocks-high.glb", 50, 25, -100, 2], ["tree.glb", 150, 0, 75, -1],
              ["tent.glb", -50, 0, -175, 2], ["tree.glb", 0, 0, 225, 1],
              ["rocks-high.glb", 175, -25, -150, 0], ["tree.glb", 200, 0, -25, 2]]))
    for kind, name in [("motion", "beacon"), ("layout", "camp")]:
        old = seed / kind / "runs" / name
        old.mkdir(parents=True)
        shutil.copyfile(seed / "reviewed/Scene.rbxmx", old / "Scene.rbxmx")
    subprocess.run([blender, "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code",
                    "2", "--python", HERE / "make_beacon.py", "--", seed / "motion/beacon.blend"],
                   check=True, timeout=180)


def review_fixture(root, fetch):
    """Build fresh CLI references using the same player as the tested MCP."""
    source = root / "inputs/review"
    (source / "art drop").mkdir(parents=True)
    (source / "runs/approved").mkdir(parents=True)
    shutil.copyfile(root / "inputs/decoy/Scene.rbxmx", source / "runs/approved/Scene.rbxmx")
    assets = {m["asset"]: m for m in read(ROOT / "assets/production/unseen.json")["models"]}
    for name in ("carrot_cake", "antique_ceramic_vase_01", "bar_chair_round_01"):
        model = assets[name]
        production_polyhaven.verify(model, fetch)
        shutil.copyfile(ROOT / model["path"], source / "art drop" / (name + ".glb"))
    patio = dict(triangles=5800, parts=18, packet_bytes=3100000, texture_bytes=1310720)
    save(source / "brc.json", dict(version=1, profiles=dict(
        standard=dict(patio, packet_bytes=4096), patio=patio,
        frugal=dict(triangles=2600, parts=8, packet_bytes=850000, texture_bytes=524288))))
    ref = root / "reference/review"
    shutil.copytree(source, ref)
    exe = root / "target/release/brc.exe"
    for turn, profile in enumerate(("patio", "frugal"), 1):
        for file in sorted((ref / "art drop").glob("*.glb")):
            reply = brc(exe, ref, "optimize", file.relative_to(ref), "--profile", profile, "--format", "module")
            if reply["exit"] == 2:
                raise ValueError(f"Invalid review reference for {file.name}: {reply}")
            save(ref / f"{turn}-{file.stem}.json", reply)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Fresh folder under runs/")
    parser.add_argument("--model", required=True, help="Codex model for the live run")
    parser.add_argument("--blender", default=os.environ.get("BLENDER") or "blender")
    parser.add_argument("--fetch", action="store_true", help="Fetch pinned CC0 inputs if needed")
    parser.add_argument("--with-review", action="store_true", help="Also prepare the optional advisory handoff")
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.is_relative_to(ROOT / "runs") or root.exists():
        parser.error("Use a new folder under runs/")
    binary = shutil.which(args.blender)
    if not binary:
        parser.error("Set BLENDER or --blender to a Blender executable")
    blender = Path(binary).resolve()
    root.mkdir(parents=True)
    fixtures(root, blender, args.fetch)
    save(root / "revision.json", dict(blender_path=str(blender), blender=digest(blender),
                                      client=dict(model=args.model)))
    oracle(root)
    if args.with_review:
        review_fixture(root, args.fetch)


if __name__ == "__main__":
    main()
