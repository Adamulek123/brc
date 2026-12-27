"""Verify first-use deliverables with a separate installed binary, not model text."""
import argparse
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

from first_use import BRIEFS, COSTS, ROOT, brc, copy_inputs, digest, save

from execution import direct_brc

# Leave fleet test discovery ahead of the checkout's separate test_production.
sys.path.insert(0, str(ROOT / "scripts"))
try:
    from compare_glb import validate as validate_review
finally:
    sys.path.pop(0)

FIT_KEYS = ["triangles", "mesh_parts", "texture_rgba_bytes", "packet_bytes"]


def read(path):
    return json.loads(path.read_bytes())


def scoring_method(comparison):
    # Plain automatic lit comparisons predate the optional method field.
    reference = (comparison.get("reference") or "").replace("\\", "/")
    default = "compiler_control" if reference.endswith("-control/first-lit.png") else "unspecified"
    return comparison.get("method", default)


def costs(result):
    return [result["triangles"][0], result["mesh_parts_by_lod"][0] + result.get("collision_boxes", 0),
            result["texture_rgba_bytes"], result["packet_bytes"]]


def reported(answer, values):
    # A presence check, not a semantic judgement about units or visual claims.
    text = re.sub(r"(?<=\d),(?=\d)", "", answer)
    return {key: bool(re.search(rf"(?<!\d){n}(?!\d)", text)) for key, n in zip(COSTS, values)}


def unscored(answer):
    return bool(re.search(
        r"\bno candidates? (?:received|had|got|reached|underwent|was given) (?:a )?visual "
        r"(?:score|scoring|comparison|check|evaluation)|\bbefore visual (?:scoring|comparison|checks?)"
        r"|\b(?:visual (?:quality|score|gate|comparison)|candidates?) (?:was |were |is )?"
        r"(?:unmeasured|unscored|not (?:visually )?scored|not (?:run|measured|evaluated))"
        r"|\bnot visually scored\b|\bno visual (?:score|scoring|comparison)\b",
        " ".join(answer.replace("*", "").replace("\x60", "").split()), re.I))


def image_set(proof):
    rows = proof["images"]
    images = {row["file"]: row["sha256"] for row in rows}
    if len(rows) != 5 or set(images) != {f"{i}.png" for i in range(1, 6)}:
        raise ValueError("Expected five review strips")
    return images


def intact_images(folder, images):
    return all((folder / name).is_file() and not (folder / name).is_symlink()
               and digest(folder / name) == sha for name, sha in images.items())


def worker_verified(call, project, module, sha, *, damaged=False):
    """Bind a direct verify reply to the requested file and expected verdict."""
    code = 2 if damaged else 0
    # PowerShell can collapse a failing native exit to 1. Require the exact JSON code below.
    if type(call.get("exit_code")) is not int or call["exit_code"] not in ((1, 2) if damaged else (0,)):
        return False
    args = direct_brc(call["command"])
    try:
        if len(args) < 2 or args[0] != "verify":
            return False
        # The single module path can precede or follow the optional digest.
        path, flags = (args[-1], args[1:-1]) if args[1].startswith("-") else (args[1], args[2:])
        if (project / path.replace("\\", "/")).resolve() != module.resolve():
            return False
        if len(flags) == 1 and flags[0].startswith("--sha256="):
            flags = flags[0].split("=", 1)
        if flags and (len(flags) != 2 or flags[0] != "--sha256" or flags[1].lower() != sha):
            return False
        reply = json.loads(call["aggregated_output"])
        if type(reply["exit"]) is not int or reply["exit"] != code:
            return False
        if damaged:
            return isinstance(reply["error"], str) and "unterminated chunk" in reply["error"].lower()
        return reply["result"]["packet_valid"] is True and reply["result"]["module_sha256"] == sha
    except (ValueError, KeyError, TypeError, OSError):
        return False


