"""Portable multi-angle approval and negative controls. No Blender required."""

import argparse
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from test_kit import fixture, runner
from test_source import encode_glb, rgb_png, triangle
from test_worker import text_worker

LIMITS = {
    "triangles": 5600,
    "parts": 18,
    "texture_bytes": 1310720,
    "packet_bytes": 3200000,
}


def back_panel(path):
    # A high-frequency texture hidden by a plain panel from the lit camera.
    row = bytes([0, 0, 0, 255, 255, 255]) * 256
    image = rgb_png(512, 512, [row] * 512)
    data = triangle(image)
    n = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20 : 20 + n])
    binary = data[28 + n :]
    # A large occluder, offset towards the camera along its view vector.
    mesh = json.loads(json.dumps(doc["meshes"][0]))
    mesh["primitives"][0]["material"] = 1
    doc["meshes"].append(mesh)
    doc["materials"].append({"doubleSided": True})
    doc["materials"][0]["doubleSided"] = True
    doc["nodes"].append(
        {"mesh": 1, "translation": [-0.1, -0.1, 0.01], "scale": [1.35, 1.35, 1.35]}
    )
    doc["scenes"][0]["nodes"].append(1)
    path.write_bytes(encode_glb(doc, binary))


def check(exe, work):
    run = runner(exe, work)
    fixture(work / "prop.glb")
    fixture(work / "dark.glb", black=True)
    spec = dict(input="prop.glb", op="optimize", target="roblox-mobile", multi_angle=True)
    args = ["optimize", "prop.glb", "--target", "roblox-mobile", "--format", "module"]
    plan = run(*args, "--multi-angle", "--plan")
    assert plan["multi_angle"] == run("--capabilities")["optimize"]["multi_angle"]
    assert len(plan["multi_angle"]["directions"]) == 5 and not (work / "runs").exists()
    assert "multi_angle" not in run(*args, "--plan")
    assert "multi_angle" not in run(*args, "--fast", "--plan")
    for option in ({"reference": "ref.png"}, {"fast": True}, {"input": "prop.blend"}):
        error = run("-", request=dict(spec, plan=True, **option), code=2)
        assert "multi_angle" in error["error"]
    for option in ({"reference": "ref.png"}, {"budget_only": True}):
        run(
            "-",
            request={"fit": dict(LIMITS, input="prop.glb", multi_angle=True, **option)},
            code=2,
        )
    assert not (work / "runs").exists()
    ordinary = run(*args)
    assert ordinary["gate_passed"] and "multi_angle" not in ordinary["selected"]
    approved = run(*args, "--multi-angle")
    module = work / approved["selected"]["module"]
    run("verify", str(module))
    assert module.read_bytes() == (work / ordinary["selected"]["module"]).read_bytes()
    checks = approved["selected"]["multi_angle"]
    assert checks["passed"] and checks["source"] == "decoded_glb"
    assert len(checks["views"]) == 5 and all(v["passed"] for v in checks["views"])
    assert run("-", request=dict(spec, brief=True))["selected"]["multi_angle"] == checks
    assert run("-", request=dict(spec, input="dark.glb"))["selected"]["multi_angle"][
        "passed"
    ]
    draft = run(*args, "--fast")
    assert draft["gate_passed"] is None and "multi_angle" not in draft["selected"]
    tight = dict(LIMITS, input="prop.glb", multi_angle=True, packet_bytes=1)
    capped = run("-", request={"fit": tight}, code=1)
    assert not capped["resource_passed"] and capped["selected"] is None
    assert capped["candidates"]
    assert all("multi_angle" not in row for row in capped["candidates"])
    # Reuse a single source across mixed requests, in both directions.
    single = dict(input="prop.glb", coverage_control=True, **LIMITS)
    multi = dict(single, multi_angle=True)
    for jobs in ([single, multi, single], [multi, single, multi]):
        rows = run("-", request=jobs)["fits"]
        for job, row in zip(jobs, rows, strict=True):
            assert row["exit"] == 0
            assert row["result"]["selected"].get("multi_angle") == (
                checks if job is multi else None
            )
    # A cached black control must not change ordinary blank-image validation.
    dark = dict(single, input="dark.glb")
    checked = dict(dark, multi_angle=True)
    for jobs in ([dark, checked], [checked, dark]):
        rows = run("-", request=jobs, code=2)["fits"]
        for job, row in zip(jobs, rows, strict=True):
            if job is checked:
                assert (
                    row["exit"] == 0
                    and row["result"]["selected"]["multi_angle"]["passed"]
                )
            else:
                assert row["exit"] == 2 and "blank" in row["error"]
    # Keep multi-angle on and vary only the validation policy. A tight cap
    # prevents candidate rendering from masking a skipped control check.
    masked = dict(checked, packet_bytes=1)
    ordinary_dark = dict(masked, coverage_control=False)
    assert "blank" in run("-", request={"fit": ordinary_dark}, code=2)["error"]
    for jobs in ([masked, ordinary_dark], [ordinary_dark, masked]):
        rows = run("-", request=jobs, code=2)["fits"]
        for job, row in zip(jobs, rows, strict=True):
            if job is masked:
                assert row["exit"] == 1 and not row["result"]["resource_passed"]
            else:
                assert row["exit"] == 2 and "blank" in row["error"]
    # Repeating UVs must also repeat in the source control.
    row = bytes([255, 0, 0] * 8 + [0, 255, 0] * 8)
    data = bytearray(triangle(rgb_png(16, 16, [row] * 16)))
    start = struct.unpack_from("<I", data, 12)[0] + 28
    struct.pack_into("<6f", data, start + 72, -1, 0, 3, 0, -1, 1)
    (work / "repeat.glb").write_bytes(data)
    repeated = run("-", request=dict(spec, input="repeat.glb"))
    assert repeated["selected"]["multi_angle"]["passed"]
    back_panel(work / "lines.glb")
    request = dict(input="lines.glb", coverage_control=True, **LIMITS)
    initial = run("-", request={"fit": request})
    assert initial["gate_passed"]
    assert run("optimize", "lines.glb", "--target", "roblox-mobile")["gate_passed"]
    before = set(work.rglob("Scene.*"))
    refused = run("optimize", "lines.glb", "--multi-angle", code=1)
    assert refused["format"] == "glb" and refused["gate_passed"] is False
    assert refused["selected"] is None and "format_reason" not in refused
    assert set(work.rglob("Scene.*")) == before
    # A cached first-view pass is insufficient even for an identical packet.
    plain = dict(request, coverage_control=False)
    rows = run("-", request=[plain, dict(plain, multi_angle=True), plain], code=1)["fits"]
    assert [row["exit"] for row in rows] == [0, 1, 0]
    for result in (
        run("-", request={"fit": dict(request, multi_angle=True)}, code=1),
        run("-", request=dict(spec, input="lines.glb", brief=True), code=1),
    ):
        assert result["gate_passed"] is False and result["selected"] is None
        rejected = [r for r in result["candidates"] if r.get("multi_angle")]
        assert rejected
        for row in rejected:
            assert not row.get("module") and not row.get("glb") and row["visual_passed"] is False
            score = row["multi_angle"]
            assert not score["passed"] and not score["views"][-1]["passed"]
            folder = work / row["evidence"]
            assert not (folder / "Scene.rbxmx").exists()
            manifest = json.loads((folder / "manifest.json").read_bytes())
            assert (
                manifest["comparison"]["multi_angle"] == score
                and not manifest["gate_passed"]
            )
            reason = run("explain", folder / "manifest.json")
            assert reason["visual_misses"] == 1
            assert {a["code"] for a in reason["actions"]} == {"color"}
        (work / "miss.json").write_text(json.dumps(result))
        reason = run("explain", "miss.json")
        assert reason["visual_misses"] == len(rejected)
        assert any(a["code"] == "color" for a in reason["actions"])

    # Only the extra camera lost silhouette coverage. The lit view passed.
    comparison = {
        "metrics": {"iou": 1, "color": 0},
        "coverage": {"iou": 1},
        "multi_angle": {
            "passed": False,
            "views": [
                {"direction": [1, 0, 0], "passed": True, "iou": 1, "color": 0},
                {"direction": [0, 1, 0], "passed": False, "iou": 0.8, "color": 0},
            ],
        },
    }
    for report in (
        {"fit": True, "candidates": [dict(comparison, visual_passed=False)]},
        {
            "source_triangles": 100,
            "triangles": [80],
            "comparison": dict(comparison, passed=False),
        },
    ):
        (work / "silhouette.json").write_text(json.dumps(report))
        reason = run("explain", "silhouette.json")
        assert reason["visual_misses"] == 1 and reason["top_region"] is None
        assert [a["code"] for a in reason["actions"]] == ["iou"]
        assert "failed view" in reason["actions"][0]["action"]


