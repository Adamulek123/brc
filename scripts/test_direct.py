"""Exercise direct import against pinned GLBs, stage replay and the module-only path."""

import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from score_holdout import generate
from test_scene import verify
from test_worker import ask

MODELS = ("CompareMetallic", "CompareClearcoat", "CompareSheen")


def jobs(prefix, lean=False):
    return [
        {
            "name": f"{prefix}-{model}-{tier}",
            "input": f".local/surfaces/{model}.glb",
            "direct_glb": True,
            "relightable": True,
            "mobile": tier == "mobile",
            "module_only": lean,
        }
        for model in MODELS
        for tier in ("desktop", "mobile")
    ]


def triangle(path, extra=False, index_type=5123):
    """A distant unused vertex must have no effect on the compiled shape."""
    xyz = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
    if extra:
        xyz.append((9999, 10000, 30000))
    count = len(xyz)
    binary = b"".join(struct.pack("<3f", *p) for p in xyz + [(0, 0, 1)] * count)
    binary += struct.pack("<4H", 0, 1, 2, 0)
    scene = {
        "asset": {"version": "2.0"},
        "nodes": [{"mesh": 0}],
        "scenes": [{"nodes": [0]}],
        "meshes": [
            {"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}, "indices": 2}]}
        ],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {
                "buffer": 0,
                "byteOffset": i * 12 * count,
                "byteLength": 12 * count if i < 2 else 6,
            }
            for i in range(3)
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": count,
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [max(p[i] for p in xyz) for i in range(3)],
            },
            {"bufferView": 1, "componentType": 5126, "count": count, "type": "VEC3"},
            {
                "bufferView": 2,
                "componentType": index_type,
                "count": 3,
                "type": "SCALAR",
            },
        ],
    }
    data = json.dumps(scene).encode()
    data += b" " * (-len(data) % 4)
    path.write_bytes(
        struct.pack(
            "<4sIII4s", b"glTF", 2, 28 + len(data) + len(binary), len(data), b"JSON"
        )
        + data
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )


def check_retry():
    req = {
        "input": "asset.glb",
        "name": "pilot",
        "reference": "ref.png",
        "direct_glb": True,
    }
    for code, enabled, expected in [
        (0, True, 0),
        (1, True, 1),
        (2, False, 2),
        (2, True, 1),
    ]:
        stream = io.StringIO(json.dumps({"exit": code}) + '\n{"exit": 1}\n')
        worker = SimpleNamespace(stdin=io.StringIO(), stdout=stream)
        row, retried = generate(worker, req, enabled)
        assert row["exit"] == expected and retried == (code == 2 and enabled)
        sent = [json.loads(s) for s in worker.stdin.getvalue().splitlines()]
        assert sent[0] == req and len(sent) == 1 + retried
        if retried:
            assert sent[1] == {
                "input": "asset.glb",
                "name": "pilot-blender",
                "reference": "ref.png",
            }


