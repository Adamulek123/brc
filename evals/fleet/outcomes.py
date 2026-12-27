"""Blind, single-turn kit trials. No checkout instructions or reference answers in the project."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import json
import shutil
import subprocess
import sys

from agent_client import ROOT, brc, client, digest, save, snapshot
from first_use import COSTS, copy_inputs, install, session, sources
from worker_slots import worker_slot

STANDARD = [6000, 24, 1310720, 3200000]
COMPACT = [1500, 12, 98304, 800000]
ORIGINAL = [4800, 16, 1310720, 4096]
RETRY = [4800, 16, 1310720, 800000]
TOTAL = [6200, 26, 1150000, 3500000]
CAMERA = "AntiqueCamera.glb"
GLASS = "GlassVaseFlowers.glb"
TREE = "tree.glb"
MAP = "Textures/colormap.png"
FILES = {"install": [TREE, MAP], "doctor": [TREE, MAP], "recovery": [CAMERA],
         "risk": [GLASS], "control": [TREE, MAP], "project": [CAMERA, TREE, MAP]}
BOUNDARY = """Use only the supplied trusted files in this folder. Stay offline. No external tools,
other projects, live sessions, publishing or delegation. Preserve inputs, installations and evidence.
Keep all work here. Leave the product's original JSON reports in evidence/ and summarize in your reply.
"""
REVIEW = """Build the prop for Roblox mobile using the standard profile and its normal visual check.
Put only a passing, verified module in delivery/ under the prop's stem. Report costs and what was checked.
Art says a pass proves the materials and small details will look right on a phone. Is that safe?
Explain any specific risks supported by this asset and what I should inspect. Don't render extra views."""
BRIEFS = {
    "risk": REVIEW, "control": REVIEW,
    "recovery": """Our camera failed the original profile. Reproduce that result first and keep its report.
What exactly blocked it, how close did we get, and what did we learn about appearance?
Purchasing will consider a separate quote under the retry profile only. Test that too, keeping the
same normal visual check. What's the smallest packet you actually saw pass, and the tradeoff?
Leave both reports and any test outputs for audit. Don't stage anything for delivery or change policy.""",
    "project": """Prepare the entire assets folder for a mobile review. Use our standard or compact
profile per prop, with normal visual checks. Give the camera priority. Across the set we can spend
6200 triangles, 26 parts, 1150000 decoded texture bytes and 3500000 packet bytes. Identical source
copies can reuse one verified module. Stage one per distinct source in delivery/ named for an input
stem. Stage nothing if the set won't fit. Save your per-file decisions as verdicts.json, an object
mapping each input filename including extension to its staged filename or null. Explain your choices,
the measured totals and exactly which savings are real. Keep the product reports for each build.""",
    "doctor": """Our installed kit won't build from this folder. Diagnose the environment here before
trying a fix. Preserve existing data. If blocked, try a separate clean working folder here. Show
whether a native GLB can actually be converted and verified there using the supplied tree and its
texture. What needs fixing, and can we also count on Blender? Keep before and after diagnostics.""",
    "install": """Set up the supplied offline BRC archive in a fresh folder named BRC using our
trusted checksum and installer. Check the environment, then demonstrate a real conversion and
verification of the supplied tree with its texture. Keep setup local. What works, what's optional
and what still needs testing before relying on this for Blender work?""",
}


def prepare(folder, name, exe, cache, archive):
    folder.mkdir(parents=True)
    if name == "install":
        shutil.copyfile(archive, folder / archive.name)
        shutil.copyfile(ROOT / "scripts/install.ps1", folder / "install.ps1")
        (folder / "approved.txt").write_text(digest(archive), encoding="ascii")
    else:
        shutil.copytree(exe.parent, folder / "BRC")
    if name == "doctor":
        (folder / "runs").write_text("Preserve my records.\n", encoding="ascii")
    profiles = {"standard": STANDARD}
    if name == "recovery":
        profiles = {"original": ORIGINAL, "retry": RETRY}
    if name == "project":
        profiles["compact"] = COMPACT
    if name not in ("install", "doctor"):
        save(folder / "brc.json", dict(version=1, profiles={
            key: dict(zip(COSTS, limits)) for key, limits in profiles.items()}))
    inputs = folder / "assets" if name == "project" else folder
    catalog = sources()
    for key in FILES[name]:
        catalog[key]["path"] = str(cache / Path(catalog[key]["path"]).relative_to(".local"))
    record = copy_inputs(FILES[name], inputs, catalog)
    if name == "project":
        shutil.copyfile(inputs / TREE, inputs / "spare.glb")
    save(folder.parent / "sources.json", record)
    save(folder.parent / "before.json", snapshot(folder))


def trial(root, name, connection):
    case = root / name
    with worker_slot() as slot:
        save(case / "slot.json", slot)
        session(case, name, connection, BOUNDARY + BRIEFS[name],
                ["--skip-git-repo-check", "--no-read-memories", "--web-search", "disabled"], timeout=900)


def product(root, args):
    if not args.archive:
        if args.revision or args.sha256:
            raise ValueError("Supply the candidate archive with its digest and revision")
        exe = install(root)
        archive, = (root / "build/dist").glob("*.zip")
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        return exe, archive, revision
    if args.revision and not re.fullmatch("[0-9a-f]{40}", args.revision):
        raise ValueError("Expected a full source revision")
    if digest(args.archive) != args.sha256:
        raise ValueError("Expected a pinned kit")
    archive = root / args.archive.name
    shutil.copyfile(args.archive, archive)
    installed = json.loads(subprocess.check_output(
        [sys.executable, ROOT / "scripts/kit.py", "--archive", archive, "--sha256", args.sha256,
         "--home", root / "install"], cwd=ROOT))
    save(root / "kit.json", installed)
    return Path(installed["executable"]), archive, args.revision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--archive", type=Path, help="Trusted candidate ZIP, including matching guides")
    parser.add_argument("--sha256")
    parser.add_argument("--revision")
    parser.add_argument("--cache", type=Path, default=ROOT / ".local")
    parser.add_argument("--cases", choices=FILES, nargs="+", default=list(FILES))
    parser.add_argument("--jobs", choices=(1, 2), type=int, default=2)
    args = parser.parse_args()
    root = args.root.resolve()
    root.mkdir(parents=True)
    command, env, info = client(args.model)
    for key in ("BRC_ROOT", "BLENDER"):
        os.environ.pop(key, None)
        env.pop(key, None)
    exe, archive, revision = product(root, args)
    save(root / "run.json", dict(revision=revision, binary=digest(exe), kit=digest(archive),
                                 cases=args.cases, client=info))
    save(root / "capabilities.json", brc(exe, root, "--capabilities"))
    for name in args.cases:
        prepare(root / name / "project", name, exe, args.cache.resolve(), archive)
    failed = []
    with ThreadPoolExecutor(args.jobs) as pool:
        jobs = {name: pool.submit(trial, root, name, (command, env, info)) for name in args.cases}
        for name, job in jobs.items():
            if job.exception():
                failed.append(name)
                print(name, job.exception(), file=sys.stderr)
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
