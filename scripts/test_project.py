"""Exercise policies and safe cleanup in a disposable, offline workspace."""

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from test_kit import fixture


def check(exe, work):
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
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check(Path(sys.argv[1]).resolve(), Path(temp))
    print("project policy and cleanup checks passed")