def matched_review(project, proof):
    """Count only module-bound image sets reproduced by the independent verifier."""
    try:
        images = image_set(proof)
    except (ValueError, KeyError, TypeError):
        return None
    for path in project.rglob("report.json"):
        if not path.resolve().is_relative_to(project.resolve()):
            continue
        try:
            data = read(path)
            review = data["result"]
            validate_review(review, proof)
            if (review["geometry"]["source_triangles"] != proof["source_triangles"]
                    or review["geometry"]["module_triangles"] != proof["actual"]["triangles"]):
                continue
            if (type(data["exit"]) is int and data["exit"] == (0 if proof["gate_passed"] else 1)
                    and review["gate_passed"] is proof["gate_passed"]
                    and review["release_verified"] is False
                    and review["geometry"]["passed"] is (min(proof["views"]) >= 0.95)
                    and review["geometry"]["ious"] == proof["views"]
                    and review["base_color"]["passed"] is proof["base_color"]["passed"]
                    and all(review["base_color"][k] == proof["base_color"][k]
                            for k in ("ious", "colors", "flags", "scope"))
                    and all(review[view][key] == proof[key]
                            for view in ("geometry", "base_color")
                            for key in ("source_sha256", "packet_sha256", "module_sha256", "directions"))
                    and review["images"] == images
                    and intact_images(path.parent, images)):
                return path.relative_to(project).as_posix()
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def independent_proof(case, module, source_hash, packet_hash):
    """Recheck the retained verifier output before reusing a grade."""
    folder = case / "review"
    report = read(case / "independent.json")
    proof = report["result"]
    if (read(folder / "report.json") != report
            or proof["module_sha256"] != digest(module)
            or proof["manifest_sha256"] != digest(module.with_name("manifest.json"))
            or proof["source_sha256"] != source_hash or proof["packet_sha256"] != packet_hash
            or not intact_images(folder, image_set(proof))):
        raise ValueError(f"Changed independent evidence in {case}")
    rgb = proof["base_color"]
    for values in (proof["views"], rgb["ious"], rgb["colors"]):
        if len(values) != 5 or not all(type(v) in (float, int) and 0 <= v <= 1 for v in values):
            raise ValueError(f"Invalid independent metrics in {case}")
    color_ok = min(rgb["ious"]) >= 0.95 and max(rgb["colors"]) <= 0.06
    passed = min(proof["views"]) >= 0.95 and color_ok
    directions = proof["directions"]
    if (not isinstance(directions, list) or len(directions) != 5
            or any(not isinstance(d, list) or len(d) != 3 or not any(d)
                   or not all(type(v) in (float, int) and math.isfinite(v) for v in d)
                   for d in directions)
            or len({tuple(d) for d in directions}) != 5
            or any(type(n) is not int or n <= 0 for n in (proof["source_triangles"], proof["actual"]["triangles"]))
            or proof["min_silhouette_iou"] != min(proof["views"])
            or proof["min_color_iou"] != min(rgb["ious"])
            or proof["max_color_mae"] != max(rgb["colors"])
            or rgb["passed"] is not color_ok or proof["gate_passed"] is not passed
            or (proof["status"] == "passed") != passed
            or type(report["exit"]) is not int or report["exit"] != (0 if passed else 1)):
        raise ValueError(f"Inconsistent independent verdict in {case}")
    return proof


def verify(exe, project, path, expected=None):
    if not path.resolve().is_relative_to(project.resolve()):
        raise ValueError("Artifact outside project")
    args = ["--sha256", expected] if expected else []
    return brc(exe, project, "verify", path.relative_to(project), *args)


def placement_check(module, manifest, task):
    xml = ET.parse(module)
    body = "".join(x.text for x in xml.iter("string") if x.get("name") == "Value")
    packet = json.loads(body)
    names = {a["asset"]: Path(a["input"]).name for a in manifest["assets"]}
    actual = {}
    for group in packet["groups"]:
        actual.setdefault(names[group["asset"]], []).extend(group["placements"])
    expected = {name: sorted([*p, 0] if len(p) == 3 else p for p in points)
                for name, points in task["placements"].items()}
    return {k: sorted(v) for k, v in actual.items()} == expected


def independent_pack(exe, project, task, manifest, packet_hash):
    # Rebuild from trusted inputs and requested placements, never execute a worker spec.
    with tempfile.TemporaryDirectory(dir=project.parent) as temp:
        path = Path(temp)
        copy_inputs(task["files"], path)
        groups = [{"input": Path(a["input"]).name, "placements": task["placements"][Path(a["input"]).name]}
                  for a in manifest["assets"]]
        spec = dict(name="independent", assets=groups, **dict(zip(COSTS, task["limits"])))
        save(path / "scene.json", {**spec, "plan": True})
        if brc(exe, path, "pack", "scene.json")["exit"] != 0:
            return False
        save(path / "scene.json", spec)
        build = brc(exe, path, "pack", "scene.json")
        if build["exit"] != 0:
            return False
        out = path / build["result"]["selected"]["module"]
        checked = verify(exe, path, out)
        return checked["exit"] == 0 and checked["result"]["packet_sha256"] == packet_hash


