"""First-use benchmark with a local installed BRC product and no project instructions."""
import argparse
import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from agent_client import BRC, HERE, OUT, ROOT, client, digest, save

BRIEFS = json.loads((HERE / "first_use.json").read_bytes())
COSTS = ["triangles", "parts", "texture_bytes", "packet_bytes"]
BOUNDARY = """BRC is installed in the BRC folder here, including its documentation. The supplied files are trusted.
Work only in this project folder. Use the installed product. No network, publishing, live sessions,
outside files, other projects or delegation. Keep the inputs and installation intact.
Use local files for any deliverables and summarize your results in the final reply.

"""


def install(root, binary=BRC, replay=None):
    build = root / "build"
    (build / "release").mkdir(parents=True)
    shutil.copyfile(binary, build / "release/brc.exe")
    if replay:
        original, = (replay / "build/dist").glob("*.zip")
        (build / "dist").mkdir()
        copy = build / "dist" / original.name
        shutil.copyfile(original, copy)
        archive = {"archive": str(copy), "sha256": json.loads((replay / "kit.json").read_bytes())["sha256"]}
    else:
        archive = json.loads(subprocess.check_output(
            [sys.executable, ROOT / "scripts/package.py"], cwd=ROOT,
            env={**os.environ, "CARGO_TARGET_DIR": str(build)}))
    installed = json.loads(subprocess.check_output(
        [sys.executable, ROOT / "scripts/kit.py", "--archive", archive["archive"],
         "--sha256", archive["sha256"], "--home", root / "install"], cwd=ROOT))
    save(root / "kit.json", installed)
    return Path(installed["executable"])


def sources():
    k = json.loads((ROOT / "assets/production/khronos.json").read_bytes())
    m = json.loads((ROOT / "assets/mobile/sources.json").read_bytes())
    forest = m["sources"]["mini-forest"]
    files = {Path(v["path"]).name: v for v in k["models"]}
    for v in m["models"] + forest["files"]:
        if "/mini-forest/" in v["path"]:
            files[v["path"].split("/mini-forest/")[1]] = {
                **v, "license": m["license"], "author": m["author"], "url": forest["url"]}
    files["Avocado.glb"] = {"path": "assets/Avocado.glb", "license": "CC0-1.0",
                            "provenance": "assets/README.md",
                            "sha256": "ccc9c3ce56423720b09399c2351537207cd5a65f859f9e6e2f30922762f3abd4"}
    return files


def copy_inputs(names, path, catalog=None):
    if catalog is None:
        catalog = sources()
    record = {}
    for name in names:
        source = catalog[name]
        dest = path / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / source["path"], dest)
        if digest(dest) != source["sha256"]:
            raise ValueError(f"Untrusted fixture {name}")
        record[name] = source
    return record


def brc(exe, cwd, *args):
    process = subprocess.run([exe, *args, "--json"], cwd=cwd, capture_output=True, timeout=360)
    reply = json.loads(process.stdout)
    if process.returncode != reply["exit"]:
        raise ValueError("BRC exit disagreement")
    return reply


def handoff(exe, case, folder):
    setup = case / "setup"
    setup.mkdir()
    record = copy_inputs(["Avocado.glb"], setup)
    command = ["optimize", "Avocado.glb", "--target", "roblox-mobile"]
    plan = brc(exe, setup, *command, "--plan")
    save(case / "setup-plan.json", plan)
    if plan["exit"] != 0:
        raise ValueError("Handoff preflight failed")
    build = brc(exe, setup, *command)
    save(case / "setup-build.json", build)
    good = setup / build["result"]["selected"]["module"]
    check = brc(exe, setup, "verify", good)
    save(case / "setup-check.json", check)
    if check["exit"] != 0:
        raise ValueError("Invalid handoff fixture")
    shutil.copyfile(good, folder / "drop-02.rbxmx")
    (folder / "drop-01.rbxmx").write_bytes(good.read_bytes()[:-317])
    (folder / "approved.txt").write_text(digest(good) + "\n", encoding="ascii")
    return record


def snapshot(folder):
    return {f.relative_to(folder).as_posix(): digest(f) for f in folder.rglob("*")
            if f.is_file() and not f.is_symlink()}


