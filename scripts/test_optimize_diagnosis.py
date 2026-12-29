"""Exercise inline optimize failures with generated assets and the release CLI."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from test_kit import fixture, runner
from test_multi_angle import LIMITS, back_panel
from test_normal_fit import relief
from test_source import encode_glb
from test_worker import mcp_server


def check(exe, root):
    run = runner(exe, root)
    assets = root / "models"
    assets.mkdir()
    relief(assets)
    fixture(assets / "prop.glb")
    fan = "models/fan.glb"
    prop = "models/prop.glb"
    policy = root / "brc.json"

    def limits(**changes):
        standard = dict(LIMITS, **changes)
        policy.write_text(json.dumps(dict(version=1, profiles=dict(standard=standard))))

    def plain(name, code=1):
        proc = subprocess.run(
            [exe, "optimize", name, "--profile", "standard", "--brief"],
            cwd=root, capture_output=True, timeout=60,
        )
        assert proc.returncode == code, proc.stderr
        return json.loads(proc.stdout), proc.stderr.decode()

    limits(triangles=1024, packet_bytes=8000)
    result, message = plain(fan)
    diagnosis = result["diagnosis"]
    row = result["candidates"][diagnosis["candidate"]]
    assert diagnosis["actual"] == row["actual"]
    assert diagnosis["requested"] == result["limits"]
    assert diagnosis["violations"] == row["violations"] == ["packet_bytes"]
    assert diagnosis["actual"]["packet_bytes"] > 8000
    assert fan in message and "packet_bytes" in message and "8000" in message
    assert str(row["actual"]["packet_bytes"]) in message and diagnosis["action"] in message
    assert not result["recovery"]["trials"] and result["selected"] is None
    assert len(json.dumps(diagnosis)) < 1024
    # A read-only descriptor makes writes to stderr fail.
    with policy.open("rb") as sink:
        silent = subprocess.run(
            [exe, "optimize", fan, "--profile", "standard", "--brief"],
            cwd=root, stdout=subprocess.PIPE, stderr=sink, timeout=60,
        )
    assert silent.returncode == 1 and json.loads(silent.stdout)["diagnosis"] == diagnosis
    spec = dict(input=fan, profile="standard")
    request = dict(spec, op="optimize")
    assert run("-", request=request, code=1)["diagnosis"] == diagnosis
    worker = subprocess.run(
        [exe, "--worker"], cwd=root, input=json.dumps(request).encode() + b"\n",
        capture_output=True, check=True, timeout=60,
    )
    wire = json.loads(worker.stdout)
    assert wire["exit"] == 1 and wire["result"]["diagnosis"] == diagnosis
    assert not worker.stderr
    assert "diagnosis" not in run("optimize", fan, "--plan")
    bad = assets / "truncated.glb"
    bad.write_bytes(b"truncated")
    with mcp_server(exe, root) as rpc:
        for name, code in [(fan, 1), ("models/truncated.glb", 2)]:
            response = rpc("tools/call", dict(name="brc_optimize", arguments=dict(spec, input=name)))
            reply = response["structuredContent"]
            assert response["isError"] and json.loads(response["content"][0]["text"]) == reply
            assert reply["exit"] == code
            if code == 1:
                assert reply["result"]["diagnosis"] == diagnosis
                assert reply["result"]["decision"]["status"] == "blocked"
            else:
                assert set(reply) == {"exit", "error"} and name in reply["error"]
                assert "static GLB import failed" in reply["error"]
    assert not list(root.rglob("Scene.rbxmx"))
    mixed, message = plain("models", 2)
    assert mixed["actual"] is None and mixed["summary"]["ready"] == 1
    rejected, ready, error = mixed["assets"]
    assert mixed["diagnosis"]["path"] == error["path"] == "truncated.glb"
    assert "truncated.glb" in message and error["error"] in message
    assert mixed["diagnosis"]["asset"] == 2 and "actual" not in mixed["diagnosis"]
    assert rejected["fit"]["diagnosis"] == diagnosis and "diagnosis" not in ready["fit"]
    bad.unlink()
    blocked = run("optimize", "models", code=1)
    assert blocked["diagnosis"]["path"] == "fan.glb"
    assert blocked["diagnosis"]["actual"] == diagnosis["actual"]

    # Each separate instance needs its one triangle, even at the lowest tier.
    data = (root / prop).read_bytes()
    size = int.from_bytes(data[12:16], "little")
    scene = json.loads(data[20:20 + size])
    scene["nodes"] = [
        {"mesh": 0, "translation": [2 * (i % 5), 2 * (i // 5), 0]} for i in range(20)
    ]
    scene["scenes"][0]["nodes"] = list(range(20))
    (root / "cluster.glb").write_bytes(encode_glb(scene, data[28 + size:]))
    limits(triangles=16)
    d = run("optimize", "cluster.glb", "--target", "roblox-auto", code=1)["diagnosis"]
    assert d["actual"]["triangles"] == 20 and d["violations"] == ["triangles"]
    assert d["triangle_limit"] == d["requested"]["triangles"] == 16

    for cap, field in [("parts", "mesh_parts"), ("texture_bytes", "texture_rgba_bytes")]:
        limits(**{cap: 0})
        denied = run("optimize", prop, "--fast", code=1)
        d = denied["diagnosis"]
        assert d["actual"][field] > d["requested"][field] == 0
        assert "Withhold" in d["action"] and d["action"] in denied["next"]
        assert d["actual"]["packet_bytes"] is None and "visual" not in d
        if cap == "parts":
            assert d["actual"]["texture_rgba_bytes"] is None
    for cap, minimum in [("texture_bytes", 15), ("packet_bytes", 32)]:
        limits(**{cap: minimum})
        denied = run("optimize", prop, "--fast", code=1)
        assert "Withhold" in denied["diagnosis"]["action"]
    limits(parts=1)
    combined, message = plain("models")
    assert combined["summary"]["ready"] == 2
    d = combined["diagnosis"]
    assert d["scope"] == "combined" and d["violations"] == ["parts"]
    assert d["actual"] == combined["actual"] and d["requested"] == combined["combined"]
    assert "combined" in message and "parts" in message

    limits()
    (root / "totals.json").write_text(json.dumps(dict(LIMITS, triangles=1)))
    floor = run("optimize", "models", "--combined", "totals.json", code=1)["diagnosis"]
    assert floor["scope"] == "combined" and floor["violations"] == ["triangles"]
    assert "paths" in floor["action"] and "one triangle" in floor["action"]
    (root / "totals.json").write_text(json.dumps(dict(LIMITS, packet_bytes=0)))
    partial = run("optimize", "models", "--combined", "totals.json", code=1)
    assert partial["actual"] is None and partial["rounds"][0]["actual"]["packet_bytes"] > 0
    d = partial["diagnosis"]
    assert d["scope"] == "candidate" and d["requested"]["packet_bytes"] == 0
    assert "Withhold" in d["action"] and "allocation" in d["action"]
    assert d["actual"] == partial["assets"][d["asset"]]["fit"]["candidates"][d["candidate"]]["actual"]
    (assets / "scene.blend").touch()
    manual = run("optimize", "models", "--plan", code=1)["diagnosis"]
    assert manual["scope"] == "manual_review" and "actual" not in manual

    back_panel(root / "lines.glb")
    miss = run("optimize", "lines.glb", "--multi-angle", "--brief", code=1)
    d = miss["diagnosis"]
    failed = miss["candidates"][d["candidate"]]["multi_angle"]["views"][-1]
    assert not failed["passed"] and d["visual"]["direction"] == failed["direction"]
    assert d["visual"]["actual"] == failed["color"] > d["visual"]["limit"]
    assert d["visual"]["check"] == "color"
    assert "diagnosis" not in run("optimize", "lines.glb")
    policy.write_text("{")
    error = run("optimize", prop, code=2)
    assert set(error) == {"exit", "error"} and "brc.json" in error["error"]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as work:
        check(Path(sys.argv[1]).resolve(), Path(work))