def check_pairs(w, path, shape, batch, baseline):
    def submit(requests, code=0):
        path.write_text(json.dumps({"direct_glbs": requests}))
        return ask(w, {"batch": str(path)}, code)

    # Reverse tiers, then mix paths and include a final unpaired full job.
    for prefix, order in (("tiers", (1, 0, 3, 2, 5, 4)), ("odd", (0, 4, 2))):
        requests = [dict(batch[i], name=f"{prefix}-{i}") for i in order]
        response = submit(requests)
        assert not response["shared_evaluation"]
        for i, actual, job in zip(order, response["jobs"], requests, strict=True):
            root, _ = verify(actual)
            assert root.name == job["name"]
            assert actual["studio_key"] == baseline[i]["studio_key"]
            old = Path(baseline[i]["evidence"])
            assert actual["source_sha256"] == baseline[i]["source_sha256"]
            for p in old.rglob("*"):
                if p.is_file() and p.name != "manifest.json":
                    assert (root / p.relative_to(old)).read_bytes() == p.read_bytes()

    def profiles(prefix):
        return [
            {
                "direct_glb": True,
                "input": str(shape),
                "atlas_size": 64,
                "module_only": bool(i),
                "name": f"{prefix}-{i}",
            }
            for i in range(2)
        ]

    # A bad accessor at the same path must fail on the next request.
    first = submit(profiles("shape"))["jobs"]
    assert first[0]["studio_key"] == first[1]["studio_key"]
    triangle(shape, index_type=5122)
    submit(profiles("invalid-pair"), 2)
    triangle(shape)
    after = submit(profiles("shape-restored"))["jobs"]
    for a, b in zip(first, after, strict=True):
        assert a["studio_key"] == b["studio_key"]
        assert a["source_sha256"] != b["source_sha256"]
        assert b["source_sha256"] == hashlib.sha256(shape.read_bytes()).hexdigest()
    bad = profiles("invalid-profile")
    bad[1]["frames"] = "1:2"
    submit(bad, 2)
    assert not any((Path("runs") / job["name"]).exists() for job in bad)
    # A missing second input cannot publish later pairs or poison the worker.
    prefix = profiles("earlier")
    missing = [dict(job, input="absent.glb") for job in profiles("missing")]
    tail = profiles("tail")
    submit(prefix + missing + tail, 2)
    assert all((Path("runs") / j["name"] / "Scene.rbxmx").is_file() for j in prefix)
    assert not any((Path("runs") / j["name"]).exists() for j in missing + tail)
    submit(profiles("retry") + prefix, 2)
    # A bad current reference outranks the failed next decode, even when
    # the module-only profile is already done and has begun looking ahead.
    current = list(reversed(profiles("precedence")))
    current[1]["reference"] = "runs/shape-0/model/ColorMap.png"
    path.write_text(json.dumps({"direct_glbs": current + missing}))
    print(json.dumps({"batch": str(path)}), file=w.stdin, flush=True)
    response = json.loads(w.stdout.readline())
    assert response["exit"] == 2 and "resolution mismatch" in response["error"], (
        response
    )
    result = submit(tail)
    assert [r["studio_key"] for r in result["jobs"]] == [r["studio_key"] for r in after]


def check_runs(w, path, shape):
    # Seventeen used materials need a 5x5 grid, too dense for a 32px atlas.
    triangle(shape)
    raw = shape.read_bytes()
    end = 20 + struct.unpack_from("<I", raw, 12)[0]
    scene = json.loads(raw[20:end])
    scene["materials"] = [
        {"pbrMetallicRoughness": {"baseColorFactor": [i / 16, 0, 0, 1]}}
        for i in range(17)
    ]
    mesh = scene["meshes"][0]
    primitive = mesh["primitives"][0]
    mesh["primitives"] = [dict(primitive, material=i) for i in range(17)]
    data = json.dumps(scene).encode()
    data += b" " * (-len(data) % 4)
    header = struct.pack("<II", 20 + len(data) + len(raw) - end, len(data))
    shape.write_bytes(raw[:8] + header + b"JSON" + data + raw[end:])

    base = dict(input=str(shape), direct_glb=True)

    def profiles(prefix, sizes):
        return [
            dict(base, name=f"{prefix}-{i}", atlas_size=size)
            for i, size in enumerate(sizes)
        ]

    def fails(current, tail, message):
        dirs = [Path("runs") / job["name"] for job in tail]
        before = [d.exists() for d in dirs]
        path.write_text(json.dumps({"direct_glbs": current + tail}))
        print(json.dumps({"batch": str(path)}), file=w.stdin, flush=True)
        response = json.loads(w.stdout.readline())
        assert response["exit"] == 2 and message in response["error"], response
        assert [d.exists() for d in dirs] == before
        for job in current:
            if "reference" not in job:
                assert (Path("runs") / job["name"] / "manifest.json").is_file()

    tail = profiles("small", [64, 32])
    first = profiles("first", [64, 64])
    fails(first, tail, "increase atlas size")
    occupied = [tail[0], dict(tail[1], name=first[0]["name"])]
    fails(profiles("second", [64, 64]), occupied, "use a fresh run name")

    current = profiles("mismatch", [64, 64])
    current[0]["module_only"] = True
    current[1]["reference"] = "runs/first-0/model/ColorMap.png"
    fails(current, tail, "resolution mismatch")

    requests = profiles("run", [64, 64, 128, 128, 64])
    digest = hashlib.sha256(shape.read_bytes()).hexdigest()
    path.write_text(json.dumps({"direct_glbs": requests}))
    rows = ask(w, {"batch": str(path)})["jobs"]
    for job, row in zip(requests, rows, strict=True):
        root, packet = verify(row)
        assert root.name == job["name"]
        assert packet["maps"]["ColorMap"]["size"] == job["atlas_size"]
        assert row["source_sha256"] == digest

    # A trailing odd job still reserves its own directory before painting.
    odd = profiles("odd-small", [64, 64, 32])
    submit = {"batch": {"direct_glbs": odd}}
    ask(w, submit, 2)
    assert (Path("runs") / odd[-1]["name"]).is_dir()
    assert not (Path("runs") / odd[-1]["name"] / "manifest.json").exists()

    # Nothing survives this request. A new source at the same path must
    # produce new manifests even for the shared pair and the last job.
    triangle(shape)
    changed = profiles("changed", [64, 64, 64])
    actual = ask(w, {"batch": {"direct_glbs": changed}})["jobs"]
    revised = hashlib.sha256(shape.read_bytes()).hexdigest()
    assert revised != digest and all(r["source_sha256"] == revised for r in actual)
    assert all(r["studio_key"] != rows[0]["studio_key"] for r in actual)


