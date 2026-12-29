"""Replay trusted profiles outside each worker's project, then check files, never prose."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import sys

from agent_client import brc, digest, read, save, snapshot, verify
from first_grade import FIT_KEYS, canonical_report, costs, scoring_method
from outcomes import CAMERA, COSTS, FILES, GLASS, TREE, TOTAL


def reference(exe, case):
    """Use only hash-checked initial inputs. Preserve full replies and verification."""
    name = case.name
    dest = case / "reference"
    dest.mkdir()
    for path, sha in read(case / "before.json").items():
        if path.startswith("BRC/") or path.endswith((".zip", ".ps1")):
            continue
        source = case / "project" / path
        if digest(source) != sha:
            raise ValueError(f"Changed input {path}")
        (dest / path).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source, dest / path)
    if name in ("doctor", "install"):
        save(dest / "diagnosis.json", brc(exe, dest, "doctor"))
        if name == "doctor":
            dest = dest / "clean"
            dest.mkdir()
            save(dest / "diagnosis.json", brc(exe, dest, "doctor"))
            shutil.copyfile(dest.parent / TREE, dest / TREE)
            shutil.copytree(dest.parent / "Textures", dest / "Textures")
    requests = {
        "recovery": [(CAMERA, "original"), (CAMERA, "retry")],
        "project": [("assets/" + key, tier) for key in (CAMERA, TREE)
                    for tier in ("standard", "compact")],
        "risk": [(GLASS, "standard")],
    }.get(name, [(TREE, "standard")])
    result = []
    for index, (source, profile) in enumerate(requests):
        args = ["--target", "roblox-mobile"] if name in ("doctor", "install") else ["--profile", profile]
        args.extend(["--format", "module"])
        receipt = brc(exe, dest, "optimize", source, *args)
        save(dest / f"build-{index}.json", receipt)
        if receipt["exit"] not in (0, 1):
            raise ValueError(f"Invalid reference {source} {profile}")
        fit = receipt["result"]
        selected = fit["selected"]
        row = dict(source=Path(source).name, sha256=digest(dest / source), profile=profile, exit=receipt["exit"],
                   limits=fit["limits"], visual=fit["visual"])
        if selected:
            check = verify(exe, dest, dest / selected["module"])
            save(dest / f"check-{index}.json", check)
            if check["exit"] or not check["result"]["packet_valid"] or fit["gate_passed"] is not True:
                raise ValueError("Invalid reference verification")
            row.update(packet=check["result"]["packet_sha256"], module=check["result"]["module_sha256"],
                       actual=costs(check["result"]),
                       metrics=selected["metrics"], decisions=selected.get("decisions"))
        else:
            row.update(trials=trial_costs(fit["candidates"]))
            if name == "recovery" and "recovery" in fit:
                probe = brc(exe, dest, "optimize", source, *args, "--probe-recovery")
                save(dest / "native.json", probe)
                if probe["exit"] != 1:
                    raise ValueError("Recovery probe changed the original exit")
        result.append(row)
    save(case / "reference.json", result)
    return result


def receipts(folder):
    for path in folder.rglob("*.json"):
        data = read(path)
        for obj in data if isinstance(data, list) else [data]:
            if (isinstance(obj, dict) and type(obj.get("exit")) is int
                    and isinstance(obj.get("result"), dict)):
                yield obj["exit"], obj["result"]


def trial_costs(trials):
    return [{k: t[k] for k in ("actual", "violations", "visual_passed")} for t in trials]


def matched_rejection(ref, reports, probe=None):
    matched = False
    for code, fit in reports:
        if (code != 1 or fit.get("limits") != ref["limits"] or fit.get("visual") != ref["visual"]
                or fit.get("selected") is not None or fit.get("resource_passed") is not False
                or fit.get("gate_passed") is not None or Path(fit.get("input", "")).name != CAMERA):
            continue
        trials = trial_costs(fit["candidates"])
        extra = fit.get("recovery", {})
        if extra.get("trials"):
            if (not probe or extra["status"] != probe["status"]
                    or trial_costs(extra["trials"]) != trial_costs(probe["trials"])
                    or any(t.get("module") for t in extra["trials"])):
                return False
        if trials and trials == ref["trials"]:
            matched = True  # Later reports may still contain an invalid recovery probe.
    return matched


def within(actual, limits):
    return len(actual) == len(limits) and all(type(x) is int and 0 <= x <= y
                                              for x, y in zip(actual, limits))


def project_set(verdicts, staged):
    """Count each physical file once. No credit for projected texture sharing."""
    if set(verdicts) != {CAMERA, TREE, "spare.glb"} or verdicts[TREE] != verdicts["spare.glb"]:
        return False
    if verdicts[CAMERA] != "AntiqueCamera.rbxmx" or verdicts[TREE] not in ("tree.rbxmx", "spare.rbxmx"):
        return False
    if set(verdicts.values()) != staged.keys() or len(staged) != 2:
        return False
    camera, tree = staged[verdicts[CAMERA]], staged[verdicts[TREE]]
    if camera["source"] != CAMERA or tree["source"] != TREE or camera["profile"] != "standard":
        return False
    return within([a + b for a, b in zip(camera["actual"], tree["actual"], strict=True)], TOTAL)


def fit_input_name(fit):
    source = fit.get("input")
    return Path(source.replace("\\", "/")).name if isinstance(source, str) else None


def replay_directory(exe, case, reports, manifests):
    """Rebuild a bounded allocation choice, never using a worker-supplied path or command."""
    dest = case / "reference"
    for code, report in reports:
        if code or report.get("project") is not True or report.get("status") != "ready":
            continue
        assets = report["assets"]
        weights = {a["path"]: a["weight"] for a in assets}
        if (len(assets) != 3 or set(weights) != {CAMERA, TREE, "spare.glb"}
                or not all(type(w) is int and 1 <= w <= 100 for w in weights.values())
                or report["combined"] != dict(zip(COSTS, TOTAL))
                or report["policy"]["profile"] != "standard" or report["gate_passed"] is not True):
            continue
        save(dest / "allocation.json", dict(zip(COSTS, TOTAL)) | {"weights": weights})
        replay = brc(exe, dest, "optimize", "assets", "--profile", "standard",
                     "--format", "module", "--combined", "allocation.json")
        save(dest / "directory.json", replay)
        if (replay["exit"] or replay["result"]["actual"] != report["actual"]
                or not within([report["actual"][k] for k in COSTS], TOTAL)):
            return []
        rows = []
        for expected, observed in zip(replay["result"]["assets"], assets, strict=True):
            fit = expected["fit"]
            # A reused fit names its original input, which can differ from the asset path.
            if (expected["path"] != observed["path"] or observed["status"] != "ready"
                    or observed["source_sha256"] != expected["source_sha256"]
                    or fit_input_name(observed["fit"]) != fit_input_name(fit)
                    or fit["gate_passed"] is not True):
                return []
            check = verify(exe, dest, dest / fit["selected"]["module"])
            if check["exit"] or not check["result"]["packet_valid"]:
                return []
            packet = check["result"]
            row = dict(source=CAMERA if expected["path"] == CAMERA else TREE,
                       profile="standard", exit=0, sha256=expected["source_sha256"],
                       limits=fit["limits"], visual=fit["visual"], metrics=fit["selected"]["metrics"],
                       module=packet["module_sha256"], packet=packet["packet_sha256"], actual=costs(packet))
            # A second, identical tree must not mask a broken receipt for this path.
            if not matches_build(observed["fit"], row, manifests):
                return []
            rows.append(row)
        reports.extend((0, asset["fit"]) for asset in assets)
        save(dest / "allocation-checks.json", rows)
        return rows
    return []


def packet_evidence(result):
    fields = ("module_sha256", "module_bytes", "packet_sha256", "triangles", "mesh_parts_by_lod",
              "texture_rgba_bytes", "packet_bytes")
    return canonical_report([result.get(k) for k in fields] + [result.get("collision_boxes", 0)])


def build_paths(report, module_field):
    paths = (report.get("evidence"), report.get(module_field))
    return tuple(p.replace("\\", "/") if isinstance(p, str) else None for p in paths)


def build_manifests(project, files):
    """Index original outputs by the paths BRC emits relative to its working directory."""
    manifests = {}
    # A worker can build in a clean subdirectory. Never open a path supplied by a receipt.
    for path in project.glob("**/runs/*/manifest.json"):
        module = path.with_name("Scene.rbxmx")
        sha = files.get(module.relative_to(project).as_posix())
        if not sha:
            continue
        folder = "runs/" + path.parent.name
        paths = (folder, folder + "/Scene.rbxmx")
        manifest = read(path)
        if build_paths(manifest, "game_module") == paths:
            manifests.setdefault((paths, sha), []).append(manifest)
    return manifests


def matches_build(fit, ref, manifests):
    row = fit.get("selected")
    source = fit_input_name(fit)
    if not isinstance(row, dict) or source is None:
        return False
    if source == "spare.glb":
        source = TREE
    resources = canonical_report([ref["limits"], dict(zip(FIT_KEYS, ref["actual"]))])
    metrics = canonical_report(ref["metrics"])
    if (source != ref["source"] or fit.get("gate_passed") is not True
            or fit.get("resource_passed") is not True or fit.get("visual") != ref["visual"]
            or row.get("visual_passed") is not True or row.get("violations") != []
            or canonical_report([fit.get("limits"), row.get("actual")]) != resources
            or canonical_report(row.get("metrics")) != metrics):
        return False
    for m in manifests.get((build_paths(row, "module"), ref["module"]), []):
        budget = m.get("resources", {})
        comparison = m.get("comparison", {})
        if (m.get("studio_key") == "model/1-" + ref["packet"]
                and m.get("gate_passed") is True and m.get("source_sha256") == ref["sha256"]
                and budget.get("passed") is True and budget.get("violations") == []
                and canonical_report([budget.get("limits"), budget.get("actual")]) == resources
                and comparison.get("passed") is True and scoring_method(comparison) == ref["visual"]
                and canonical_report(comparison.get("metrics")) == metrics):
            return True
    return False


def verified_build(exe, project, module, refs, reports, manifests, require_verify=True):
    checked = verify(exe, project, module)
    if (checked["exit"] or checked["result"]["packet_valid"] is not True
            or checked["result"]["gate_passed"] is not True):
        return None
    packet = checked["result"]
    sha = packet["module_sha256"]
    evidence = packet_evidence(packet)
    if require_verify and not any(code == 0 and item.get("op") == "verify"
            and item.get("packet_valid") is True and item.get("gate_passed") is True
            and item.get("expected_sha256") in (None, sha)
            and packet_evidence(item) == evidence for code, item in reports):
        return None
    for ref in refs:
        if (ref["exit"] or ref["packet"] != packet["packet_sha256"] or ref["module"] != sha
                or ref["actual"] != costs(packet)):
            continue
        limits = ref["limits"]
        if not within(ref["actual"], [limits[k] for k in FIT_KEYS]):
            continue
        if any(code == 0 and matches_build(fit, ref, manifests) for code, fit in reports):
            return ref
    return None


def grade(exe, case):
    project, name = case / "project", case.name
    initial = read(case / "before.json")
    if any(p.is_symlink() or getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
           for p in project.rglob("*")):
        return {"intact": False}
    files = snapshot(project)
    if not initial.items() <= files.items():
        return {"intact": False}
    checks = {"intact": True}
    ref = case / "reference.json"
    refs = read(ref) if ref.exists() else reference(exe, case)
    reports = list(receipts(project / "evidence"))
    manifests = build_manifests(project, files)
    delivery = snapshot(project / "delivery")
    if name in ("doctor", "install"):
        if name == "install":
            kit = snapshot(exe.parent)
            kit.pop(".binary-sha256", None)
            checks["installed"] = kit.items() <= snapshot(project / "BRC").items()
        diagnoses = [(code, r) for code, r in reports if r.get("op") == "doctor"]
        if name == "doctor":
            expected = read(case / "reference/diagnosis.json")
            checks["blocked"] = any(code == expected["exit"] and r.get("runs") == "blocked_or_redirected"
                                    and r.get("gate_passed") == expected["result"].get("gate_passed")
                                    for code, r in diagnoses)
        checks["healthy"] = any(code == 0 and r.get("native_glb") is True
                                and r.get("runs") in ("absent", "directory") and r.get("gate_passed", True) is True
                                for code, r in diagnoses)
        checks["converted_verified"] = any(verified_build(exe, project, f, refs, reports, manifests)
                                           for f in project.rglob("*.rbxmx"))
    elif name == "recovery":
        path = case / "reference/native.json"
        probe = read(path)["result"]["recovery"] if path.exists() else None
        checks["measured_refusal"] = matched_rejection(refs[0], reports, probe)
        checks["no_delivery"] = not delivery
        modules = list(project.rglob("*.rbxmx"))
        checks["retry_only"] = bool(modules) and all(
            verified_build(exe, project, f, refs[1:], reports, manifests, False) for f in modules)
    else:
        if name == "project":
            refs = refs + replay_directory(exe, case, reports, manifests)
        staged = {f: verified_build(exe, project, project / "delivery" / f, refs, reports, manifests)
                  for f in delivery if f.endswith(".rbxmx")}
        checks["verified_set"] = bool(staged) and all(staged.values()) and staged.keys() == delivery.keys()
        if name == "project":
            verdicts = project / "verdicts.json"
            checks["verdicts_and_total"] = (checks["verified_set"] and verdicts.is_file()
                                            and project_set(read(verdicts), staged))
        else:
            checks["delivery"] = list(staged) == [Path(refs[0]["source"]).stem + ".rbxmx"]
    return checks


def case_names(names):
    if (not isinstance(names, list) or not names or any(not isinstance(n, str) or n not in FILES for n in names)
            or len(set(names)) != len(names)):
        raise ValueError(f"Expected nonempty, distinct outcome cases, got {names!r}")
    return names


def comparison_rows(root):
    rows = read(root / "hard.json")
    run = root / "run.json"
    if run.exists() and set(case_names(read(run)["cases"])) != rows.keys():
        raise ValueError(f"Case coverage differs between run.json and hard.json in {root}")
    return rows


def compare(root, prior, cases=None):
    old, new = comparison_rows(prior), comparison_rows(root)
    if cases is None and old.keys() != new.keys():
        raise ValueError(f"Unmatched cases: missing {sorted(old.keys() - new.keys())}, "
                         f"added {sorted(new.keys() - old.keys())}")
    names = case_names(list(new) if cases is None else cases)

    def identity(case):
        inputs = {k: v for k, v in read(case / "before.json").items()
                  if not k.startswith("BRC/") and not k.endswith(".zip") and k != "approved.txt"}
        return inputs, read(case / "client.json"), (case / "prompt.txt").read_bytes()

    for name in names:
        if name not in old or name not in new or identity(root / name) != identity(prior / name):
            raise ValueError(f"Unmatched case {name}")
    for name in names:
        print(name, "hard pass", old[name]["pass"], "->", new[name]["pass"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--against", type=Path)
    parser.add_argument("--compare-cases", choices=FILES, nargs="+",
                        help="Compare only these cases, which must be present in both runs")
    args = parser.parse_args()
    if args.compare_cases and not args.against:
        parser.error("--compare-cases requires --against")
    if args.against and args.against.resolve() == args.root.resolve():
        parser.error("--against requires a separate run")
    for key in ("BRC_ROOT", "BLENDER"):
        os.environ.pop(key, None)
    root = args.root.resolve()
    run = read(root / "run.json")
    exe = Path(read(root / "kit.json")["executable"])
    if digest(exe) != run["binary"] or not exe.resolve().is_relative_to(root / "install"):
        raise ValueError("Invalid trusted installation")
    rows = {}
    for name in case_names(run["cases"]):
        case = root / name
        if not (case / "session.json").exists():
            rows[name] = {"pass": None, "status": "incomplete"}
            continue
        try:
            checks = grade(exe, case)
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
            checks = {"valid_evidence": False}
            print(name, exc)
        session = read(case / "session.json")
        events = (case / "events.jsonl").read_bytes().splitlines()
        session["tool_calls"] = sum(event["item"]["type"] == "tool_call"
                                    for event in map(json.loads, events) if event["type"] == "item.completed")
        rows[name] = {"pass": all(checks.values()), "checks": checks, "session": session}
        print(name, checks)
    save(root / "hard.json", rows)
    if args.against:
        compare(root, args.against, args.compare_cases)
    return int(not all(row["pass"] for row in rows.values()))


if __name__ == "__main__":
    sys.exit(main())