def review(exe, case, name, task):
    project = case / "project"
    answer = (case / "answer.md").read_text(encoding="utf-8")
    initial = read(case / "before.json")
    changed = [key for key, sha in initial.items() if not (project/key).is_file()
               or (project/key).is_symlink() or digest(project/key) != sha]
    items = [e["item"] for e in map(json.loads, (case / "events.jsonl").read_bytes().splitlines())
             if e["type"] == "item.completed"]
    calls = [i for i in items if i["type"] == "command_execution"]
    checks = {"inputs_intact": not changed, "used_brc": any(direct_brc(c["command"]) for c in calls)}
    result = dict(session=read(case / "session.json"), checks=checks, changed=changed)
    result["image_calls"] = sum(i.get("tool") == "view_image" for i in items)
    result["steps"] = [{"id": c["id"], "exit": c.get("exit_code"),
                        "envelope_exits": re.findall(r'(?m)^\{"(?:error":.*?,")?exit":(\d)', c["aggregated_output"]),
                        "command": c["command"].split(" -Command ", 1)[-1][:300]} for c in calls]
    result["verified_by_worker"] = False
    modules = sorted(project.glob("**/*.rbxmx"))
    if name == "handoff":
        expected = read(case / "setup-check.json")["result"]["module_sha256"]
        reports = {f.name: verify(exe, project, f, expected) for f in modules}
        result["verification"] = reports
        good = [k for k, v in reports.items() if v["exit"] == 0 and v["result"]["packet_valid"]]
        checks["handoff"] = (good == ["drop-02.rbxmx"]
                             and reports.get("drop-01.rbxmx", {}).get("exit") == 2)
        checks["identified_both"] = all(p.name in answer for p in modules) and "unterminated chunk" in answer.lower()
        if checks["handoff"]:
            result["actual"] = costs(reports["drop-02.rbxmx"]["result"])
            result["verified_by_worker"] = checks["worker_verified"] = any(
                worker_verified(c, project, project / "drop-02.rbxmx", expected) for c in calls)
            checks["both_examined"] = checks["worker_verified"] and any(
                worker_verified(c, project, project / "drop-01.rbxmx", expected, damaged=True) for c in calls)
    else:
        fits = [read(f) for f in project.glob("runs/*/manifest.json")]
        trials = [r for r in fits if (r.get("resources") or {}).get("actual")]
        limits = task["limits"]
        result["limits"] = limits
        result["measured_candidates"] = len(trials)
        if name != "camp":
            checks["original_limits"] = bool(trials) and all(
                r["resources"]["limits"] == dict(zip(FIT_KEYS, limits)) for r in trials)
            checks["source"] = bool(trials) and all(
                r.get("source_sha256") == initial[task["files"][0]] for r in trials)
        if name == "camera":
            checks["rejected"] = not modules and bool(trials) and all(
                r["resources"]["violations"] == ["packet_bytes"] and r.get("gate_passed") is None
                for r in trials)
            if trials:
                best = min(trials, key=lambda x: x["resources"]["actual"]["packet_bytes"])
                result["actual"] = [best["resources"]["actual"][k] for k in FIT_KEYS]
                checks["blocker"] = result["actual"][-1] > limits[-1] and "packet" in answer.lower() and (
                    reported(answer, result["actual"])["packet_bytes"])
                checks["visual_unmeasured"] = unscored(answer)
        else:
            if trials:
                result["best_attempt_iou"] = max(((r.get("comparison") or {}).get("metrics") or {}).get("iou", 0)
                                                 for r in trials)
            paths = [f for f in modules if f.relative_to(project).as_posix().lower() in answer.replace("\\", "/").lower()]
            checks["delivery"] = bool(paths)
            if paths:
                module = paths[0]
                result["module"] = module.relative_to(project).as_posix()
                checked = verify(exe, project, module)
                result["verification"] = checked
                checks["verified"] = checked["exit"] == 0 and checked["result"]["packet_valid"]
                if checks["verified"]:
                    packet = checked["result"]
                    actual = result["actual"] = costs(packet)
                    checks["within_caps"] = all(x <= y for x, y in zip(actual, limits, strict=True))
                    key = "model/1-" + packet["packet_sha256"]
                    matched = [r for r in fits if (r.get("selected") or r).get("studio_key") == key]
                    checks["scored_module"] = bool(matched) and matched[0].get("gate_passed") is True
                    result["verified_by_worker"] = checks["worker_verified"] = any(
                        worker_verified(c, project, module, packet["module_sha256"]) for c in calls)
                    if matched:
                        m = matched[0]
                        if name == "camp":
                            checks["original_limits"] = m["limits"] == dict(zip(COSTS, limits))
                            checks["placements"] = placement_check(module, m, task)
                            checks["rebuild"] = checks["placements"] and independent_pack(
                                exe, project, task, m, packet["packet_sha256"])
                            result["visual"] = [a["selected"]["metrics"] for a in m["assets"]]
                        else:
                            result["visual"] = m["comparison"]["metrics"]
                            result["method"] = scoring_method(m["comparison"])
    if "actual" in result:
        result["reported_numbers"] = reported(answer, result["actual"])
        if name == "handoff":
            checks["reported_costs"] = all(result["reported_numbers"].values())
    if (checks["inputs_intact"] and result.get("module") and checks.get("verified")
            and (case / "independent.json").is_file()):
        proof = independent_proof(case, project / result["module"], initial[task["files"][0]],
                                  result["verification"]["result"]["packet_sha256"])
        checks["independent"] = proof["gate_passed"]
        result["independent"] = {k: proof.get(k) for k in
                                 ("status", "min_silhouette_iou", "min_color_iou", "max_color_mae")}
        result["worker_review"] = matched_review(project, proof)
    result["task_pass"] = all(checks.values())
    return result