def attempt(case, name, exe, connection, note=False, task=None, catalog=None):
    command, env, info = connection
    if task is None:
        task = BRIEFS[name]
    folder = case / "project"
    folder.mkdir(parents=True)
    shutil.copytree(exe.parent, folder / "BRC")
    if note:
        with (folder / "BRC/START.md").open("a", encoding="utf-8") as start:
            start.write("\n\n" + (HERE / "first_use_note.md").read_text(encoding="utf-8"))
    provenance = (handoff(exe, case, folder) if name == "handoff"
                  else copy_inputs(task["files"], folder, catalog))
    save(case / "sources.json", provenance)
    save(case / "before.json", snapshot(folder))
    flags = ["exec", "--ephemeral", "--ignore-user-config", "--no-subagents",
             "--sandbox", "workspace-write", "--model", info["model"], "--json"]
    for setting in ["approval_policy=never", "model_provider=openai", "forced_login_method=chatgpt",
                    "model_reasoning_effort=low", "project_doc_max_bytes=0",
                    "windows.sandbox=unelevated", "sandbox_workspace_write.network_access=false"]:
        flags.extend(["-c", setting])
    prompt = BOUNDARY + task["brief"]
    (case / "prompt.txt").write_text(prompt, encoding="utf-8")
    save(case / "client.json", {**info, "flags": flags})
    start = time.monotonic()
    with (case / "events.jsonl").open("wb") as out, (case / "stderr.txt").open("wb") as err:
        proc = subprocess.run(command + flags + ["-"], cwd=folder, env=env, stdout=out,
                              stderr=err, input=prompt.encode(), timeout=480)
    seconds = round(time.monotonic() - start, 2)
    events = [json.loads(line) for line in (case / "events.jsonl").read_bytes().splitlines() if line]
    if proc.returncode or not events or events[-1]["type"] != "turn.completed":
        raise RuntimeError(f"Incomplete session, see {case}")
    items = [e["item"] for e in events if e["type"] == "item.completed"]
    answer = [i["text"] for i in items if i["type"] == "agent_message" and i.get("phase") == "final_answer"]
    (case / "answer.md").write_text("\n".join(answer), encoding="utf-8")
    calls = [i for i in items if i["type"] == "command_execution"]
    failures = [i["id"] for i in calls if i["status"] != "completed" or i.get("exit_code") != 0]
    stats = dict(seconds=seconds, commands=len(calls), nonzero=failures, usage=events[-1].get("usage"))
    save(case / "session.json", stats)
    print(name, stats, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="gpt-6.1-terra")
    parser.add_argument("--cases", nargs="+", choices=list(BRIEFS), default=list(BRIEFS))
    parser.add_argument("--note", action="store_true", help="Separate documentation intervention")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--against", type=Path, help="Reuse a prior run's release executable with the current kit")
    mode.add_argument("--replay-kit", type=Path, help="Reinstall the exact archive from a trusted local run")
    parser.add_argument("--blender", type=Path, help="Expose an installed Blender on PATH for the session")
    args = parser.parse_args()
    connection = client(args.model)
    if args.blender:
        blender = args.blender.resolve(strict=True)
        if not blender.is_file() or blender.name.lower() != "blender.exe":
            parser.error("Expected an installed blender.exe")
        env = connection[1]
        env["BLENDER"] = str(blender)
        env["PATH"] = str(blender.parent) + os.pathsep + env["PATH"]
    root = OUT / ("first-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    root.mkdir(parents=True)
    print(root, flush=True)
    save(root / "briefs.json", {k: BRIEFS[k] for k in args.cases})
    binary = BRC
    prior = args.against or args.replay_kit
    if prior:
        prior = prior.resolve()
        revision = json.loads((prior / "revision.json").read_bytes())
        binary = prior / "build/release/brc.exe"
        if digest(binary) != revision["binary"] or revision["client"] != connection[2]:
            raise ValueError("Baseline binary or client mismatch")
        for name in args.cases:
            if (prior / name / "prompt.txt").read_text(encoding="utf-8") != BOUNDARY + BRIEFS[name]["brief"]:
                raise ValueError(f"Changed prompt for {name}")
    exe = install(root, binary, prior if args.replay_kit else None)
    if prior:
        if digest(exe) != revision["binary"]:
            raise ValueError("Packaged executable differs from baseline")
        before = snapshot(Path(json.loads((prior / "kit.json").read_bytes())["executable"]).parent)
        after = snapshot(exe.parent)
        save(root / "kit-diff.json", {k: [before.get(k), after.get(k)] for k in sorted(before.keys() | after.keys())
                                      if before.get(k) != after.get(k)})
    save(root / "revision.json", {
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "binary": digest(exe), "client": connection[2], "note": args.note,
        "against": str(prior) if args.against else None,
        "replay_kit": str(prior) if args.replay_kit else None,
        "blender": digest(blender) if args.blender else None,
        "changes": subprocess.check_output(["git", "status", "--short"], cwd=ROOT, text=True).splitlines()})
    for name in args.cases:
        attempt(root / name, name, exe, connection, args.note)
    from first_grade import grade
    return grade(root)


if __name__ == "__main__":
    raise SystemExit(main())
