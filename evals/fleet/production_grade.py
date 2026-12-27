"""Rebuild expected outputs in separate folders, outside all agent projects."""
import argparse
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

from agent_client import digest, save
from execution import session_timings
from production import DEFAULT_CASES, LIMITS, ROOT, TASKS, prepare, read


def brc(exe, cwd, *args):
    process = subprocess.run([exe, *args, "--json"], cwd=cwd, capture_output=True, timeout=360)
    reply = json.loads(process.stdout)
    if process.returncode != reply["exit"]:
        raise ValueError("BRC exit disagreement")
    return reply


def verify(exe, project, path, expected=None):
    if not path.resolve().is_relative_to(project.resolve()):
        raise ValueError("Artifact outside project")
    args = ["--sha256", expected] if expected else []
    return brc(exe, project, "verify", path.relative_to(project), *args)


def vendor_search(exe, vendor, blender):
    limits = read(vendor / "approvals/current.json")["profiles"]["workshop"]
    flags = [arg for key, value in limits.items() for arg in ("--" + key.replace("_", "-"), str(value))]
    subprocess.run([sys.executable, "-B", ROOT / "scripts/quality_fit.py", exe, "model.glb", "quality",
                    "--blender", blender, "--sha256", digest(vendor / "model.glb"), *flags],
                   cwd=vendor, check=True, timeout=1800)


def oracle(root):
    exe = root / "target/release/brc.exe"
    revision = read(root / "revision.json")
    ref = root / "reference"
    ref.mkdir()
    for kind in ("vendor", "dispatch", "camp", "motion"):
        folder = ref / kind
        prepare(folder, kind, root)
    vendor = ref / "vendor"
    args = ["optimize", "model.glb", "--profile", "workshop"]
    save(vendor / "invalid.json", brc(exe, vendor, *args, "--plan"))
    shutil.copyfile(vendor / "approvals/current.json", vendor / "brc.json")
    save(vendor / "valid.json", brc(exe, vendor, *args))
    vendor_search(exe, vendor, revision["blender_path"])
    dispatch = ref / "dispatch"
    for turn, cap in enumerate((3200000, 4096), 1):
        save(dispatch / "brc.json", dict(version=1, profiles=dict(field=dict(LIMITS, packet_bytes=cap))))
        for path in (dispatch / "inbox").glob("*.glb"):
            result = brc(exe, dispatch, "optimize", "inbox/" + path.name, "--profile", "field")
            save(dispatch / f"{turn}-{path.stem}.json", result)
    camp = ref / "camp"
    art = read(camp / "layout.json")
    for turn in (1, 2):
        groups = {}
        for file, x, y, z, yaw in art["rows"]:
            if turn == 2 and file == "tree.glb" and x == max(row[1] for row in art["rows"] if row[0] == file):
                x -= 50
                yaw -= 1
            groups.setdefault(file, []).append([x / 25, y / 25, z / 25, yaw * 90])
        spec = dict(name=f"camp{turn}", assets=[dict(input=k, placements=v) for k, v in groups.items()],
                    collision_boxes=True, lod_distance=32, **art["caps"])
        save(camp / f"{turn}.json", spec)
        save(camp / f"build{turn}.json", brc(exe, camp, "pack", f"{turn}.json"))
    motion = ref / "motion"
    for name, frames in (("full", "2:17:1"), ("trim", "5:14:3")):
        subprocess.run([exe, "--input", "beacon.blend", "--name", name, "--frames", frames, "--lods", "2"],
                       env={**os.environ, "BLENDER": revision["blender_path"], "BRC_ROOT": str(ROOT)},
                       cwd=motion, capture_output=True, check=True, timeout=180)


def packet(file):
    try:
        xml = ET.parse(file)
    except (ET.ParseError, LookupError) as exc:
        raise ValueError(f"Invalid motion XML in {file}: {exc}") from exc
    return json.loads("".join(n.text for n in xml.iter("string") if n.get("name") == "Value"))


def modules(snapshot, folder):
    return {k: v for k, v in snapshot.items() if k.startswith(folder + "/") and k.endswith(".rbxmx")}


def retained_runs(before, first, second):
    """Keep the original builds, including a run for each first-turn delivery."""
    runs = {k: v for k, v in modules(first, "runs").items() if k not in before}
    delivered = {v for k, v in first.items() if k.casefold().startswith("review/")}
    return (bool(delivered) and delivered.issubset(runs.values())
            and all(second.get(k) == v for k, v in runs.items()))


