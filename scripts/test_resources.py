"""Check module resource limits via the CLI, JSONL worker and embedded host."""

import ctypes
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


def control(row):
    """Derive the limits from the ordinary scene report, independently of resources."""
    actual = dict(
        triangles=max(row["triangles"]),
        mesh_parts=row["parts"],
        texture_rgba_bytes=row["texture_rgba_bytes"],
        packet_bytes=row["packet_bytes"],
    )
    assert all(type(value) is int and value > 0 for value in actual.values()), actual
    assert row["gate_passed"] is None and row.get("resources") is None
    module = Path(row["game_module"]).read_bytes()
    raw = "".join(v.text for v in ET.fromstring(module).iter("string") if v.get("name") == "Value").encode()
    packet = json.loads(raw)
    assert len(raw) == actual["packet_bytes"]
    assert sum(m["size"] ** 2 * 4 for m in packet["maps"].values()) == actual["texture_rgba_bytes"]
    levels = list(zip(*(p["levels"] for p in packet["parts"]), strict=True))
    assert max(sum(len(f) // 3 for f in lod) for lod in levels) == actual["triangles"]
    actual["mesh_parts"] = max(sum((len(f) + 47999) // 48000 for f in lod) for lod in levels)
    return actual, module, sum(len(m["rgba"]) for m in packet["maps"].values())


def verify(row, job, baseline, *violations):
    actual, module, _ = baseline
    root = Path("runs", job["name"])
    assert Path(row["evidence"]).resolve() == root.resolve(), row
    manifest = json.loads((root / "manifest.json").read_bytes())
    assert row["gate_passed"] is manifest["gate_passed"] is None
    limits = job.get("resource_limits")
    if limits is None:
        assert not violations and row.get("resources") is manifest.get("resources") is None
    else:
        report = row["resources"]
        assert report == manifest["resources"], row
        assert report["passed"] is (not violations) and report["limits"] == limits, report
        assert sorted(report["violations"]) == sorted(violations), report
        # Geometry yields both counts. Later stages must not report invented zeros.
        if "triangles" in violations or "mesh_parts" in violations:
            actual = dict(actual, texture_rgba_bytes=None, packet_bytes=None)
        elif "texture_rgba_bytes" in violations:
            actual = dict(actual, packet_bytes=None)
        assert report["actual"] == actual, report
    if violations:
        assert "game_module" not in row and "game_module" not in manifest
        assert {file.name for file in root.iterdir()} == {"manifest.json"}
    else:
        assert {file.name for file in root.iterdir()} == {"manifest.json", "Scene.rbxmx"}
        assert Path(row["game_module"]) == Path(manifest["game_module"]) == root / "Scene.rbxmx"
        assert (root / "Scene.rbxmx").read_bytes() == module


def exercise(ask, repo, agent):
    caps = ask({"capabilities": True})
    assert caps["resource_limits"] is True
    surfaces = repo / ".local/surfaces"
    first = dict(name="metal", input=str(surfaces / "CompareMetallic.glb"),
                 direct_glb=True, module_only=True, atlas_size=128, lods=3, budget=2000)
    second = dict(name="coat", input=str(surfaces / "CompareClearcoat.glb"),
                  direct_glb=True, module_only=True, atlas_size=64, mobile=True)
    zero = {"triangles": 0}
    gated = dict(first, name="retry", resource_limits=zero)
    invalid = dict(gated, module_only=False)
    for limits in [
        {}, [], [0], [1, 2, 3, 4], None, {"triangles": None},
        {"triangles": 1, "parts": 1}, {"mesh_parts": -1},
        {"triangles": True}, {"packet_bytes": 1.5}, {"texture_rgba_bytes": "0"},
    ]:
        ask(dict(gated, resource_limits=limits), 2)
    for request in [
        invalid, dict(gated, preview_only=True),
        dict(batch=[first], resource_limits=zero),
        dict(batch=[first, invalid]),
        dict(batch={"direct_glbs": [first, dict(gated, resource_limits={})]}),
    ]:
        ask(request, 2)
    if agent:
        ask(dict(invalid, check=True), 2)
        ask(dict(batch=[first, invalid], check=True), 2)
        ask(dict(batch=[gated], recover=True), 2)  # Snapshot recovery only.
        planned, = ask(dict(gated, check=True))["jobs"]
        assert planned["resource_limits"] == zero and planned["module_only"]
    assert not Path("runs").exists()

    plain = ask({"batch": [first, second]})
    assert plain["gate_passed"] is None and plain.get("resource_passed") is None
    desktop, mobile = plain["jobs"]
    assert len(desktop["triangles"]) == 3 and len(mobile["triangles"]) == 1
    metal, coat = control(desktop), control(mobile)
    limits = metal[0]
    exact = dict(gated, resource_limits=limits)
    verify(ask(exact), exact, metal)
    # A payload equal to the limit still needs the JSON envelope. Each map
    # is padded separately. Recover the sizes from the successful XML.
    payload = metal[2]
    assert 0 < payload < limits["packet_bytes"]
    edge = dict(first, name="payload-only", resource_limits={"packet_bytes": payload})
    verify(ask(edge, 1), edge, metal, "packet_bytes")
    for field, value in limits.items():
        job = dict(first, name="under-" + field, resource_limits={field: value - 1})
        verify(ask(job, 1), job, metal, field)
    if agent:
        job = dict(first, name="brief-miss", resource_limits={"packet_bytes": 0})
        verify(ask(dict(job, brief=True), 1), job, metal, "packet_bytes")

    # A rejected first profile must not prevent a sibling or later job from shipping.
    reject = dict(first, name="reject", resource_limits={"triangles": 0, "mesh_parts": 0})
    peer = dict(first, name="peer")
    accept = dict(second, name="accept", resource_limits=coat[0])
    batch = {"direct_glbs": [reject, peer, accept]}
    if agent:
        plan = ask(dict(batch=batch, check=True))["jobs"]
        expected = [j.get("resource_limits") for j in batch["direct_glbs"]]
        assert [j.get("resource_limits") for j in plan] == expected
        assert all(not Path("runs", j["name"]).exists() for j in batch["direct_glbs"])
    compact = {"brief": True} if agent else {}
    mixed = ask(dict(batch=batch, **compact), 1)
    assert mixed["resource_passed"] is False and mixed["gate_passed"] is None
    failed, plain_peer, passed = mixed["jobs"]
    verify(failed, reject, metal, "triangles", "mesh_parts")
    verify(plain_peer, peer, metal)
    verify(passed, accept, coat)

    # Exercise the same live host after both a measured miss and a name conflict.
    ask(reject, 2)
    retry = dict(reject, name="recovered", resource_limits={"packet_bytes": limits["packet_bytes"] + 1})
    other = dict(second, name="ungated")
    recovered = ask(dict(batch=[other, retry], **compact))
    assert recovered["resource_passed"] is True and recovered["gate_passed"] is None
    plain_peer, passed = recovered["jobs"]
    verify(plain_peer, other, coat)
    verify(passed, retry, metal)

    # This pinned multi-material scene exceeds the mobile soft target. A
    # hard limit must measure the geometry that would actually be shipped.
    spheres = dict(name="spheres", direct_glb=True, mobile=True, module_only=True,
                   input=str(surfaces / "MetalRoughSpheresNoTextures.glb"))
    ordinary = ask(spheres)
    measured = control(ordinary)
    assert measured[0]["triangles"] > 6000 and measured[0]["mesh_parts"] > 12
    assert any(issue["code"] == "budget_limited" for issue in ordinary["issues"])
    hard = dict(spheres, name="spheres-gated", resource_limits={"triangles": 6000, "mesh_parts": 12})
    verify(ask(hard, 1), hard, measured, "triangles", "mesh_parts")


def cli(exe, repo):
    def ask(payload, code=0):
        args = [exe]
        for key, value in payload.items():
            if value is False:
                continue
            args.append("--" + key.replace("_", "-"))
            if key == "batch":
                Path("jobs.json").write_text(json.dumps(value), encoding="utf-8")
                args.append("jobs.json")
            elif key == "resource_limits":
                args.append(json.dumps(value))
            elif value is not True:
                args.append(str(value))
        proc = subprocess.run(args, capture_output=True)
        assert proc.returncode == code, (args, proc.returncode, proc.stdout, proc.stderr)
        if code != 2:
            return json.loads(proc.stdout)

    exercise(ask, repo, False)


def agent_checks(request, repo):
    def ask(payload, code=0):
        response = json.loads(request(json.dumps(payload).encode()))
        assert response["exit"] == code, (payload, response)
        if code == 2:
            assert response["error"] and "result" not in response
        else:
            return response["result"]

    exercise(ask, repo, True)


def embedded(bridge, repo):
    lib = ctypes.CDLL(bridge)
    lib.brc_call.argtypes = [ctypes.c_char_p]
    lib.brc_call.restype = ctypes.c_void_p
    lib.brc_free.argtypes = [ctypes.c_void_p]
    lib.brc_free.restype = None

    def request(data):
        ptr = lib.brc_call(data)
        assert ptr
        try:
            return ctypes.string_at(ptr)
        finally:
            lib.brc_free(ptr)

    agent_checks(request, repo)


def worker(exe, repo):
    with subprocess.Popen([exe, "--worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as w:
        def request(data):
            w.stdin.write(data + b"\n")
            w.stdin.flush()
            return w.stdout.readline()

        try:
            agent_checks(request, repo)
        finally:
            w.stdin.close()
    assert w.returncode == 0


def main():
    if sys.argv[1:2] == ["--embedded"]:
        embedded(sys.argv[2], Path(sys.argv[3]))
        return
    exe, bridge = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    repo = Path.cwd()
    pins = json.loads((repo / "assets/surfaces.json").read_bytes())["models"]
    for model in ("CompareMetallic", "CompareClearcoat", "MetalRoughSpheresNoTextures"):
        source = repo / ".local/surfaces" / (model + ".glb")
        assert hashlib.sha256(source.read_bytes()).hexdigest() == pins[model], source
    for run in (cli, worker, embedded):
        with tempfile.TemporaryDirectory(dir=repo / ".local") as temp:
            if run is embedded:
                subprocess.run([sys.executable, Path(__file__).resolve(), "--embedded", bridge, repo],
                               cwd=temp, check=True)
                continue
            os.chdir(temp)
            try:
                run(exe, repo)
            finally:
                os.chdir(repo)
    print("Resource limits passed on CLI, worker and embedded host")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    main()