def mobile(exe, work):
    """Run the pinned palette corpus through one worker, checking actual output bytes."""
    from mobile_suite import MANIFEST, ROOT, packet_cost, sha

    subprocess.run(
        [sys.executable, "-B", ROOT / "scripts/mobile_assets.py"], check=True
    )
    models = json.loads(MANIFEST.read_bytes())["models"]
    assert len(models) == len({m["sha256"] for m in models}) == 200
    worst_iou, worst_color = 1.0, 0.0
    with text_worker(exe, cwd=work) as proc:
        for model in models:
            src = ROOT / model["path"]
            assert sha(src) == model["sha256"]
            req = {
                "input": str(src),
                "op": "optimize",
                "format": "module",
                "target": "roblox-mobile",
                "multi_angle": True,
                "brief": True,
            }
            print(json.dumps(req), file=proc.stdin, flush=True)
            reply = json.loads(proc.stdout.readline())
            assert reply["exit"] == 0, (model["id"], reply)
            selected = reply["result"]["selected"]
            checks = selected["multi_angle"]
            assert checks["passed"] and checks["source"] == "decoded_glb"
            assert len(checks["views"]) == 5
            for view in checks["views"]:
                assert (
                    view["passed"]
                    and 0.95 <= view["iou"] <= 1
                    and 0 <= view["color"] <= 0.06
                )
                worst_iou = min(worst_iou, view["iou"])
                worst_color = max(worst_color, view["color"])
            module = (work / selected["module"]).resolve(strict=True)
            assert module.is_relative_to(work.resolve())
            assert packet_cost(module)[0] == selected["actual"]
    print(
        json.dumps(
            {"passed": len(models), "min_iou": worst_iou, "max_color": worst_color}
        )
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument(
        "--mobile",
        action="store_true",
        help="Also require five-view approval for 200 installed mobile models",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        exe = args.exe
        if sys.platform == "win32" and not exe.suffix:
            exe = exe.with_suffix(".exe")
        exe = exe.resolve(strict=True)
        check(exe, Path(temp))
        if args.mobile:
            mobile(exe, Path(temp))
    print("Multi-angle validation passed")