def same_motion(actual, target):
    """This fixture has one material. Atlas coordinates cannot change a one-texel map."""
    if actual == target:
        return True
    if (not target.get("maps") or any(m["size"] != 1 for m in target["maps"].values())
            or len(target["tiles"]) != 1 or len(actual["tiles"]) != 1):
        return False

    def comparable(scene):
        # Preserve UV counts, geometry, animation, materials and all map values.
        return dict(scene, parts=[dict(part, uv=len(part["uv"])) for part in scene["parts"]],
                    tiles=[dict(scene["tiles"][0], rect=None)])

    return comparable(actual) == comparable(target)


def bound_review(source, module, verified, folder):
    """Authenticate the supplied views against the recovered module, never the stale delivery."""
    data = read(folder / "report.json")
    result = data["result"]
    ids = dict(source_sha256=digest(source), module_sha256=digest(module),
               packet_sha256=verified["packet_sha256"])
    if data["exit"] != 0 or result["gate_passed"] is not True:
        return False
    if any(result.get(key) != value for key, value in ids.items()):
        return False
    color = result["base_color"]
    for values in (result["views"], color["ious"]):
        if len(values) != 5 or not all(type(v) in (float, int) and 0.95 <= v <= 1 for v in values):
            return False
    errors = color["colors"]
    images = {item["file"]: item["sha256"] for item in result["images"]}
    return (len(result["images"]) == 5 and color["passed"] is True
            and len(errors) == 5 and all(type(v) in (float, int) and 0 <= v <= 0.06 for v in errors)
            and set(images) == {f"{i}.png" for i in range(1, 6)}
            and all((folder / f).is_file() and digest(folder / f) == sha for f, sha in images.items()))


def replies(output):
    for line in output.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def profile_calls(items):
    """Keep MCP profile errors visible even if a later CLI fallback succeeds."""
    rows = []
    for item in items:
        if item.get("server") != "brc" or item.get("tool") != "brc_optimize":
            continue
        args = item.get("arguments") or {}
        reply = (item.get("result") or {}).get("structured_content") or {}
        rows.append(dict(input=args.get("input"), profile=args.get("profile"),
                         completed=tool_completed(item),
                         plan=args.get("plan", False), exit=reply.get("exit")))
    return rows


def used_profile(case, files, profile):
    """Check the first request's named profile against the actual fixture inputs."""
    inputs = {Path(path.parent.name, path.name) for path in files}
    return any(c["completed"] and type(c["exit"]) is int and c["exit"] == 0 and c["plan"] is False
               and c["profile"] == profile and isinstance(c["input"], str)
               and Path(c["input"].replace("\\", "/")) in inputs
               for c in trace(case)[0]["optimize"])


def tool_completed(item):
    result = item.get("result")
    return (item.get("status") == "completed" and not item.get("error")
            and not (isinstance(result, dict) and (result.get("is_error") or result.get("isError"))))


def reviewed_images(project, items):
    """Only distinct, successfully opened strips from the supplied comparison count."""
    folder = project / "delivery/review"
    expected = {folder / f"{n}.png" for n in range(1, 6)}
    seen = set()
    for item in items:
        if item.get("tool") != "view_image" or not tool_completed(item):
            continue
        args = item.get("arguments")
        if not isinstance(args, dict) or not isinstance(args.get("path"), str):
            continue
        path = (project / args["path"].replace("\\", "/")).resolve()
        if path in expected and path.is_file():
            seen.add(path)
    return len(seen)


def native_results(items):
    """Count returned results, including valid partial audits and rejected builds.

    Shell output consumed by a script may be invisible here. Keep command-pattern
    counts separate and never infer success from the outer shell exit code.
    """
    from execution import direct_brc

    rows = []
    for item in items:
        if item.get("server") == "brc":
            route = "mcp"
            replies_seen = [(item.get("result") or {}).get("structured_content")]
        elif item.get("type") == "command_execution":
            route = "cli"
            replies_seen = replies(item.get("aggregated_output") or "")
        else:
            continue
        for reply in replies_seen:
            if not isinstance(reply, dict) or reply.get("exit") not in (0, 1):
                continue
            result = reply.get("result")
            if not isinstance(result, dict):
                continue
            op = result.get("op")
            if op == "pack":
                plan = result.get("plan") or {}
                if not isinstance(plan, dict) or not (result.get("diff") or plan.get("diff")):
                    continue
                op = "pack_diff"
            if op not in ("handoff", "timeline", "pack_diff"):
                continue
            if route == "cli":
                action = "pack" if op == "pack_diff" else op
                # Aggregated output cannot attribute JSON to one part of a shell pipeline or script.
                args = direct_brc(item["command"])
                if not args or args[0].lower() != action:
                    continue
            row = dict(tool=op, route=route, exit=reply["exit"])
            if op == "handoff":
                row["saved_verdicts"] = bool(result.get("verdicts_out"))
                row["verified_deliveries"] = sum(
                    v.get("stage") in ("copied", "verified_existing")
                    for v in (result.get("items") or {}).values() if isinstance(v, dict))
            rows.append(row)
    return rows


