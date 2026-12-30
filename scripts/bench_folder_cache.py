"""Time scored, verified folder exports of 500 generated panels and three edits."""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from test_pack import grid
from test_source import encode_glb


def panel(i):
    raw = grid(20)
    size = int.from_bytes(raw[12:16], "little")
    doc = json.loads(raw[20:20 + size])
    color = [(48 + ((i >> shift) & 7) * 28) / 255 for shift in (0, 3, 6)] + [1]
    doc["materials"] = [{"pbrMetallicRoughness": {"baseColorFactor": color}}]
    doc["meshes"][0]["primitives"][0]["material"] = 0
    return encode_glb(doc, raw[28 + size:])


def benchmark(exe, root):
    def run(*args):
        response = subprocess.run([exe, *args, "--json"], cwd=root, stdout=subprocess.PIPE,
                                  check=True, timeout=300)
        return json.loads(response.stdout)["result"]

    folders = [f"batch{i}" for i in range(8)]
    for folder in folders:
        (root / folder).mkdir()
    panels = [root / folders[i // 64] / f"panel-{i}.glb" for i in range(500)]
    for i, path in enumerate(panels):
        path.write_bytes(panel(i))
    # Each batch has its own aggregate budget. Per-model limits remain mobile.
    caps = dict(triangles=51200, parts=64, texture_bytes=8388608, packet_bytes=64000000)
    (root / "caps.json").write_text(json.dumps(caps))

    def build(label, expected):
        outputs = {}
        seconds = calls = hits = misses = 0
        for folder in folders:
            start = time.perf_counter()
            result = run("optimize", folder, "--target", "roblox-mobile", "--brief",
                         "--combined", "caps.json", "--cache-dir", "cache",
                         "--out", f"{label}-{folder}", "--compact-reply")
            seconds += time.perf_counter() - start
            assert result["status"] == "ready" and result["cache"]["invalid"] == 0
            calls += result["fit_calls"]
            hits += result["cache"]["hits"]
            misses += result["cache"]["misses"]
            manifest = result["delivery"]["manifest"]
            assert run("handoff", manifest)["gate_passed"]
            items = json.loads((root / manifest).read_bytes())
            for row in result["assets"]:
                outputs[row["path"]] = items[row["id"]]["sha256"]
        print(json.dumps(dict(build=label, seconds=round(seconds, 3), fit_calls=calls,
                              hits=hits, misses=misses, handoffs=len(folders))), flush=True)
        assert len(outputs) == len(set(outputs.values())) == 500
        assert calls == misses == expected and hits == 500 - expected
        return outputs

    cold = build("cold", 500)
    warm = build("warm", 0)
    assert warm == cold
    edits = [0, 245, 499]
    for i, index in enumerate(edits):
        panels[index].write_bytes(panel(500 + i))
    changed = build("edited", 3)
    assert {p for p in changed if changed[p] != cold[p]} == {panels[i].name for i in edits}


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        benchmark(Path(sys.argv[1]).resolve(), Path(temp))
