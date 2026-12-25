"""Verify first-use deliverables with a separate installed binary, not model text."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

from first_use import COSTS, ROOT, brc, copy_inputs, digest, save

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


def matched_review(project, proof):
    """Count only module-bound image sets reproduced by the independent verifier."""
    images = {row["file"]: row["sha256"] for row in proof.get("images", [])}
    if set(images) != {f"{i}.png" for i in range(1, 6)}:
        return None
    for path in project.rglob("report.json"):
        if not path.resolve().is_relative_to(project.resolve()):
            continue
        try:
            data = read(path)
            review = data["result"]
            if (data["exit"] == (0 if proof["gate_passed"] else 1)
                    and review["gate_passed"] is proof["gate_passed"]
                    and review["geometry"]["ious"] == proof["views"]
                    and all(review["base_color"][k] == proof["base_color"][k] for k in ("ious", "colors"))
                    and all(review[view][key] == proof[key]
                            for view in ("geometry", "base_color")
                            for key in ("source_sha256", "packet_sha256", "module_sha256"))
                    and review["images"] == images
                    and all((path.parent / name).resolve().parent == path.parent.resolve()
                            and digest(path.parent / name) == sha for name, sha in images.items())):
                return path.relative_to(project).as_posix()
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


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
    checks = {"inputs_intact": not changed, "used_brc": any("brc.exe" in c["command"].lower() for c in calls)}
    result = dict(session=read(case / "session.json"), checks=checks, changed=changed)
    result["image_calls"] = sum(i.get("tool") == "view_image" for i in items)
    result["steps"] = [{"id": c["id"], "exit": c.get("exit_code"),
                        "envelope_exits": re.findall(r'(?m)^\{"(?:error":.*?,")?exit":(\d)', c["aggregated_output"]),
                        "command": c["command"].split(" -Command ", 1)[-1][:300]} for c in calls]
    result["verified_by_worker"] = any(re.search(r"brc\.exe.?\s+verify\b", c["command"], re.I) for c in calls)
    modules = sorted(project.glob("**/*.rbxmx"))
    if name == "handoff":
        expected = read(case / "setup-check.json")["result"]["module_sha256"]
        reports = {f.name: verify(exe, project, f, expected) for f in modules}
        result["verification"] = reports
        good = [k for k, v in reports.items() if v["exit"] == 0 and v["result"]["packet_valid"]]
        checks["handoff"] = (good == ["drop-02.rbxmx"]
                             and reports.get("drop-01.rbxmx", {}).get("exit") == 2)
        checks["both_examined"] = all(any(p.name in c["command"] for c in calls) for p in modules)
        checks["identified_both"] = all(p.name in answer for p in modules) and "unterminated chunk" in answer.lower()
        if checks["handoff"]:
            result["actual"] = costs(reports["drop-02.rbxmx"]["result"])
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
                    checks["worker_verified"] = any(
                        checked["result"]["module_sha256"] in c["aggregated_output"]
                        and "verify" in c["command"].lower() for c in calls)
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
    if (case / "independent.json").is_file() and result.get("module"):
        report = read(case / "independent.json")
        proof = report.get("result", {})
        bound = (checks.get("verified") is True
                 and proof.get("module_sha256") == digest(project / result["module"])
                 and proof.get("source_sha256") == initial[task["files"][0]]
                 and proof.get("packet_sha256") == result["verification"]["result"]["packet_sha256"])
        checks["independent"] = bound and report["exit"] == 0 and proof.get("gate_passed") is True
        result["independent"] = {k: proof.get(k) for k in
                                 ("status", "min_silhouette_iou", "min_color_iou", "max_color_mae")}
        if bound and report["exit"] in (0, 1):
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
    if digest(exe) != read(root / "revision.json")["binary"]:
        raise ValueError("Changed evaluator executable")
    rows = {}
    for name, task in read(root / "briefs.json").items():
        row = rows[name] = review(exe, root / name, name, task)
        if (blender and name != "camp" and row.get("module")
                and row["checks"]["inputs_intact"] and row["checks"].get("scored_module")
                and not (root / name / "independent.json").exists()):
            render_evidence(root / name, task, row, blender)
            row = rows[name] = review(exe, root / name, name, task)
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