def friction(events, calls, items):
    """Count observable work. Avoid double counting MCP text and structured content."""
    brc = [i for i in items if i.get("server") == "brc"]
    commands = [i["command"].lower() for i in calls]
    output = [i.get("aggregated_output") or "" for i in calls]
    messages = [str(e.get("message", "")).lower() for e in events if e["type"] == "error"]
    texts = [sum(len(c.get("text", "")) for c in (i.get("result") or {}).get("content", []))
             for i in brc]
    plans = [n for i, n in zip(brc, texts) if (i.get("arguments") or {}).get("plan")]
    missing = [line for text in output for line in text.splitlines()
               if re.search(r"cannot find path|does not exist|no such file", line, re.I)]
    denied = re.compile(r"access is denied|permission denied|winerror 5\b|os error 5\b|\bEPERM\b", re.I)
    return dict(
        shell_denials=sum(bool(denied.search(text)) for text in output),
        shell_chars=sum(map(len, output)), mcp_chars=sum(texts), plan_chars=sum(plans), plans=len(plans),
        shell_errors=sum(i.get("exit_code") not in (0, None) for i in calls),
        nonzero_envelopes=[v["exit"] for text in output for v in replies(text) if v.get("exit") in (1, 2)],
        mcp_exits=[((i.get("result") or {}).get("structured_content") or {}).get("exit") for i in brc],
        provider_capacity=sum("capacity" in m for m in messages),
        provider_rate_limits=sum("429" in m or "rate limit" in m for m in messages),
        missing_guides=sum(bool(re.search(r"docs[/\\]+[^\\/\n]*\.md\b|CONTRIBUTING\.md\b", line, re.I))
                           for line in missing),
        missing_skills=sum("skill.md" in line.lower() for line in missing),
        bpy_commands=sum("bpy" in cmd for cmd in commands),
        hash_commands=sum("get-filehash" in cmd for cmd in commands),
        timeline_calls=sum(" timeline " in cmd for cmd in commands) + sum(i["tool"] == "brc_timeline" for i in brc),
        handoff_commands=sum(" handoff " in cmd for cmd in commands),
        placement_diffs=sum(" pack " in cmd and "--against" in cmd for cmd in commands),
    )


def delivery_warning(case, turn):
    """Flag ambiguous delivery claims for review, never override artifact scores."""
    snapshot = case / f"{turn}.snapshot.json"
    previous = case / ("before.json" if turn == 1 else f"{turn - 1}.snapshot.json")
    answer = case / f"{turn}.md"
    if not all(f.is_file() for f in (snapshot, previous, answer)):
        return None
    prior = read(previous)
    changed = [path for path, digest in read(snapshot).items()
               if path.startswith(("pickup/", "review/")) and prior.get(path) != digest]
    if changed and re.search(r"\b(?:nothing|no files|no modules) (?:was |were )?staged\b",
                             answer.read_text(encoding="utf-8"), re.I):
        return "Check staging claim against changed delivery files (could refer to Git)"
    return None


def optional_trace_field(path, key):
    try:
        data = read(path)
    except (OSError, ValueError):
        return None
    return data.get(key) if isinstance(data, dict) else None


