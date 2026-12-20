"""Exercise policies and safe cleanup in a disposable, offline workspace."""

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from test_kit import fixture


def check_mobile_target(exe, work):
    run = runner(exe, work)
    fixture(work / "prop.glb")
    mobile = "roblox-mobile"
    args = ("optimize", "prop.glb", "--target", mobile)
    spec = {"op": "optimize", "input": "prop.glb", "target": mobile, "plan": True}
    config = work / "brc.json"
    caps = run("--capabilities")["optimize"]["targets"][mobile]
    assert caps["profile"] == "standard"
    run("optimize", "prop.glb", expected=2)
    run(*args, "--profile", "standard", expected=2)
    run(*args, "--target", mobile, expected=2)
    run(*args, "--triangles", "42", expected=2)
    run(*args, "--reference", "missing.png", expected=2)
    run("optimize", "prop.glb", "--target", "unknown", expected=2)
    run("estimate", "prop.glb", "--target", mobile, expected=2)
    for invalid in [
        dict(spec, profile="standard"),
        dict(spec, target=None),
        dict(spec, target="unknown"),
        dict(spec, op="estimate"),
        dict(spec, triangles=42),
    ]:
        run("-", wire=json.dumps(invalid), expected=2)
    plan = run(*args, "--plan")
    assert plan["policy"] == {
        "target": mobile,
        "profile": "standard",
        "source": "builtin",
    }
    assert plan["gate_passed"] is None and plan["plan"]["control"]
    assert plan["limits"] == {
        "triangles": 6000,
        "mesh_parts": 24,
        "texture_rgba_bytes": 1310720,
        "packet_bytes": 3200000,
    }
    assert run("-", wire=json.dumps(spec))["policy"] == plan["policy"]
    assert not config.exists() and not (work / "runs").exists()
    built = run(*args)
    assert built["gate_passed"] and built["policy"] == plan["policy"]
    assert built["optimization"] == plan["optimization"]
    assert built["visual"] == "coverage_control"
    assert plan["plan"]["jobs"][2]["when"] == "previous_transfer_rejected"
    assert not built["selected"]["decisions"]["normal_transfer"]
    assert not built["selected"]["decisions"]["retried_without_transfer"]
    fixture(work / "black.glb", black=True)
    dark = run("optimize", "black.glb", "--target", mobile)
    assert dark["gate_passed"] and dark["selected"]["coverage"]["iou"] == 1
    run("verify", built["selected"]["module"])
    # A bad target must leave the worker usable for a scored reference build.
    jobs = [
        dict(spec, target="unknown"),
        dict(spec, plan=False, brief=True, reference=built["control"]["reference"]),
    ]
    output = subprocess.check_output(
        [exe, "--worker"],
        cwd=work,
        input="".join(json.dumps(job) + "\n" for job in jobs),
        text=True,
        timeout=60,
    )
    error, reply = map(json.loads, output.splitlines())
    assert error["exit"] == 2 and reply["exit"] == 0
    result = reply["result"]
    assert result["visual"] == "provided_reference" and result["gate_passed"]
    assert result["selected"]["actual"] == built["selected"]["actual"]
    assert not config.exists()

    policy = run("init")["policy"]
    assert caps["fallback"] == policy["profiles"]["standard"]
    assert run("optimize", "prop.glb", "--plan")["limits"] == plan["limits"]
    policy["profiles"]["standard"]["texture_bytes"] = 0
    data = json.dumps(policy).encode()
    config.write_bytes(data)
    rejected = run(*args, "--brief", expected=1)
    assert rejected["selected"] is None and not rejected["resource_passed"]
    assert rejected["limits"]["texture_rgba_bytes"] == 0
    assert rejected["policy"] == dict(
        plan["policy"], source="brc.json", sha256=hashlib.sha256(data).hexdigest()
    )
    assert run("-", wire=json.dumps(spec))["limits"] == rejected["limits"]
    assert config.read_bytes() == data
    del policy["profiles"]["standard"]
    for bad in [json.dumps(policy), "not json"]:
        config.write_text(bad)
        run(*args, expected=2)
        assert config.read_text() == bad


def runner(exe, work):
    def run(*args, expected=0, wire=None):
        p = subprocess.run(
            [exe, "--json", *args],
            input=wire,
            cwd=work,
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )
        assert p.returncode == expected, (args, p.stdout, p.stderr)
        reply = json.loads(p.stdout)
        assert reply["exit"] == expected, reply
        return reply.get("result", reply)

    return run


def check(exe, work):
    run = runner(exe, work)
    fixture(work / "prop.glb")
    run("estimate", "prop.glb", expected=2)
    result = run("init")
    config = work / "brc.json"
    data = config.read_bytes()
    assert result["policy"] == json.loads(data)
    run("init", expected=2)
    assert config.read_bytes() == data
    run("optimize", "prop.glb", "--profile", "unknown", expected=2)
    spec = {"op": "estimate", "input": "prop.glb", "profile": "tight"}
    estimate = run("-", wire=json.dumps(spec))
    assert estimate["estimates"][0]["max_full_maps"] == 2
    assert estimate["policy"]["sha256"] == hashlib.sha256(data).hexdigest()
    run("optimize", "prop.glb", "--plan")
    for invalid in [
        '{"op":"init","op":"estimate","input":"prop.glb"}',
        json.dumps(dict(spec, profile=None)),
        json.dumps(dict(spec, typo=True)),
    ]:
        run("-", expected=2, wire=invalid)
    for invalid in [
        "[1,{}]",
        '{"version":1,"profiles":{"standard":[1,2,3,4]}}',
        '{"version":1,"version":1,"profiles":{}}',
    ]:
        config.write_text(invalid)
        run("estimate", "prop.glb", expected=2)
    assert not (work / "runs").exists()
    config.write_bytes(data)
    built = run("optimize", "prop.glb", "--profile", "tight", "--brief")
    module = work / built["selected"]["module"]
    saved = module.read_bytes()
    assert built["gate_passed"] and built["selected"]["coverage"]["iou"] == 1
    run("verify", str(module))
    policy = json.loads(data)
    policy["profiles"]["tight"]["texture_bytes"] = 0
    config.write_text(json.dumps(policy))
    denied = run("-", wire=json.dumps(dict(spec, op="optimize")), expected=1)
    assert denied["selected"] is None and not denied["resource_passed"]
    assert run("clean")["count"] == 0

    def plan(*args, expected=0):
        return run("clean", "--days", "0", *args, expected=expected)

    before = plan()
    assert not before["applied"] and before["count"] == len(denied["candidates"]) > 1
    keep = work / "runs" / before["directories"][0]
    (keep / "user-file").write_bytes(b"keep")
    plan("--apply", before["digest"], expected=2)
    after = plan()
    assert after["count"] == before["count"] - 1
    assert plan("--apply", after["digest"])["applied"]
    assert plan()["directories"] == []
    assert (keep / "manifest.json").is_file() and (
        keep / "user-file"
    ).read_bytes() == b"keep"
    assert module.read_bytes() == saved


if __name__ == "__main__":
    for test in (check, check_mobile_target):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            test(Path(sys.argv[1]).resolve(), Path(temp))
    print("project policy and cleanup checks passed")
