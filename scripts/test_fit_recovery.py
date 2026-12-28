"""Exercise bounded refusal probes and replay their requests against the real CLI."""

import json
import sys
import tempfile
from pathlib import Path

from test_kit import runner
from test_multi_angle import back_panel
from test_normal_fit import relief
from test_pack import grid
from test_source import encode_glb


def check_interrupted_probe(run, root):
    # Optimize accepts a dark coverage control. A single-view explicit fit
    # rejects it before measuring any alternatives.
    data = grid(8)
    size = int.from_bytes(data[12:16], "little")
    scene = json.loads(data[20:20 + size])
    scene["materials"] = [{"pbrMetallicRoughness": {"baseColorFactor": [0, 0, 0, 1]}}]
    scene["meshes"][0]["primitives"][0]["material"] = 0
    (root / "dark.glb").write_bytes(encode_glb(scene, data[28 + size:]))
    limits = dict(triangles=256, parts=2, texture_bytes=1310720, packet_bytes=1)
    (root / "brc.json").write_text(json.dumps({"version": 1, "profiles": {"standard": limits}}))
    args = ("optimize", "dark.glb", "--probe-recovery")
    refused = run(*args, code=1)
    assert refused["selected"] is None and refused["resource_passed"] is False
    assert refused["gate_passed"] is None and refused["visual"] == "coverage_control"
    rec = refused["recovery"]
    assert not rec["trials"] and rec["retry"] is None and "blank" in rec["probe_error"]
    assert rec["status"] == "probe_error" and "recovery.probe_error" in refused["next"]
    assert "revise the source" not in refused["next"]

    exhausted = run(*args, "--multi-angle", code=1)["recovery"]
    assert exhausted["status"] == "no_tested_pass" and exhausted["trials"]
    assert "probe_error" not in exhausted


def check_small_source(run, root):
    # Even a quarter of the lowest original budget exceeds this 128-face grid.
    (root / "grid.glb").write_bytes(grid(8))
    spec = {
        "input": "grid.glb",
        "triangles": 6000,
        "parts": 1,
        "texture_bytes": 16,
        "packet_bytes": 3000,
        "coverage_control": True,
    }
    refused = run("-", request={"fit": dict(spec, probe_recovery=True)}, code=1)
    assert refused["selected"] is None and refused["resource_passed"] is False
    assert refused["gate_passed"] is None
    assert all(row["actual"]["triangles"] == 128 and row["violations"] == ["packet_bytes"]
               for row in refused["candidates"])
    rec = refused["recovery"]
    assert rec["status"] == "tested_pass"
    assert {row["budget"] for row in rec["trials"]} == {64, 32}
    assert rec["retry"]["fit"]["triangles"] == 32
    for key in ("parts", "texture_bytes", "packet_bytes", "coverage_control"):
        assert rec["retry"]["fit"][key] == spec[key]
    built = run("-", request=rec["retry"])
    assert built["gate_passed"]
    assert built["selected"]["actual"] == rec["smallest_tested_pass"]["actual"]
    assert run("verify", built["selected"]["module"])["packet_valid"]


def check(exe, root):
    run = runner(exe, root)
    relief(root)
    spec = dict(input="fan.glb", triangles=1024, parts=2, texture_bytes=1310720,
                packet_bytes=8000, coverage_control=True)
    probe = dict(spec, probe_recovery=True)
    cap = run("--capabilities")["fit"]["recovery"]
    assert cap["max_extra_trials"] == 8
    plan = run("-", request={"fit": dict(probe, plan=True)})
    assert plan["plan"]["recovery"] == cap and not (root / "runs").exists()
    for bad in (None, "true", 1):
        run("-", request={"fit": dict(spec, probe_recovery=bad)}, code=2)
    plain = run("-", request={"fit": spec}, code=1)
    assert plain["recovery"]["status"] == "not_probed"
    assert not plain["recovery"]["trials"] and plain["recovery"]["retry"] is None
    tested = run("fit", "fan.glb", "--triangles", "1024", "--parts", "2",
                 "--texture-bytes", "1310720", "--packet-bytes", "8000",
                 "--coverage-control", "--brief", "--probe-recovery", code=1)
    assert not tested["resource_passed"] and tested["gate_passed"] is None
    assert tested["selected"] is None
    assert [r["actual"] for r in tested["candidates"]] == [
        r["actual"] for r in plain["candidates"]
    ]
    recovery = tested["recovery"]
    assert recovery["status"] == "tested_pass"
    rows = recovery["trials"]
    assert 0 < len(rows) <= cap["max_extra_trials"]
    assert not list(root.rglob("*.rbxmx"))
    assert not any(row.get("module") for row in rows)
    best = recovery["smallest_tested_pass"]
    passes = [row for row in rows if row["visual_passed"] and not row["violations"]]
    assert len(passes) == 2
    assert rows[best["trial"]] == min(passes, key=lambda r: r["actual"]["packet_bytes"])
    retry = recovery["retry"]
    assert retry["fit"]["triangles"] < spec["triangles"]
    for key in ("parts", "texture_bytes", "packet_bytes", "coverage_control"):
        assert retry["fit"][key] == spec[key]
    built = run("-", request=retry)
    assert built["gate_passed"] and built["selected"]["actual"] == best["actual"]
    assert "recovery" not in built
    assert run("verify", built["selected"]["module"])["packet_valid"]
    check_small_source(run, root)
    before = set(root.rglob("*.rbxmx"))
    denied = run("-", request={"fit": dict(probe, format="glb")}, code=1)
    replay = denied["recovery"]["retry"]
    assert replay["fit"]["format"] == "glb" and not list(root.rglob("Scene.glb"))
    auto = run("-", request={"fit": dict(probe, format="auto")}, code=1)
    assert auto["format"] == "glb" and auto["recovery"]["retry"] == replay
    assert not list(root.rglob("Scene.glb")) and set(root.rglob("*.rbxmx")) == before
    winner = run("-", request=replay)["selected"]
    assert winner["actual"] == best["actual"] and "module" not in winner
    run("verify", winner["glb"], "--sha256", winner["glb_sha256"])
    assert list(root.rglob("Scene.glb")) == [root / winner["glb"]]
    for parts in (0, 2):
        refused = run("-", request={"fit": dict(probe, parts=parts, packet_bytes=1)}, code=1)
        rec = refused["recovery"]
        assert rec["status"] == ("no_tested_pass" if parts else "no_alternative")
        assert rec["retry"] is None and rec["smallest_tested_pass"] is None
        if not parts:
            assert not rec["trials"]
            assert refused["candidates"][0]["actual"]["packet_bytes"] is None
    back_panel(root / "lines.glb")
    miss = run("-", request={"fit": dict(probe, input="lines.glb", multi_angle=True,
                                          packet_bytes=3200000)}, code=1)
    assert miss["resource_passed"] and not miss["gate_passed"]
    assert miss["recovery"]["retry"] is None
    check = miss["recovery"]["failures"][0]
    assert check["view"] == "multi_angle" and check["actual"] > check["limit"]
    check_interrupted_probe(run, root)
    assert set(root.rglob("*.rbxmx")) == before
    miss["recovery"] = {"retry": {"op": "init"}, "status": "tested_pass"}
    (root / "miss.json").write_text(json.dumps(miss))
    explained = run("explain", "miss.json")
    assert explained["failures"][0] == check and "retry" not in explained


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for recovery checks")
    with tempfile.TemporaryDirectory(dir=".") as scratch:
        check(Path(sys.argv[1]).resolve(), Path(scratch).resolve())
