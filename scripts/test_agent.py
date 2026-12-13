"""Check both agent transports against real file and inline batches."""
import ctypes
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

from test_direct import triangle


def check_packet_spill(ask, job):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    width = 800
    header = struct.pack(">IIBBBBB", width, width, 8, 2, 0, 0, 0)
    pixels = (b"\x00" + bytes([17, 81, 234]) * width) * width
    Path("oversize.png").write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                                     + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))
    row = ask(dict(job, name="spill", albedo="oversize.png"))
    root = Path(row["evidence"])
    packet = (root / "model/1.json").read_bytes()
    assert len(packet) > 3 * 1024 * 1024
    assert hashlib.sha256(packet).hexdigest() == row["packet_sha256"]
    xml = ET.parse(root / "Benchmark.rbxlx")
    chunks = [node.text for node in xml.findall(".//Item[@class='StringValue']/Properties/string[@name='Value']")]
    assert "".join(chunks).encode() == packet


def snapshots(ask):
    fixtures = Path(__file__).resolve().parents[1] / "fixtures"
    first = dict(name="cloth", input=str(fixtures / "dropped/1.json"))
    second = dict(name="shoe", input=str(fixtures / "sneaker/1.json"),
                  albedo=str(fixtures / "sneaker/albedo.png"))
    third = dict(first, name="later", input=str(fixtures / "dropped/8.json"))
    batch = [first, second, third]
    before = set(Path("runs").iterdir())
    large = [dict(first, name=f"pose{i}") for i in range(64)]
    assert len(ask({"batch": large, "check": True})["jobs"]) == 64
    for invalid in [
        {"batch": batch, "keep_blender": True},
        {"batch": [first, dict(second, atlas_size=64)]},
        {"batch": [first, dict(second, name="CLOTH")]},
        {"batch": [first, dict(second, input="shape.glb", direct_glb=True)]},
        {"batch": [first, dict(second, albedo="missing.png")], "check": True},
        {"batch": {"profiles": [first, third]}},
        {"batch": {"direct_glbs": batch}},
        {"batch": [first, dict(second, check=True)]},
    ]:
        ask(invalid, 2)
    plan = ask({"batch": batch, "check": True})
    assert not plan["shared_evaluation"]
    assert [r["route"] for r in plan["jobs"]] == ["evaluated_json"] * 3
    assert set(Path("runs").iterdir()) == before
    result = ask({"batch": batch, "brief": True})
    assert result["gate_passed"] is None and not result["shared_evaluation"]
    for row, job in zip(result["jobs"], batch, strict=True):
        folder = Path(row["evidence"])
        assert folder.name == job["name"] and row["scored"] is False
        full = ask(dict(job, name="solo-" + job["name"]))
        assert full["studio_key"] == row["studio_key"]
        for file in ("Benchmark.rbxlx", "model/1.png", "model/1.json"):
            assert (folder / file).read_bytes() == (Path(full["evidence"]) / file).read_bytes()
    missing = [dict(first, name=f"miss{i}", input=f"absent{i}.json") for i in range(2)]
    error = ask({"batch": missing + [dict(third, name="unstarted")]}, 2)
    assert "job 0" in error["error"] and "absent0.json" in error["error"]
    # Invalid source contents also stop the batch before later names are claimed.
    for job in missing:
        Path(job["input"]).write_text("{}")
    error = ask({"batch": missing + [dict(third, name="unstarted")]}, 2)
    assert "job 0" in error["error"] and "absent0.json" in error["error"]
    ask({"batch": [missing[0], dict(second, name="peer")]}, 2)
    assert not Path("runs/peer").exists()
    error = ask({"batch": [dict(first, name="left"), missing[1], dict(third, name="unstarted")]}, 2)
    assert "job 1" in error["error"] and "absent1.json" in error["error"]
    assert Path("runs/left/manifest.json").is_file()
    assert not Path("runs/unstarted").exists()
    Path("poses.json").write_text(json.dumps([dict(first, name="recovery")]))
    recovered = ask({"batch": "poses.json"})
    assert recovered["jobs"][0]["studio_key"] == result["jobs"][0]["studio_key"]
    check_packet_spill(ask, second)