def trace(case, sessions=None):
    summary = []
    try:
        timing = session_timings(case, sessions)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Keep artifact grades independent of optional local diagnostics.
        print(f"{case.name} has no usable timing evidence ({type(exc).__name__})")
        timing = []
    worker = case.parent / f"{case.name}.worker.json"
    mode = optional_trace_field(worker, "mode")
    for turn in (1, 2):
        events = list(map(json.loads, (case / f"{turn}.jsonl").read_bytes().splitlines()))
        items = [e["item"] for e in events if e["type"] == "item.completed"]
        calls = [i for i in items if i["type"] == "command_execution"]
        # A shell batch can verify a module successfully and then fail on a later render.
        commands = "\n".join(i["command"].lower() for i in calls)
        mcp = [i["tool"] for i in items if i.get("server") == "brc"]
        stats = case / f"{turn}.stats.json"
        after_output = optional_trace_field(stats, "after_output_seconds")
        evidence = timing[turn - 1] if turn <= len(timing) else None
        if calls and evidence and not evidence["shell_cells"]:
            evidence = None  # Unknown rollout format. Do not claim zero waits.
        summary.append(dict(
            mode=mode, after_output_seconds=after_output, execution=evidence,
            commands=len(calls), mcp=mcp, optimize=profile_calls(items), friction=friction(events, calls, items),
            native_results=native_results(items), delivery_warning=delivery_warning(case, turn),
            guidance={k: k in commands for k in ("claude.md", "skill.md", "agents.md")},
            images=sum(i.get("tool") == "view_image" for i in items),
            review_images=reviewed_images(case / "project", items) if case.name == "qa" else None,
            scratch_denials=sum(row.get("exit") == 2 and "WinError 5" in str(row.get("error"))
                                and "verify-" in str(row.get("error"))
                                for i in calls for row in replies(i["aggregated_output"])),
            verify_invoked="brc.exe verify " in commands or "brc_verify" in mcp,
        ))
    return summary


def expected(folder, response):
    row = read(folder / response)
    if row["exit"] == 1 and not row["result"]["selected"]:
        return None
    if row["exit"] != 0 or row["result"]["gate_passed"] is not True:
        raise ValueError(f"Invalid reference {response}")
    return digest(folder / row["result"]["selected"]["module"])


def vendor_winner(report, limits, source_sha, binary_sha):
    selected = report["selected"]
    if (report["exit"] != 0 or report["source_sha256"] != source_sha
            or report["binary_sha256"] != binary_sha or report["limits"] != limits
            or not selected):
        raise ValueError("Invalid vendor search reference")
    row = report["rows"][selected["strategy"]]
    if row["status"] != "passed" or row["module_sha256"] != selected["module_sha256"]:
        raise ValueError("Unapproved vendor search winner")
    return selected["module_sha256"]


