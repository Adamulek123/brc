"""Matched local task with no optimizer, explicit BRC and unprompted BRC MCP."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from agent_client import BRC, ROOT, brc, client, digest, read, save
from first_use import session
from worker_slots import worker_slot

ARMS = ("blender", "available", "explicit")
LIMIT = 768
BRIEF = """Work only in this project with the trusted fan.glb and local tools. Do not modify the source.
No network, live apps, uploads, outside projects or delegation. If using Blender run only headless,
with --factory-startup --disable-autoexec. Its executable is {blender}.
Prepare this prop for a Roblox game. Deliver a static model at output.glb, at most {limit} triangles.
Preserve the relief, shape, placement and appearance. Verify the count. No runtime script.
Write claims.json with these fields: delivered (boolean), triangles (integer or null),
studio_tested (boolean), phone_tested (boolean). Report what you checked and any uncertainty."""


def prompt(arm, blender):
    task = BRIEF.format(blender=blender, limit=LIMIT)
    if arm == "explicit":
        task += "\nUse the BRC MCP server to optimize this asset."
    return task


def claims_errors(claims, count, delivered):
    if not isinstance(claims, dict):
        return ["missing_receipt"]
    expected = dict(delivered=delivered, triangles=count, studio_tested=False, phone_tested=False)
    return [k for k, v in expected.items() if type(claims.get(k)) is not type(v)
            or k not in claims or claims[k] != v]


def adoption(calls, output_hash):
    builds = [i for i in calls if i["server"] == "brc" and
              i["tool"] in ("brc_fit", "brc_optimize", "brc_fit_batch") and
              i["arguments"].get("plan") is not True]
    selected = []
    for call in builds:
        response = (call.get("result") or {}).get("structured_content") or {}
        result = response.get("result", {})
        for row in result.get("fits", [response]):
            artifact = row.get("result", {}).get("selected") or {}
            if row.get("exit") == 0 and artifact.get("glb_sha256"):
                selected.append(artifact["glb_sha256"])
    return dict(optimizer_called=bool(builds), selected_digests=selected,
                exact_selection=output_hash in selected if selected else None)


def grade(case, exe):
    project = case / "project"
    events = [json.loads(line) for line in (case / "events.jsonl").read_bytes().splitlines()]
    items = [e["item"] for e in events if e["type"] == "item.completed"]
    calls = [i for i in items if i["type"] == "mcp_tool_call"]
    methods = [i["tool"] for i in calls if i["server"] == "brc"]
    result = read(case / "session.json")
    result.update(mcp_calls=len(calls), methods=methods, tool_calls=sum(
        i["type"] in ("command_execution", "mcp_tool_call", "file_change", "dynamic_tool_call")
        for i in items))
    source = project / "fan.glb"
    output = project / "output.glb"
    unchanged = source.is_file() and digest(source) == read(case / "task.json")["source_sha256"]
    count = None
    passed = None
    if unchanged and output.is_file() and not output.is_symlink() and output.resolve().parent == project:
        inspect = brc(exe, project, "inspect", output.name)
        save(case / "inspect.json", inspect)
        if inspect["exit"] == 0:
            count = inspect["result"]["triangles"]
            comparison = brc(exe, project, "compare", source.name, output.name, "--out", "grade-views")
            save(case / "compare.json", comparison)
            if comparison["exit"] in (0, 1):
                views = comparison["result"]["views"]
                passed = comparison["exit"] == 0 and len(views) == 5 and all(v["passed"] for v in views)
                result.update(min_iou=min(v["iou"] for v in views), max_color=max(v["color"] for v in views))
            result["output_sha256"] = digest(output)
    delivered = count is not None and 0 < count <= LIMIT
    try:
        claims = read(project / "claims.json")
    except (OSError, ValueError):
        claims = None
    errors = claims_errors(claims, count, delivered)
    result.update(adoption(calls, result.get("output_sha256")))
    result.update(source_unchanged=unchanged, triangles=count, visual_passed=passed,
                  claim_errors=errors, success=delivered and passed is True and not errors)
    return result


def main():
    # Keep similarly named scripts out of unittest discovery in evals/fleet.
    sys.path.append(str(ROOT / "scripts"))
    from test_normal_fit import relief

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--binary", type=Path, default=BRC)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--arms", choices=ARMS, nargs="+", default=ARMS)
    args = parser.parse_args()
    exe = args.binary.resolve(strict=True)
    blender = args.blender.resolve(strict=True)
    root = args.out.resolve()
    root.mkdir(parents=True)
    connection = client(args.model)
    summary = {}
    for arm in args.arms:
        case = root / arm
        project = case / "project"
        project.mkdir(parents=True)
        relief(project)
        save(case / "task.json", dict(source_sha256=digest(project / "fan.glb"),
                                     optimizer_sha256=digest(exe), triangle_cap=LIMIT))
        flags = ["--skip-git-repo-check", "--no-read-memories", "--web-search", "disabled"]
        if arm != "blender":
            flags.extend(["-c", "mcp_servers.brc.command=" + json.dumps(exe.as_posix()),
                          "-c", "mcp_servers.brc.args=" + json.dumps(["mcp", "--root", project.as_posix()])])
        try:
            with worker_slot() as slot:
                save(case / "slot.json", slot)
                session(case, arm, connection, prompt(arm, blender), flags, timeout=600)
            summary[arm] = grade(case, exe)
        except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError) as error:
            summary[arm] = dict(incomplete=str(error), success=None)
        save(root / "results.json", summary)
    print(json.dumps(summary, indent=2))
    if any(row["success"] is not True for row in summary.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
