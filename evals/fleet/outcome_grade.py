"""Replay trusted profiles outside each worker's project, then check files, never prose."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import sys

from agent_client import brc, digest, read, save, snapshot, verify
from first_grade import FIT_KEYS, canonical_report, costs
from outcomes import CAMERA, COSTS, GLASS, TREE, TOTAL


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


def replay_directory(exe, case, reports):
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
        replay = brc(exe, dest, "optimize", "assets", "--profile", "standard", "--combined", "allocation.json")
        save(dest / "directory.json", replay)
        if (replay["exit"] or replay["result"]["actual"] != report["actual"]
                or not within([report["actual"][k] for k in COSTS], TOTAL)):
            return []
        rows = []
        for expected, observed in zip(replay["result"]["assets"], assets, strict=True):
            fit = expected["fit"]
            if (expected["path"] != observed["path"] or observed["status"] != "ready"
                    or observed["source_sha256"] != expected["source_sha256"]
                    or fit["gate_passed"] is not True):
                return []
            check = verify(exe, dest, dest / fit["selected"]["module"])
            if check["exit"] or not check["result"]["packet_valid"]:
                return []
            packet = check["result"]
            rows.append(dict(source=CAMERA if expected["path"] == CAMERA else TREE,
                             profile="standard", exit=0, sha256=expected["source_sha256"],
                             limits=fit["limits"], visual=fit["visual"], metrics=fit["selected"]["metrics"],
                             module=packet["module_sha256"], packet=packet["packet_sha256"], actual=costs(packet)))
        reports.extend((0, asset["fit"]) for asset in assets)
        save(dest / "allocation-checks.json", rows)
        return rows
    return []


def packet_evidence(result):
    fields = ("module_sha256", "packet_sha256", "triangles", "mesh_parts_by_lod",
              "texture_rgba_bytes", "packet_bytes")
    return canonical_report([result.get(k) for k in fields] + [result.get("collision_boxes", 0)])


def verified_build(exe, project, module, refs, reports, manifests, require_verify=True):
    checked = verify(exe, project, module)
    if checked["exit"] or checked["result"]["packet_valid"] is not True:
        return None
    packet = checked["result"]
    sha = packet["module_sha256"]
    evidence = packet_evidence(packet)
    if require_verify and not any(code == 0 and item.get("op") == "verify"
            and item.get("packet_valid") is True and item.get("gate_passed") is True
            and packet_evidence(item) == evidence for code, item in reports):
        return None
    for ref in refs:
        if (ref["exit"] or ref["packet"] != packet["packet_sha256"] or ref["module"] != sha
                or ref["actual"] != costs(packet)):
            continue
        limits = ref["limits"]
        if not within(ref["actual"], [limits[k] for k in FIT_KEYS]):
            continue
        resources = canonical_report([limits, dict(zip(FIT_KEYS, ref["actual"]))])
        for code, fit in reports:
            row = fit.get("selected") or {}
            if not isinstance(fit.get("input"), str):
                continue
            source = Path(fit["input"]).name
            if source == "spare.glb":
                source = TREE
            if (code != 0 or source != ref["source"] or fit.get("gate_passed") is not True
                    or fit.get("resource_passed") is not True or fit.get("visual") != ref["visual"]
                    or row.get("visual_passed") is not True or row.get("violations") != []
                    or canonical_report([fit.get("limits"), row.get("actual")]) != resources
                    or row.get("metrics") != ref["metrics"]):
                continue
            if any(m.get("studio_key") == "model/1-" + ref["packet"]
                   and m.get("gate_passed") is True and m.get("source_sha256") == ref["sha256"]
                   and canonical_report([m.get("resources", {}).get(k) for k in ("limits", "actual")]) == resources
                   for m in manifests):
                return ref
    return None


def grade(exe, case):
    project, name = case / "project", case.name
    initial = read(case / "before.json")
    if (any(p.is_symlink() or getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            for p in project.rglob("*"))
            or not initial.items() <= snapshot(project).items()):
        return {"intact": False}
    checks = {"intact": True}
    ref = case / "reference.json"
    refs = read(ref) if ref.exists() else reference(exe, case)
    reports = list(receipts(project / "evidence"))
    manifests = [read(f) for f in project.rglob("manifest.json")]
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
            refs = refs + replay_directory(exe, case, reports)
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


def compare(root, prior):
    old, new = (read(p / "hard.json") for p in (prior, root))
    for name in new:
        def identity(p):
            case = p / name
            inputs = {k: v for k, v in read(case / "before.json").items()
                      if not k.startswith("BRC/") and not k.endswith(".zip") and k != "approved.txt"}
            return inputs, read(case / "client.json"), (case / "prompt.txt").read_bytes()
        if name not in old or identity(root) != identity(prior):
            raise ValueError(f"Unmatched case {name}")
        print(name, "hard pass", old[name]["pass"], "->", new[name]["pass"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--against", type=Path)
    args = parser.parse_args()
    for key in ("BRC_ROOT", "BLENDER"):
        os.environ.pop(key, None)
    root = args.root.resolve()
    run = read(root / "run.json")
    exe = Path(read(root / "kit.json")["executable"])
    if digest(exe) != run["binary"] or not exe.resolve().is_relative_to(root / "install"):
        raise ValueError("Invalid trusted installation")
    rows = {}
    for name in run["cases"]:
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
        compare(root, args.against)
    return int(not all(row["pass"] for row in rows.values()))


if __name__ == "__main__":
    sys.exit(main())
