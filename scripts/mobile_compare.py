"""Cold Windows GLB comparison. Run with python -B scripts/mobile_compare.py."""

import argparse
import ctypes
import hashlib
import json
import os
import platform
import shutil
import statistics
import struct
import subprocess
import tempfile
import time
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

from bench import Memory, stats
from bench_mobile import ROOT, source
from mobile_suite import silhouette_passed, verify_views

OUT = ROOT / ".local/mobile/compare"
BRC = ROOT / "target/release/brc.exe"


def resolve_blender():
    override = os.getenv("BLENDER")
    found = shutil.which(override or "blender")
    if found or override:
        return Path(found or override).resolve()
    return (
        Path(os.environ["LOCALAPPDATA"])
        / "Programs/Blender Foundation/blender-4.5.17-windows-x64/blender.exe"
    ).resolve()


BLENDER = resolve_blender()
PACK = OUT / "gltfpack.exe"
URL = (
    "https://github.com/zeux/meshoptimizer/releases/download/v1.3/gltfpack-windows.zip"
)
SHA = "f6e9c09d66af23da3da71b86f0652d2413e81c734e0aecd1cd3d0e6e6e8645c0"
TARGET = 3000
METHODS = ["brc", "blender", "gltfpack"]
ORIGINALS = {"WaterBottle", "BoomBox", "Lantern", "BarramundiFish"}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def install_pack(fetch):
    archive = OUT / "gltfpack-windows-v1.3.zip"
    if not archive.exists() and fetch:
        with urllib.request.urlopen(URL, timeout=60) as response:
            data = response.read(16 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != SHA:
            raise ValueError("gltfpack download SHA-256 mismatch")
        archive.write_bytes(data)
    if not archive.exists():
        raise FileNotFoundError("Pass --fetch to download gltfpack 1.3")
    if digest(archive) != SHA:
        raise ValueError("gltfpack archive SHA-256 mismatch")
    with zipfile.ZipFile(archive) as z:
        PACK.write_bytes(z.read("gltfpack.exe"))


def triangles(path):
    """Count triangle instances in the default scene of these static GLBs."""
    with path.open("rb") as f:
        magic, version, size, n, kind = struct.unpack("<4sIII4s", f.read(20))
        if (magic, version, size, kind) != (b"glTF", 2, path.stat().st_size, b"JSON"):
            raise ValueError("Invalid GLB")
        doc = json.loads(f.read(n))
    count = 0
    pending = list(doc["scenes"][doc.get("scene", 0)]["nodes"])
    while pending:
        node = doc["nodes"][pending.pop()]
        pending.extend(node.get("children", []))
        if "EXT_mesh_gpu_instancing" in node.get("extensions", {}):
            raise ValueError("Unsupported instancing")
        if "mesh" not in node:
            continue
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            index = prim.get("indices", prim["attributes"]["POSITION"])
            length = doc["accessors"][index]["count"]
            if prim.get("mode", 4) != 4 or length % 3:
                raise ValueError("Expected triangle lists")
            count += length // 3
    if not count:
        raise ValueError("No triangles")
    return count


def invoke(work, stage, command, sample):
    env = dict(
        os.environ,
        TEMP=str(work),
        TMP=str(work),
        TMPDIR=str(work),
        BLENDER_USER_RESOURCES=str(work / "user"),
        PYTHONDONTWRITEBYTECODE="1",
    )
    log = work / (stage + ".log")
    with log.open("wb") as stream:
        start = time.perf_counter_ns()
        with subprocess.Popen(
            command, cwd=work, env=env, stdout=stream, stderr=subprocess.STDOUT
        ) as proc:
            try:
                code = proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                code = -1
            wall = (time.perf_counter_ns() - start) / 1e6
            memory = Memory(size=ctypes.sizeof(Memory))
            if not stats(int(proc._handle), ctypes.byref(memory), memory.size):
                raise ctypes.WinError()
    sample[stage] = {
        "wall_ms": round(wall, 3),
        "peak_bytes": memory.peak_ws,
        "exit": code,
    }
    if code:
        raise RuntimeError(f"{stage} exit {code}")
    return log.read_bytes()


def trial(work, name, method, original, count, sample, evidence):
    path = original
    if method != "brc":
        path = work / "reduced.glb"
        if method == "blender":
            cmd = [
                BLENDER,
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                ROOT / "blender/mobile_decimate.py",
                "--",
                original,
                path,
                str(count),
                str(TARGET),
            ]
        else:
            cmd = [
                PACK,
                "-i",
                original,
                "-o",
                path,
                "-noq",
                "-si",
                str(TARGET / count),
                "-se",
                "0.02",
            ]
        log = invoke(work, "reduce", cmd, sample)
        reduced = triangles(path)
        evidence.update(
            glb_triangles=reduced,
            glb_over_target=reduced > TARGET,
            glb_sha256=digest(path),
            reducer_warnings=log.lower().count(b"warning"),
        )
    budget = TARGET if method == "brc" else 6000
    raw = invoke(
        work,
        "module",
        [
            BRC,
            "--input",
            path,
            "--direct-glb",
            "--mobile",
            "--module-only",
            "--atlas-size",
            "128",
            "--budget",
            str(budget),
            "--json",
            "--name",
            name,
        ],
        sample,
    )
    result = json.loads(raw)["result"]
    module = work / result["game_module"]
    if (
        result["source_sha256"] != digest(path)
        or not result["direct_glb"]
        or not result["module_only"]
        or result["profile"] != "mobile"
        or result["gate_passed"] is not None
        or not module.stat().st_size
    ):
        raise ValueError("Wrong module provenance or profile")
    (actual,) = result["triangles"]
    if not actual:
        raise ValueError("Empty module")
    evidence.update(
        imported_triangles=result["source_triangles"],
        module_triangles=actual,
        over_target=actual > TARGET,
        module_sha256=digest(module),
        packet_bytes=result["packet_bytes"],
        texture_rgba_bytes=result["texture_rgba_bytes"],
        parts=result["parts"],
        material_blockers=result["material_blockers"],
        issues=dict(Counter(issue["code"] for issue in result["issues"])),
    )
    if method != "brc":
        evidence["residual_delta"] = actual - evidence["glb_triangles"]
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Download pinned gltfpack if missing"
    )
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Keep raw trials and the absolute-path scoring manifest",
    )
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be positive")
    lock = json.loads((ROOT / "assets/library/sources.json").read_bytes())
    names = [row["name"] for row in lock["models"].values()]
    if len(names) != len(ORIGINALS) or set(names) != ORIGINALS:
        raise ValueError("Expected the four distinct mobile comparison originals")
    OUT.mkdir(parents=True, exist_ok=True)
    install_pack(args.fetch)
    inputs = [
        source(row, lock["revision"], args.fetch) for row in lock["models"].values()
    ]
    binaries = tool_hashes()
    if args.keep:
        return compare(
            Path(tempfile.mkdtemp(dir=OUT, prefix="run-")), args, lock, inputs, binaries
        )
    with tempfile.TemporaryDirectory(dir=OUT, prefix="run-") as tmp:
        return compare(Path(tmp), args, lock, inputs, binaries)


