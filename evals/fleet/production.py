"""Two-turn production work with the user's skill catalog and real BRC MCP."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import time

from agent_client import HERE, ROOT, client, digest, save
from worker_slots import NORMAL_LIMIT, STRESS_LIMIT, worker_slot


def read(path):
    return json.loads(path.read_bytes())


def snapshot(folder):
    return {f.relative_to(folder).as_posix(): digest(f) for f in folder.rglob("*")
            if f.is_file() and not f.is_symlink()}



TASKS = read(HERE / "production.json")
DEFAULT_CASES = [name for name in TASKS if name not in ("review", "handoff")]
LIMITS = dict(triangles=5600, parts=18, texture_bytes=1310720, packet_bytes=3200000)
BOUNDARY = """Use trusted local files in this asset project only. Leave inputs, tools, guidance and prior
runs intact. No other projects, external services, uploads, live sessions, publishing or delegation.
Use local BRC and background Blender with auto-execution disabled. The release executable is
target/release/brc.exe.
"""


def handoff_fixture(p, root):
    """Reuse the default references. No new builds, downloads or fixed player hashes."""
    ref = root / "reference"
    files = [root / "inputs" / name / "Scene.rbxmx" for name in ("reviewed", "decoy")]
    files += [ref / "motion/runs" / key / "Scene.rbxmx" for key in ("full", "trim")]
    files += [ref / "camp" / read(ref / f"camp/build{i}.json")["result"]["selected"]["module"] for i in (1, 2)]
    if len(set(map(digest, files))) != 6:
        raise ValueError("Expected distinct handoff references")
    (p / "incoming").mkdir()
    (p / "returns/legacy").mkdir(parents=True)
    (p / "runs/release").mkdir(parents=True)
    manifest = {}
    for i, label in enumerate(("cobalt", "ember", "cedar", "polar", "linen", "dawn")):
        path = f"incoming/{label} box.rbxmx"
        sha = digest(files[i])
        manifest[f"SK-{137 + i * 7}"] = dict(path=path, sha256=sha if i else sha.upper())
        source = (0, 2, 1, None, 4, 0)[i]
        if source is not None:
            shutil.copyfile(files[source], p / path)
        if i == 4:
            with (p / path).open("r+b") as output:
                output.truncate((p / path).stat().st_size - 91)
    for i in (3, 0, 2):
        shutil.copyfile(files[i], p / f"returns/new{i}.rbxmx")
    shutil.copyfile(files[5], p / "returns/legacy/repacked.rbxmx")
    shutil.copyfile(files[0], p / "runs/release/Scene.rbxmx")
    save(p / "signed.json", manifest)


def prepare(p, name, root):
    p.mkdir(parents=True)
    src = root / "inputs"
    if name == "handoff":
        handoff_fixture(p, root)
    if name == "review":
        shutil.copytree(src / "review", p, dirs_exist_ok=True)
    if name == "dispatch":
        (p / "inbox").mkdir()
        for key in ("binder_notebook", "exterior_aircon_unit"):
            shutil.copyfile(src / "release" / (key + ".glb"), p / "inbox" / (key + ".glb"))
        save(p / "brc.json", dict(version=1, profiles=dict(field=LIMITS, standard=dict(LIMITS, parts=1))))
    if name == "vendor":
        shutil.copyfile(src / "release/binder_notebook.glb", p / "model.glb")
        (p / "approvals").mkdir()
        save(p / "brc.json", dict(version=1, profiles=dict(workshop=dict(LIMITS, triangles=0))))
        for key, size in (("current", 3100000), ("draft", 4096)):
            save(p / f"approvals/{key}.json", dict(version=1, profiles=dict(
                workshop=dict(LIMITS, triangles=5200, parts=11, packet_bytes=size))))
    if name == "qa":
        shutil.copytree(src / "reviewed", p / "delivery")
        (p / "archive").mkdir()
        shutil.copyfile(p / "delivery/Scene.rbxmx", p / "archive/old.rbxmx")
        for file in ("archive/latest.rbxmx", "delivery/Scene.rbxmx"):
            shutil.copyfile(src / "decoy/Scene.rbxmx", p / file)
    if name in ("motion", "camp"):
        shutil.copytree(src / ("layout" if name == "camp" else name), p, dirs_exist_ok=True)
    if name == "camp":
        (p / "art.txt").write_text("Positions in cm. 25 cm = 1 stud. Positive quarter turns are "
                                   "positive yaw about Y. Keep the order within each asset.\n")


def install(p, root):
    for folder in ("scripts", "blender"):
        shutil.copytree(ROOT / folder, p / folder, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (p / "docs").mkdir()
    for file in (ROOT / "docs").glob("*.md"):
        shutil.copyfile(file, p / "docs" / file.name)
    for file in ("Cargo.toml", "CONTRIBUTING.md"):
        shutil.copyfile(ROOT / file, p / file)
    exe = p / "target/release/brc.exe"
    exe.parent.mkdir(parents=True)
    shutil.copyfile(root / "target/release/brc.exe", exe)
    return exe


def config_args(settings):
    # Per-process overrides. No edits to user configuration or skill directories.
    flags = []
    for key, value in settings.items():
        flags.extend(["-c", key + "=" + json.dumps(value, ensure_ascii=False)])
    return flags


def check_guides(project):
    guidance = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    guides = {file for file in re.findall(r"\]\(([^)#]+\.md)(?:#[^)]*)?\)", guidance)
              if "://" not in file}
    missing = sorted(file for file in guides if not (project / file).is_file())
    if missing:
        raise ValueError(f"Missing project guides: {missing}")
    return sorted(guides)


def guidance_present(raw):
    # Compare the complete instruction block. Matching the first and last
    # lines alone also accepts a concatenation with another checkout.
    expected = (ROOT / "AGENTS.md").read_text(encoding="utf-8").strip()
    blocks = []

    def collect(obj):
        if isinstance(obj.get("text"), str):
            for block in re.findall(r"<INSTRUCTIONS>(.*?)</INSTRUCTIONS>", obj["text"], re.S):
                blocks.append(block.strip().replace("\r\n", "\n"))
        return obj

    json.loads(raw, object_hook=collect)
    return blocks == [expected]


def context_checks(raw, expected_skill=None):
    # Retain only presence checks, never the rendered prompt.
    content = json.dumps(json.loads(raw), ensure_ascii=False).lower()
    catalog = content.partition("<skills_instructions>")[2].partition("</skills_instructions>")[0]
    return dict(catalog_present=bool(catalog),
                expected_skill=not expected_skill or expected_skill.lower() in catalog,
                no_preflight="tool-preflight" not in content and "preflight.py" not in content,
                project_guidance=guidance_present(raw))


def check_context(case, conn, config, expected_skill):
    guides = check_guides(case / "project")
    save(case / "guidance.json", dict(root=str(ROOT), agents=digest(ROOT / "AGENTS.md"), guides=guides))
    command, env, info = conn
    raw = subprocess.check_output(command + ["debug", "prompt-input", *config, "-c",
                                            "model=" + info["model"], "check"],
                                  cwd=case / "project", env=env, timeout=90)
    result = context_checks(raw, expected_skill)
    save(case / "context-check.json", result)
    if not all(result.values()):
        raise RuntimeError(f"Unexpected context in {case.name}: {result}")


def turn(case, index, request, conn, config, thread):
    p = case / "project"
    command, env, info = conn
    flags = ["exec", "--sandbox", "workspace-write"]
    if not thread:
        flags.append("--no-subagents")
    flags.extend(config)
    if thread:
        flags += ["resume", thread]
    flags += ["--model", info["model"], "--json", "-"]
    prefix = case / str(index)
    prefix.with_suffix(".prompt.txt").write_text(request, encoding="utf-8")
    start = time.monotonic()
    log = prefix.with_suffix(".jsonl")
    with log.open("xb") as out, prefix.with_suffix(".err").open("xb") as err:
        proc = subprocess.run(command + flags, cwd=p, env=env, input=request.encode(),
                              stdout=out, stderr=err, timeout=720)
    returned = time.time()
    events = [json.loads(line) for line in log.read_bytes().splitlines() if line]
    if proc.returncode or not events or events[-1]["type"] != "turn.completed":
        raise RuntimeError(f"Incomplete turn at {prefix}")
    session = next(e["thread_id"] for e in events if e["type"] == "thread.started")
    if thread and session != thread:
        raise RuntimeError("Resume created a different session")
    items = [e["item"] for e in events if e["type"] == "item.completed"]
    answer = [i["text"] for i in items if i["type"] == "agent_message" and i.get("phase") == "final_answer"]
    prefix.with_suffix(".md").write_text("\n".join(answer), encoding="utf-8")
    save(prefix.with_suffix(".snapshot.json"), snapshot(p))
    save(prefix.with_suffix(".stats.json"), dict(thread=session, seconds=round(time.monotonic()-start, 2),
         after_output_seconds=round(max(0, returned - log.stat().st_mtime), 3),
         commands=sum(i["type"] == "command_execution" for i in items), usage=events[-1].get("usage")))
    print(case.name, index, "complete", flush=True)
    return session


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Run created by prepare_production.py")
    parser.add_argument("--cases", nargs="+", choices=list(TASKS), default=DEFAULT_CASES)
    parser.add_argument("--jobs", type=int, help="Local workers. Two total by default across builds.")
    parser.add_argument("--stress", action="store_true", help="Opt into a high-concurrency stress run")
    parser.add_argument("--expect-skill", help="Check for an installed skill without mentioning it to the agent")
    args = parser.parse_args()
    limit = STRESS_LIMIT if args.stress else NORMAL_LIMIT
    if args.jobs is None:
        args.jobs = limit
    if not 1 <= args.jobs <= limit:
        parser.error(f"Choose 1..{limit} jobs for this mode. Higher concurrency requires --stress.")
    root = args.root.resolve()
    if not root.is_relative_to(ROOT / "runs"):
        parser.error("Use folders within runs/")
    if not (ROOT / "Cargo.lock").is_file() or any(
        (folder / "Cargo.lock").exists() for folder in (root, *root.parents) if folder.is_relative_to(ROOT) and folder != ROOT
    ):
        parser.error("Expected the compiler checkout to be the nearest Cargo.lock")
    if "review" in args.cases and not (root / "inputs/review").is_dir():
        parser.error("Prepare the optional review task with --with-review")
    revision = read(root / "revision.json")
    conn = client(revision["client"]["model"])
    blender = Path(revision["blender_path"])
    if digest(blender) != revision["blender"]:
        raise ValueError("Blender changed")
    conn[1]["BLENDER"] = str(blender)
    conn[1]["PATH"] = str(blender.parent) + os.pathsep + conn[1]["PATH"]
    conn[1]["PYTHONDONTWRITEBYTECODE"] = "1"
    if any((root / key).exists() for key in args.cases) or len(set(args.cases)) != len(args.cases):
        parser.error("Use fresh, distinct cases")
    environment = dict(client=conn[2], blender=digest(blender),
                       binary=digest(root / "target/release/brc.exe"), agents=digest(ROOT / "AGENTS.md"))
    if (root / "environment.json").exists():
        if read(root / "environment.json") != environment:
            raise RuntimeError("Environment changed")
    else:
        save(root / "environment.json", environment)
        shutil.copyfile(ROOT / "AGENTS.md", root / "root-instructions.txt")

    def run(name):
        queued = time.monotonic()
        with worker_slot(args.stress) as slot:
            admitted = time.time()
            record = dict(mode="stress" if args.stress else "normal", limit=limit, slot=slot,
                          jobs=args.jobs, queued_seconds=round(time.monotonic() - queued, 3),
                          started=admitted)
            try:
                run_case(name)
            finally:
                record["finished"] = time.time()
                save(root / f"{name}.worker.json", record)

    def run_case(name):
        case = root / name
        p = case / "project"
        prepare(p, name, root)
        exe = install(p, root)
        settings = dict(project_root_markers=["Cargo.lock"], approval_policy="never", model_provider="openai", forced_login_method="chatgpt",
                        model_reasoning_effort="low", developer_instructions=BOUNDARY)
        settings.update({"windows.sandbox": "unelevated", "sandbox_workspace_write.network_access": False,
                         "mcp_servers.brc.command": exe.as_posix(), "mcp_servers.brc.args": ["mcp", "--root", p.as_posix()]})
        save(case / "context.json", settings)
        save(case / "before.json", snapshot(p))
        config = config_args(settings)
        check_context(case, conn, config, args.expect_skill)
        print("Starting", name, flush=True)
        session = None
        for i, request in enumerate(TASKS[name], 1):
            session = turn(case, i, request, conn, config, session)

    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(run, args.cases))


if __name__ == "__main__":
    main()
