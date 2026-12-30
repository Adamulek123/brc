"""Run from the checkout with a release brc and a headless Blender 4.5."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from cases import CASES, HOLDOUTS, fixture

HERE = Path(__file__).resolve().parent
CONFIG = {
    "size": 160,
    "width": 3.2,
    "samples": 64,
    "seed": 7,
    "views": {"front": [0, -1, 0], "rear": [-5, 8, 2], "rim": [2, -5, 6]},
    "backgrounds": {"dark": 0.02, "light": 0.82, "unlit": 0},
    "unlit_cases": ["opaque", "glow"],
}
FORMATS = ("glb", "auto", "module")
DENIAL = "GLB export requires opaque, non-emissive materials"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def capture_hashes(root, jobs):
    hashes = {}
    for job in jobs:
        folder = Path(job["folder"])
        if digest(Path(job["path"])) != job["sha256"]:
            raise ValueError("Render input digest mismatch")
        for file in folder.iterdir():
            if file.suffix in (".exr", ".npy", ".json"):
                hashes[str(file.relative_to(root))] = digest(file)
    return hashes


def invoke(exe, folder, tag, args):
    cmd = [str(exe), *args, "--json"]
    start = time.monotonic()
    proc = subprocess.run(cmd, check=False, cwd=folder, capture_output=True, timeout=180)
    save(
        folder / (tag + "-call.json"),
        {"argv": cmd, "exit": proc.returncode, "seconds": time.monotonic() - start},
    )
    (folder / (tag + ".json")).write_bytes(proc.stdout)
    (folder / (tag + ".stderr")).write_bytes(proc.stderr)
    reply = json.loads(proc.stdout)
    if proc.returncode != reply["exit"]:
        raise ValueError(f"{tag} process and JSON exit disagree")
    return reply


def expected(case, fmt):
    if case == "opaque":
        return "module" if fmt == "module" else "glb"
    return "unsupported" if fmt == "glb" else "module"


def optimize(exe, source, work, fmt):
    reply = invoke(
        exe, work, "fit", ["optimize", str(source), "--target", "roblox-mobile", "--format", fmt]
    )
    return inspect_fit(reply, work, fmt, lambda args: invoke(exe, work, "verify", args))


def inspect_fit(reply, work, fmt, verify):
    """Require the same fit, refusal and verification evidence on replay."""
    result = reply.get("result") or {}
    record = {
        "exit": reply["exit"],
        "reason": reply.get("error") or result.get("format_reason"),
        "limits": result.get("limits"),
        "status": "failed",
    }
    if reply["exit"] != 0:
        if (
            reply["exit"] == 2
            and fmt == "glb"
            and DENIAL in reply.get("error", "")
            and not result.get("selected")
            and not list(work.rglob("Scene.*"))
        ):
            record["status"] = "unsupported"
        return record
    selected = result["selected"]
    if not (result["gate_passed"] and result["resource_passed"] and selected["visual_passed"]):
        raise ValueError("Selected output lacks a passing BRC gate")
    if any(selected["actual"][k] > cap for k, cap in result["limits"].items()):
        raise ValueError("Selected output exceeds budget")
    (kind,) = [k for k in ("glb", "module") if selected.get(k)]
    artifact = (work / selected[kind]).resolve()
    if (
        not artifact.is_relative_to(work)
        or artifact.suffix != {"glb": ".glb", "module": ".rbxmx"}[kind]
    ):
        raise ValueError("Unexpected output path")
    sha = digest(artifact)
    args = ["verify", str(artifact)]
    if kind == "glb":
        args += ["--sha256", selected["glb_sha256"]]
    reply = verify(args)
    check = reply.get("result") or {}
    if (
        reply["exit"]
        or not check.get("gate_passed")
        or (kind == "glb" and (sha != check.get("glb_sha256") or sha != selected["glb_sha256"]))
        or (
            kind == "module"
            and (not check.get("packet_valid") or sha != check.get("module_sha256"))
        )
    ):
        raise ValueError("Verification failed")
    if fmt == "auto" and kind == "module" and DENIAL not in (record["reason"] or ""):
        raise ValueError("Missing material fallback reason")
    return dict(
        record,
        status=kind,
        path=str(artifact),
        sha256=sha,
        actual=selected["actual"],
        decisions=selected.get("decisions"),
        issues=selected.get("issues"),
    )


def protocol(extended):
    if extended:
        return CASES | HOLDOUTS, dict(
            CONFIG, extended=True, unlit_cases=[*CONFIG["unlit_cases"], "cyan", "violet"]
        )
    return CASES, CONFIG


def prepare(root, exe, repo, repeats, extended=False):
    cases, config = protocol(extended)
    jobs, records = [], []
    for repeat in range(1, repeats + 1):
        for case in cases:
            base = root / str(repeat) / case
            base.mkdir(parents=True)
            source = base / (case + ".glb")
            source.write_bytes(fixture(case))
            source_sha = digest(source)
            ref = str(base / "source")
            jobs.append({"case": case, "path": str(source), "folder": ref, "sha256": source_sha})
            captures = {}
            for fmt in FORMATS:
                work = base / fmt
                work.mkdir()
                row = {
                    "case": case,
                    "repeat": repeat,
                    "request": fmt,
                    "source_sha256": source_sha,
                    "expected": expected(case, fmt),
                    "reference": ref,
                }
                try:
                    row.update(optimize(exe, source, work, fmt))
                except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
                    row.update(status="failed", reason=str(exc))
                if row["status"] in ("glb", "module"):
                    key = (row["status"], row["sha256"])
                    if key not in captures:
                        captures[key] = str(work / "render")
                        jobs.append(
                            {
                                "case": case,
                                "path": row["path"],
                                "folder": captures[key],
                                "sha256": row["sha256"],
                            }
                        )
                    row["capture"] = captures[key]
                records.append(row)
                print(repeat, case, fmt, row["status"], row.get("reason"), flush=True)
                save(root / "records.json", records)
    if not any(r.get("capture") for r in records):
        raise ValueError("No verified outputs. Inspect records.json and fit logs.")
    return dict(config, repo=str(repo), jobs=jobs, repeats=repeats, brc_sha256=digest(exe))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="new directory, never overwritten")
    parser.add_argument("--repo", type=Path, default=HERE.parents[1])
    parser.add_argument("--brc", type=Path, required=True)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--extended", action="store_true", help="also measure four additional tints")
    args = parser.parse_args()
    if args.repeats < 2:
        parser.error("at least two repetitions required")
    root, exe, repo = (
        args.out.resolve(),
        args.brc.resolve(strict=True),
        args.repo.resolve(strict=True),
    )
    blender = args.blender.resolve(strict=True)
    root.mkdir(parents=True, exist_ok=False)
    for var in ("TMP", "TEMP", "TMPDIR"):
        os.environ[var] = str(root)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    for var in ("RESOURCES", "CONFIG", "SCRIPTS", "DATAFILES", "EXTENSIONS"):
        os.environ["BLENDER_USER_" + var] = str(root / "blender-user" / var.lower())
    for tag, args_ in [("capabilities", ["--capabilities"]), ("profiles", ["profiles"])]:
        if invoke(exe, root, tag, args_)["exit"]:
            raise ValueError(f"{tag} failed")
    spec = prepare(root, exe, repo, args.repeats, args.extended)
    scripts = [repo / "scripts" / (f + ".py") for f in ("gallery_render", "mobile_views")]
    scripts += [
        repo / "blender/cycles_device.py",
        HERE / "cases.py",
        HERE / "capture.py",
        HERE / "run.py",
    ]
    spec["scripts"] = {p.name: digest(p) for p in scripts}
    spec["blender_sha256"] = digest(blender)
    save(root / "spec.json", spec)
    cmd = [
        str(blender),
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "-t",
        "3",
        "--python-exit-code",
        "1",
        "--python",
        str(HERE / "capture.py"),
        "--",
        str(root / "spec.json"),
    ]
    save(root / "command.json", cmd)
    start = time.monotonic()
    with (root / "blender.log").open("wb") as stream:
        proc = subprocess.run(
            cmd, check=False, cwd=root, stdout=stream, stderr=subprocess.STDOUT, timeout=3600
        )
    save(root / "render.json", {"exit": proc.returncode, "seconds": time.monotonic() - start})
    proc.check_returncode()
    # Only the worker's successful first run can establish the capture hashes.
    hashes = capture_hashes(root, spec["jobs"])
    with (root / "captures.sha256.json").open("x", encoding="utf-8") as manifest:
        json.dump(hashes, manifest, indent=2)
        manifest.write("\n")
    from score import evaluate

    return evaluate(root)


if __name__ == "__main__":
    sys.exit(main())
