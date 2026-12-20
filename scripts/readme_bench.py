"""Windows comparison of direct optimization and two preprocessing workflows."""

import argparse
import json
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from mobile_compare import BLENDER, PACK, ROOT, install_pack
from mobile_suite import packet_cost, require, sha
from production_suite import verify_geometry


def build(exe, work, case, method):
    source = ROOT / case["source"]["path"]
    count = case["source_triangles"]
    path = source if method == "direct" else work / "reduced.glb"
    if method == "blender":
        prep = [
            BLENDER,
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            ROOT / "blender/mobile_decimate.py",
            "--",
            source,
            path,
            str(count),
            "6000",
        ]
    elif method == "gltfpack":
        prep = [
            PACK,
            "-i",
            source,
            "-o",
            path,
            "-noq",
            "-si",
            str(6000 / count),
            "-se",
            "0.02",
        ]
    cmd = [exe, "optimize", path, "--target", "roblox-mobile", "--brief", "--json"]
    with (work / "preprocess.log").open("wb") as log:
        start = time.perf_counter_ns()
        if method != "direct":
            subprocess.run(
                prep,
                cwd=work,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=300,
            )
        proc = subprocess.run(
            cmd, cwd=work, stdout=subprocess.PIPE, timeout=300, check=False
        )
        elapsed = (time.perf_counter_ns() - start) / 1e6
    reply = json.loads(proc.stdout)
    require(
        reply["exit"] == proc.returncode == 0,
        f"{case['id']} {method} failed: {reply.get('error')}",
    )
    selected = reply["result"]["selected"]
    module = work / selected["module"]
    actual, packet = packet_cost(module)
    require(
        actual == selected["actual"]
        and selected["visual_passed"]
        and not selected["violations"],
        "invalid selection",
    )
    digest = sha(module)
    if method == "direct":
        require(digest == case["module"]["sha256"], "direct module changed")
    return (
        elapsed,
        module,
        {
            "actual": actual,
            "source_sha256": case["source"]["sha256"],
            "module_sha256": digest,
            "packet_sha256": packet,
        },
    )


def run(exe, grid, output):
    install_pack(False)
    output.mkdir()
    rows = {}
    jobs = []
    methods = ["direct", "blender", "gltfpack"]
    cases = json.loads((grid / "data.json").read_bytes())["cases"]
    for trial in range(3):
        for i, case in enumerate(cases):
            source = ROOT / case["source"]["path"]
            require(sha(source) == case["source"]["sha256"], "changed GLB")
            start = (i + trial) % 3
            for method in methods[start:] + methods[:start]:
                key = case["id"] + "-" + method
                with tempfile.TemporaryDirectory(dir=output) as temp:
                    elapsed, module, result = build(exe, Path(temp), case, method)
                    print(key, round(elapsed), flush=True)
                    if trial == 0:
                        saved = output / (key + ".rbxmx")
                        saved.write_bytes(module.read_bytes())
                        jobs.append(
                            {
                                "id": key,
                                "source": str(source),
                                "module": str(saved),
                                **{
                                    k: v
                                    for k, v in result.items()
                                    if k.endswith("sha256")
                                },
                            }
                        )
                        rows[key] = {
                            **result,
                            "source_triangles": case["source_triangles"],
                            "status": "compiled",
                            "ms": [],
                        }
                    require(
                        all(rows[key][k] == v for k, v in result.items()),
                        "unstable build",
                    )
                    rows[key]["ms"].append(round(elapsed, 3))
    for row in rows.values():
        row["median_ms"] = statistics.median(row["ms"])
    verify_geometry(BLENDER, output, jobs, rows, colors=True)
    data = {"sha256": {p.name: sha(p) for p in (exe, BLENDER, PACK)}, "rows": rows}
    (output / "timings.json").write_text(
        json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("grid", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.exe.resolve(strict=True), args.grid, args.output.resolve())
