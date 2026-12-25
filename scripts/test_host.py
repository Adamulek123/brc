"""Verify the optional in-process bridge, error recovery and fresh output bytes."""
import ctypes
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def check(binary, bridge, root):
    lib = ctypes.CDLL(str(bridge))
    lib.brc_call.argtypes = [ctypes.c_char_p]
    lib.brc_call.restype = ctypes.c_void_p
    lib.brc_free.argtypes = [ctypes.c_void_p]
    lib.brc_free.restype = None

    def request(job, expected=0):
        response = lib.brc_call(json.dumps(job).encode())
        assert response
        try:
            row = json.loads(ctypes.string_at(response))
        finally:
            lib.brc_free(response)
        assert row["exit"] == expected, row
        return row.get("result")

    for invalid in (None, b"\xff"):
        response = lib.brc_call(invalid)
        assert not response
    lib.brc_free(None)
    request({"unknown": 42}, 2)
    request({"all": True}, 2)
    request({"keep_blender": True, "batch": "invalid"}, 2)
    listing = request({"list": True})
    assert listing["cases"]
    source = root / "fixtures/sneaker/1.json"
    job = {"input": str(source), "albedo": str(source.with_name("albedo.png"))}
    result = subprocess.run(
        [binary, "--worker"], input=json.dumps(dict(job, name="base")) + "\n",
        text=True, capture_output=True, check=True,
    )
    expected = json.loads(result.stdout)["result"]
    first = request(dict(job, name="one"))
    request(dict(job, name="one"), 2)
    second = request(dict(job, name="two"))
    for row in (first, second):
        assert row["studio_key"] == expected["studio_key"]
        folder = Path(row["evidence"])
        for name in ("model/1.png", "model/1.json", "Benchmark.rbxlx"):
            assert (folder / name).read_bytes() == (Path(expected["evidence"]) / name).read_bytes()
    assert not Path(".local/preview").exists()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for host checks")
    if len(sys.argv) == 4:
        check(*map(Path, sys.argv[1:]))
    else:
        root = Path.cwd()
        binary, bridge = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            (Path(tmp) / "cases.json").write_bytes((root / "cases.json").read_bytes())
            subprocess.run(
                [sys.executable, Path(__file__).resolve(), binary, bridge, root],
                cwd=tmp, check=True,
            )