def check(w, path):
    check_retry()
    shape = path.with_suffix(".glb")
    req = {"input": str(shape), "direct_glb": True, "atlas_size": 32}
    triangle(shape, index_type=5122)
    ask(w, dict(req, name="invalid-index"), 2)
    triangle(shape)
    control = ask(w, dict(req, name="triangle"))
    triangle(shape, extra=True)
    reply = ask(w, dict(req, name="unused"))
    assert reply["studio_key"] == control["studio_key"]
    pins = json.loads(Path("assets/surfaces.json").read_bytes())["models"]
    batch = jobs("full")
    for job in batch:
        f = Path(job["input"])
        assert hashlib.sha256(f.read_bytes()).hexdigest() == pins[f.stem]
    path.write_text(json.dumps(batch))
    for bad in [{"name": "bad"}, {"module_only": True}, {"all": True}]:
        ask(w, dict(batch=str(path), **bad), 2)
    result = ask(w, {"batch": str(path)})
    assert len(result["jobs"]) == 6
    check_pairs(w, path, shape, batch, result["jobs"])
    check_runs(w, path, shape)
    for full, req in zip(result["jobs"], jobs("lean", True), strict=True):
        folder, _packet = verify(full)
        assert full["direct_glb"] and not full["module_only"]
        lean = ask(w, req)
        assert lean["module_only"] and lean["studio_key"] == full["studio_key"]
        assert {file.name for file in Path(lean["evidence"]).iterdir()} == {
            "Scene.rbxmx",
            "manifest.json",
        }
        expected = Path(full["game_module"]).read_bytes()
        assert Path(lean["game_module"]).read_bytes() == expected
        replay = ask(
            w,
            dict(
                req,
                direct_glb=False,
                name="replay-" + req["name"],
                input=str(folder / "stage/scene.brcstage"),
            ),
        )
        assert Path(replay["game_module"]).read_bytes() == expected
    for invalid in [
        [],
        [batch[0], dict(batch[0], name=batch[0]["name"].upper())],
        [dict(batch[0], direct_glb=False)],
        [
            dict(batch[0], name="parallel-sibling"),
            dict(batch[1], name="missing", input="missing.glb"),
        ],
    ]:
        path.write_text(json.dumps(invalid))
        ask(w, {"batch": str(path)}, 2)
    for i, bad in enumerate(
        [
            {"input": str(path)},
            {"frames": "1:5"},
            {"bake_lighting": True},
            {"reference": "ref.png", "module_only": True},
            {"native_materials_only": True},
        ]
    ):
        ask(w, dict(dict(batch[2], name=f"bad-{i}"), **bad), 2)
    reply = ask(w, dict(batch[0], name="recovered"))
    assert reply["direct_glb"]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for direct checks")
    with tempfile.TemporaryDirectory(dir=Path(".local").resolve()) as temp:
        root = Path(temp)
        # Keep the release binary in the repo and redirect only generated output.

        exe = Path(sys.argv[1]).resolve()
        source = Path(".local/surfaces").resolve()
        catalog = Path("assets/surfaces.json").resolve()

        (root / ".local/surfaces").mkdir(parents=True)
        (root / "assets").mkdir()
        shutil.copy(catalog, root / "assets")
        for model in MODELS:
            shutil.copy(source / (model + ".glb"), root / ".local/surfaces")
        os.chdir(root)
        try:
            with subprocess.Popen(
                [exe, "--worker"],
                text=True,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            ) as w:
                try:
                    check(w, root / "batch.json")
                finally:
                    w.stdin.close()
            assert w.returncode == 0
        finally:
            os.chdir(root.parent.parent)
    print(
        "Six direct modules, packet parity, replay, batch isolation and worker recovery passed"
    )
