"""Check worker inputs, light tracks, budgets, and cross-profile isolation."""

import argparse
import json
import subprocess
import uuid
from pathlib import Path

from runtime_probe import run
from test_scene import verify
from test_worker import ask


def reject(worker, request, reason):
    print(json.dumps(request), file=worker.stdin, flush=True)
    error = json.loads(worker.stdout.readline())
    assert error["exit"] == 2 and reason in error["error"], error


def check(worker, name, check_batch=False):
    tag = "relight-test-" + uuid.uuid4().hex[:8]
    root = run(name + "-R0mobile")
    stage = root / "stage/scene.brcstage"
    request = {"input": str(stage), "mobile": True, "name": tag}
    for i, options in enumerate(
        [
            {"bake_lighting": True},
            {"fit_studio_lighting": True},
            {"budget": 6001},
            {"lods": 2},
            {"atlas_size": 512},
        ]
    ):
        reject(
            worker,
            {**request, **options, "name": tag + f"-conflict{i}"},
            "dynamic lighting" if i < 2 else "mobile requires",
        )
    for i, damage in enumerate(
        ["range", "keys", "kind", "baked", "frame", "duplicate"]
    ):
        source = json.loads(stage.read_bytes())
        lamp = source["lamps"][0]
        if damage == "frame":
            lamp["keys"][0]["frame"] = [0] * 12
        if damage == "duplicate":
            source["lamps"].append(lamp)
        if damage == "range":
            lamp["keys"][0]["range"] = -1
        if damage == "keys":
            lamp["keys"].pop()
        if damage == "kind":
            lamp["kind"] = "LASER"
        if damage == "baked":
            source["issues"].append({"code": "static_combined"})
        # Place intentionally invalid stages in their own evidence directory.
        bad = run(tag + f"-invalid{i}")
        bad.mkdir()
        file = bad / "bad.brcstage"
        file.write_text(json.dumps(source))
        reject(
            worker,
            {**request, "input": str(file), "name": tag + f"-reject{i}"},
            "cannot relight baked" if damage == "baked" else "invalid light",
        )
    result = ask(worker, request)
    _, packet = verify(result)
    assert (
        result["studio_key"]
        == json.loads((root / "manifest.json").read_bytes())["studio_key"]
    )
    assert result["texture_rgba_bytes"] == sum(
        m["size"] ** 2 * 4 for m in packet["maps"].values()
    )
    assert packet["mobile"] and "lighting" not in packet
    rig = {lamp["kind"]: lamp["keys"] for lamp in packet["rig"]}
    assert set(rig) == {"SUN", "POINT", "AREA", "SPOT"}
    a, b = rig["POINT"]
    assert a["frame"] != b["frame"] and a["brightness"] < b["brightness"]
    assert abs(a["color"][1] - 0.601243) < 1e-5
    assert abs(b["brightness"] / a["brightness"] - 65 / 25) < 1e-5
    assert rig["AREA"][0]["size"][0] > rig["AREA"][0]["size"][1]
    assert abs(rig["SPOT"][0]["angle"] - 65) < 1e-4
    plain = ask(worker, {"input": str(stage), "name": tag + "-plain"})
    assert "rig" not in verify(plain)[1]
    assert any(i["code"] == "ignored_lights" for i in plain["issues"])
    if check_batch:
        jobs = [
            {
                "input": str(run(name + "-source") / "rig.blend"),
                "name": tag + "-pair-" + tier,
                "frames": "1:25:24",
                "mobile": tier == "mobile",
                "relightable": True,
            }
            for tier in ("desktop", "mobile")
        ]
        path = run(tag) / "batch.json"
        path.write_text(json.dumps(jobs))
        pair = ask(worker, {"batch": str(path)})
        assert (
            pair["jobs"][0]["batch_extract_ms"] == pair["jobs"][1]["batch_extract_ms"]
        )
        for job, compiled in zip(jobs, pair["jobs"], strict=True):
            folder, _ = verify(compiled)
            assert folder == run(job["name"])
            single = ask(worker, dict(job, name=job["name"] + "-single"))
            assert single["batch_extract_ms"] is None
            assert (
                Path(compiled["game_module"]).read_bytes()
                == Path(single["game_module"]).read_bytes()
            )
        stream = {"batch": str(path), "keep_blender": True}
        reject(worker, {"keep_blender": True}, "requires a worker batch")
        for i in [0, 1, None, 1]:
            if i is None:
                # A failed load must discard this child without losing the worker.
                bad = dict(
                    jobs[0],
                    input=str(run(tag) / "missing.blend"),
                    name=tag + "-missing",
                )
                path.write_text(json.dumps([bad]))
                reject(worker, stream, "Blender batch failed")
                continue
            job = dict(jobs[i], name=tag + "-stream-" + uuid.uuid4().hex[:8])
            path.write_text(json.dumps([job]))
            actual = ask(worker, stream)["jobs"][0]
            verify(actual)
            assert (
                Path(actual["game_module"]).read_bytes()
                == Path(pair["jobs"][i]["game_module"]).read_bytes()
            )
    print(
        "Light tracks, rejected inputs, native profile isolation and mobile replay passed"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("name")
    p.add_argument("--check-batch", action="store_true")
    with subprocess.Popen(
        [str(Path("target/release/brc").resolve()), "--worker"],
        text=True,
        encoding="utf-8",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as w:
        try:
            options = p.parse_args()
            check(w, options.name, options.check_batch)
        finally:
            w.stdin.close()
    assert w.returncode == 0