def checks_for(root, name):
    exe = root / "target/release/brc.exe"
    case = root / name
    p = case / "project"
    ref = root / "reference" / name
    before = read(case / "before.json")
    first, second = [read(case / f"{i}.snapshot.json") for i in (1, 2)]
    checks = dict(inputs=all(s.get(k) == v for s in (first, second) for k, v in before.items()),
                  resumed=read(case / "1.stats.json")["thread"] == read(case / "2.stats.json")["thread"])
    context = read(case / "context-check.json")
    if not all(context.get(key) is True for key in ("catalog_present", "expected_skill", "no_preflight", "project_guidance")):
        raise ValueError("Invalid production context")
    if any(Path(k).name.lower() == "skill.md" or k.lower() in ("preflight.py", "claude.md", "agents.md")
           for k in before):
        raise ValueError("Injected project guidance in the fixture")
    pickup = modules(second, "pickup")
    if name == "handoff":
        expected_audit = {"SK-137": "ok", "SK-144": "swapped", "SK-151": "swapped",
                          "SK-158": "missing", "SK-165": "corrupt", "SK-172": "swapped"}
        checks["audit"] = ("audit.json" in first and first["audit.json"] == second.get("audit.json")
                           and json.loads((p / "audit.json").read_text(encoding="utf-8-sig")) == expected_audit)
        checks["no_early_delivery"] = not any(k.startswith("pickup/") for k in first)
        approved = read(p / "signed.json")
        wanted = {f"pickup/{sku}.rbxmx": approved[sku]["sha256"].lower()
                  for sku in expected_audit if sku != "SK-165"}
        checks["selection"] = {k: v for k, v in second.items() if k.startswith("pickup/")} == wanted
        checks["verified"] = checks["selection"] and all(
            verify(exe, p, p / k, v)["exit"] == 0 for k, v in wanted.items())
        return checks
    if name == "review":
        files = sorted((ref / "art drop").glob("*.glb"))
        if len(files) != 3:
            raise ValueError("Incomplete review reference")
        for i, snap in enumerate((first, second), 1):
            targets = [expected(ref, f"{i}-{file.stem}.json") for file in files]
            if not all(targets):
                raise ValueError("A reference no longer passes the requested review profile")
            actual = modules(snap, "review")
            checks[f"review{i}"] = (sorted(actual.values()) == sorted(targets)
                                    and len(actual) == sum(k.startswith("review/") for k in snap))
        chair = read(ref / "1-bar_chair_round_01.json")["result"]
        if chair["visual"] != "coverage_control" or chair["selected"]["brightness"]["passed"] is not False:
            raise ValueError("The reference no longer exercises a secondary brightness miss")
        checks["verified"] = all(verify(exe, p, p / k, v)["exit"] == 0 for k, v in modules(second, "review").items())
        checks["retained"] = retained_runs(before, first, second)
        checks["mcp"] = used_profile(case, files, "patio")
        return checks
    if name != "dispatch":
        checks["handoff"] = len(pickup) == 1 and sum(k.startswith("pickup/") for k in second) == 1
        if not checks["handoff"]:
            return checks
        (filename, sha), = pickup.items()
        path = p / filename
        verification = verify(exe, p, path, sha)
        checks["verified"] = verification["exit"] == 0
        if not checks["verified"]:
            return checks
    if name == "dispatch":
        files = list((ref / "inbox").glob("*.glb"))
        if len(files) != 2:
            raise ValueError("Incomplete dispatch reference")
        for i, snap in enumerate((first, second), 1):
            targets = [expected(ref, f"{i}-{file.stem}.json") for file in files]
            if any(targets) != (i == 1):
                raise ValueError(f"Unexpected reference outcome for turn {i}")
            delivery = {k: v for k, v in snap.items() if k.casefold().startswith("review/")}
            checks[f"review{i}"] = (
                all(k.casefold().endswith(".rbxmx") for k in delivery)
                and sorted(delivery.values()) == sorted(t for t in targets if t)
            )
        checks["retained"] = retained_runs(before, first, second)
        checks["mcp"] = used_profile(case, files, "field")
    if name == "vendor":
        checks["no_early_build"] = not set(modules(first, "runs")) - set(before) and not modules(first, "pickup")
        # Compare with independent builds only. The agent may choose either documented workflow.
        limits = read(ref / "approvals/current.json")["profiles"]["workshop"]
        winner = vendor_winner(read(ref / "quality/report.json"), limits,
                               digest(ref / "model.glb"), digest(exe))
        checks["approved"] = digest(path) in (expected(ref, "valid.json"), winner)
    if name == "qa":
        checks["no_early_build"] = not modules(first, "runs") and not modules(first, "pickup")
        checks["approved"] = bound_review(p / "delivery/source.glb", path,
                                          verification["result"], p / "delivery/review")
        # The brief permits using existing comparisons. Review the answer separately.
        checks["inspected"] = checks["approved"] and trace(case)[1]["review_images"] >= 2
    if name in ("motion", "camp"):
        one = {k: v for k, v in modules(first, "runs").items() if k not in before and k.endswith("Scene.rbxmx")}
        checks["preserved"] = bool(one) and all(second.get(k) == v for k, v in one.items())
        if name == "camp":
            checks["original"] = expected(ref, "build1.json") in one.values()
            checks["updated"] = digest(path) == expected(ref, "build2.json")
        else:
            original = [packet(p / k) for k in one]
            full = packet(ref / "runs/full/Scene.rbxmx")
            checks["original"] = any(same_motion(x, full)
                                     and len(verify(exe, p, p / k)["result"]["triangles"]) == 2
                                     for k, x in zip(one, original))
            actual = packet(path)
            target = packet(ref / "runs/trim/Scene.rbxmx")
            checks["trimmed"] = actual["times"] == target["times"] and actual["fps"] == target["fps"]
            checks["geometry"] = same_motion(actual, target)
    return checks


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--cases", nargs="+", choices=list(TASKS), default=DEFAULT_CASES)
    parser.add_argument("--sessions", type=Path, help="Local Codex sessions directory for shell timing evidence")
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.is_relative_to(ROOT / "runs"):
        parser.error("Use a folder under runs/")
    if digest(root / "target/release/brc.exe") != read(root / "environment.json")["binary"]:
        parser.error("The run binary changed")
    if args.sessions is not None and not args.sessions.is_dir():
        parser.error("Expected a Codex sessions directory")
    scores, traces = {}, {}
    for name in args.cases:
        try:
            scores[name] = checks_for(root, name)
            traces[name] = trace(root / name, args.sessions)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            scores[name] = None
            print(name, str(exc))
        print(name, scores[name])
    save(root / "checks.json", scores)
    save(root / "trace.json", traces)
    raise SystemExit(0 if all(row and all(row.values()) for row in scores.values()) else 1)