def tool_hashes():
    return {"brc": digest(BRC), "blender": digest(BLENDER), "gltfpack": digest(PACK)}


def compare(run, args, lock, inputs, binaries):
    rows = {}
    views = {}
    summary = {
        "system": platform.platform(),
        "binary_sha256": binaries,
        "source_revision": lock["revision"],
        "gltfpack_zip_sha256": SHA,
        "target": TARGET,
        "views_sha256": digest(ROOT / "scripts/mobile_views.py"),
        "trials": args.trials,
        "results": rows,
    }
    for i in range(args.trials):
        for path in inputs if i % 2 == 0 else reversed(inputs):
            count = triangles(path)
            offset = (i + inputs.index(path)) % len(METHODS)
            for method in METHODS[offset:] + METHODS[:offset]:
                name = f"{path.stem}_{method}"
                row = rows.setdefault(name, {"source_triangles": count, "samples": []})
                work = run / str(i + 1) / name
                work.mkdir(parents=True)
                sample, evidence = {}, {}
                row["samples"].append(sample)
                try:
                    module = trial(work, name, method, path, count, sample, evidence)
                except (
                    OSError,
                    ValueError,
                    RuntimeError,
                    KeyError,
                    struct.error,
                ) as error:
                    (work / "error.txt").write_text(str(error), encoding="utf-8")
                    sample["error"] = type(error).__name__
                    row["status"] = "failed"
                else:
                    if i == 0:
                        views[name] = {
                            "id": name,
                            "source": str(path),
                            "module": str(module),
                        }
                        row["status"] = "ok"
                if i == 0:
                    row["evidence"] = evidence
                elif evidence != row["evidence"]:
                    sample["evidence"] = evidence
                    if row["status"] == "ok":
                        row["status"] = "unstable"
                print(
                    i + 1,
                    name,
                    row["status"],
                    evidence.get("module_triangles"),
                    flush=True,
                )
    for spec in lock["models"].values():
        source(spec, lock["revision"], False)
    for name, row in rows.items():
        if row["status"] != "ok":
            views.pop(name, None)
            continue
        for stage in row["samples"][0]:
            measurements = [s[stage] for s in row["samples"]]
            row[stage] = {
                "median_ms": statistics.median(s["wall_ms"] for s in measurements),
                "max_peak_bytes": max(s["peak_bytes"] for s in measurements),
            }
    scores = verify_views(BLENDER, run, list(views.values())) if views else []
    if binaries != tool_hashes() or summary["views_sha256"] != digest(
        ROOT / "scripts/mobile_views.py"
    ):
        raise RuntimeError("Tool or view script changed during comparison")
    for score in scores:
        row = rows[score["id"]]
        row["silhouettes"] = score
        evidence = row["evidence"]
        row["geometry_passed"] = (
            silhouette_passed(score)
            and not evidence["over_target"]
            and not evidence.get("glb_over_target")
            and evidence.get("residual_delta", 0) == 0
        )
    for filename, data in [
        *([("views.json", list(views.values()))] if args.keep else []),
        ("quality.json", scores),
        ("summary.json", summary),
    ]:
        artifact = run / filename
        artifact.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        (OUT / filename).write_bytes(artifact.read_bytes())
    print(run if args.keep else OUT / "summary.json")
    return int(
        len(views) != len(inputs) * len(METHODS)
        or any(not r.get("geometry_passed") for r in rows.values())
    )


if __name__ == "__main__":
    raise SystemExit(main())