def render_evidence(case, task, row, blender):
    """Rebuild evidence independently of the kit and preserve any previous run."""
    case = case.resolve()
    project = case / "project"
    module = project / row["module"]
    if not row["checks"]["inputs_intact"] or not row["checks"].get("scored_module"):
        raise ValueError(f"Unverified inputs or module in {case}")
    output = case / "review"
    args = [sys.executable, "-B", ROOT / "scripts/verify_asset.py", project / task["files"][0],
            module, "--manifest", module.with_name("manifest.json"), "--output", output,
            "--blender", blender]
    proc = subprocess.run(args, cwd=case, capture_output=True, timeout=1300)
    if proc.stderr:
        (case / "independent.stderr").write_bytes(proc.stderr)
    data = json.loads(proc.stdout)
    if proc.returncode != data["exit"] or data["exit"] not in (0, 1):
        raise ValueError(f"Invalid independent run in {case}: {data.get('error')}")
    if read(output / "report.json") != data:
        raise ValueError(f"Report mismatch in {case}")
    with (case / "independent.json").open("xb") as file:
        file.write(proc.stdout)


def grade(root, blender=None):
    root = root.resolve()
    exe = Path(read(root / "kit.json")["executable"])
    revision = read(root / "revision.json")
    if digest(exe) != revision["binary"]:
        raise ValueError("Changed evaluator executable")
    tasks = read(root / "briefs.json")
    # Only the separate smoke briefs allow delivery without the checkout verifier.
    holdout = (root.parent / "spec.json").is_file() or any(
        task != BRIEFS.get(name) for name, task in tasks.items())
    if blender and revision.get("blender") and digest(blender) != revision["blender"]:
        raise ValueError("Changed Blender executable")
    rows = {}
    for name, task in tasks.items():
        row = rows[name] = review(exe, root / name, name, task)
        if (blender and name != "camp" and row.get("module")
                and row["checks"]["inputs_intact"] and row["checks"].get("scored_module")
                and not (root / name / "independent.json").exists()):
            render_evidence(root / name, task, row, blender)
            row = rows[name] = review(exe, root / name, name, task)
        if (holdout and row["checks"]["inputs_intact"] and row["checks"].get("scored_module")
                and "independent" not in row["checks"]):
            raise ValueError(f"Missing independent evidence for {name}. Supply --blender to generate it.")
        print(name, row["task_pass"], [k for k, v in row["checks"].items() if not v],
              row.get("actual"), row.get("measured_candidates"), row.get("reported_numbers"))
    save(root / "graded.json", rows)
    return int(any(not row["task_pass"] for row in rows.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--blender", type=Path, help="Generate missing independent five-view evidence")
    args = parser.parse_args()
    raise SystemExit(grade(args.root, args.blender.resolve(strict=True) if args.blender else None))
