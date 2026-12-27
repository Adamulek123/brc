"""Exercise bounded refusal probes and replay their requests against the real CLI."""

import json
import sys
import tempfile
from pathlib import Path

from test_kit import runner
from test_multi_angle import back_panel
from test_normal_fit import relief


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
    before = set(root.rglob("*.rbxmx"))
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