def exercise(request, embedded):
    def ask(payload, exit_code=0):
        response = json.loads(request(json.dumps(payload).encode()))
        assert response["exit"] == exit_code, response
        return response.get("result") if not exit_code else response

    caps = ask({"capabilities": True})
    assert caps["protocol"] == 1 and caps["benchmark_suites"] != embedded
    assert caps["scores_only"] != embedded
    assert caps["focus"] != embedded
    if embedded:
        ask({"focus": ["burst/6"]}, 2)
        ask({"scores_only": True, "all": True}, 2)
    assert caps["keep_blender"] != embedded and "object" in caps["batch"]
    triangle(Path("shape.glb"))
    a = dict(name="first", input="shape.glb", direct_glb=True, atlas_size=64)
    b = dict(a, name="second", mobile=True, module_only=True)
    for payload in [
        {"batch": [a, dict(b, lods=3)]},
        {"batch": [a, dict(b, brief=True)]},
        {"batch": [a, dict(b, check=True)]},
        {"batch": [a, dict(b, batch=[a])]},
        {"batch": [a, dict(b, name="FIRST")]},
        {"batch": [a, dict(b, input="absent.glb")], "check": True},
        {"batch": [a], "check": True, "brief": True},
        {"input": "shape.glb", "direct_glb": True, "reference": "absent.png", "check": True},
        {"input": "missing.brcstage", "frames": "1:2"},
        {"input": "missing.blend", "frames": "2:1"},
        {"capabilities": True, "input": "shape.glb"},
        {"check": True},
    ]:
        ask(payload, 2)
    duplicate = b'{"batch":[{"input":"shape.glb","input":"shape.glb","name":"valid","direct_glb":true}]}'
    error = json.loads(request(duplicate))
    assert error["exit"] == 2 and "duplicate field" in error["error"]
    for batch in ([{}] * 65, {"direct_glbs": [{}] * 65}):
        assert "1..64" in ask({"batch": batch}, 2)["error"]
    with Path("large.blend").open("wb") as file:
        file.truncate(64 * 1024 * 1024 + 1)
    large = dict(input="large.blend", direct_blend=True, check=True)
    assert "64 MiB" in ask(large, 2)["error"]
    batch = {"direct_glbs": [a, b]}
    plan = ask({"batch": batch, "check": True})
    assert [row["route"] for row in plan["jobs"]] == ["direct_glb"] * 2
    assert [row["budget"] for row in plan["jobs"]] == [18000, 6000]
    assert not Path("runs").exists()
    full = ask({"batch": batch})
    assert len(full["jobs"]) == 2
    before = set(Path("runs").iterdir())
    ask({"batch": [dict(a, name="unused"), b], "check": True}, 2)
    assert set(Path("runs").iterdir()) == before
    for kind in ("file", "inline"):
        jobs = [dict(job, name=kind + job["name"]) for job in (a, b)]
        if kind == "file":
            Path("jobs.json").write_text(json.dumps(jobs))
        short = ask({"batch": "jobs.json" if kind == "file" else jobs, "brief": True})
        assert short["gate_passed"] is None
        for row, original in zip(short["jobs"], full["jobs"], strict=True):
            folder = Path(row["evidence"])
            manifest = json.loads((folder / "manifest.json").read_bytes())
            assert row["studio_key"] == original["studio_key"] == manifest["studio_key"]
            assert row["gate_passed"] is None and "issues" not in row
            assert "source_sha256" in manifest and "issues" in manifest
            assert Path(row["game_module"]).read_bytes() == Path(original["game_module"]).read_bytes()
    reference = Path(__file__).resolve().parents[1] / "fixtures/dropped/1.png"
    scored = dict(a, name="mismatch", reference=str(reference))
    assert ask(dict(scored, check=True))["jobs"][0]["reference"]
    failed = ask(dict(scored, brief=True), 1)["result"]
    assert failed["gate_passed"] is False
    actual = json.loads((Path(failed["evidence"]) / "manifest.json").read_bytes())
    assert failed["comparison"]["metrics"] == actual["comparison"]["metrics"]
    assert failed["comparison"]["regions"] == actual["comparison"]["regions"][:1]
    assert "evaluated_json" in caps["batch_inputs"]
    snapshots(ask)
    assert ask({"capabilities": True}) == caps


def main():
    if len(sys.argv) == 2:
        lib = ctypes.CDLL(sys.argv[1])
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

        exercise(request, True)
        return
    exe, bridge = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    for embedded in (False, True):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            if embedded:
                subprocess.run([sys.executable, Path(__file__).resolve(), bridge], cwd=temp, check=True)
                continue
            with subprocess.Popen([exe, "--worker"], cwd=temp, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as w:
                def request(data):
                    w.stdin.write(data + b"\n")
                    w.stdin.flush()
                    return w.stdout.readline()

                import os
                original = Path.cwd()
                try:
                    os.chdir(temp)
                    exercise(request, False)
                finally:
                    os.chdir(original)
                    w.stdin.close()
            assert w.returncode == 0
            caps = subprocess.check_output([exe, "--capabilities"], cwd=temp)
            assert json.loads(caps)["protocol"] == 1
            jobs = Path(temp, "jobs.json")
            jobs.write_text(json.dumps([dict(name="cli", input="shape.glb", direct_glb=True)]))
            subprocess.run([exe, "--batch", jobs], cwd=temp, check=True, stdout=subprocess.PIPE)
            assert Path(temp, "runs/cli/manifest.json").exists()
            pose = Path(__file__).resolve().parents[1] / "fixtures/dropped/1.json"
            jobs.write_text(json.dumps([dict(name="cli-pose", input=str(pose))]))
            reply = json.loads(subprocess.check_output([exe, "--batch", jobs], cwd=temp))
            assert reply["jobs"][0]["scored"] is False
            assert Path(temp, "runs/cli-pose/Benchmark.rbxlx").is_file()


if __name__ == "__main__":
    main()
