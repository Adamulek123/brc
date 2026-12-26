"""Check worker inputs, light tracks, budgets, and cross-profile isolation."""

import argparse
import json
import shutil
import uuid
from contextlib import chdir
from pathlib import Path

from runtime_probe import run
from test_direct import triangle
from test_scene import verify
from test_worker import ask, text_worker


def reject(worker, request, reason):
    ask(worker, request, 2, error=reason)


def check_mixed(worker, path, jobs, independent, tag):
    source = run(tag) / "triangle.glb"
    triangle(source)
    request = {"batch": str(path), "keep_blender": True}
    profiles = [dict(job, name=job["name"] + "-mix") for job in jobs]
    native = [
        {
            "name": f"{tag}-direct-{i}",
            "input": str(source),
            "direct_glb": True,
            "atlas_size": side,
        }
        for i, side in enumerate((64, 128, 32))
    ]

    def write(left, right):
        path.write_text(json.dumps({"profiles": left, "direct_glbs": right}))

    for fields, reason in [
        ({"name": profiles[1]["name"].upper()}, "uniquely named"),
        ({"direct_glb": False}, "direct GLBs"),
        ({"frames": "1:2"}, "static GLB"),
        ({"clip": "other"}, "static GLB"),
        ({"budget": 0}, "invalid atlas"),
    ]:
        write(profiles, [*native[:2], dict(native[2], **fields)])
        reject(worker, request, reason)
    write(profiles, native * 21)
    reject(worker, request, "1..64")
    write([dict(profiles[0], lods=0), profiles[1]], native)
    reject(worker, request, "invalid atlas")
    assert not any(run(j["name"]).exists() for j in profiles + native)

    # A failed import must drain both branches before the next request.
    failed = [dict(job, name=job["name"] + "-failed") for job in profiles]
    missing = dict(native[0], name=tag + "-failed", input=str(run(tag) / "missing.glb"))
    write(failed, [missing])
    ask(worker, request, 2)
    for job in failed:
        assert (run(job["name"]) / "stage/scene.brcstage").is_file()
    absent = str(run(tag) / "missing.blend")
    failed = [dict(job, name=job["name"] + "-absent", input=absent) for job in profiles]
    sibling = dict(native[0], name=tag + "-sibling")
    write(failed, [sibling])
    reject(worker, request, "Blender batch failed")
    assert (run(sibling["name"]) / "Scene.rbxmx").is_file()
    write(profiles, native)
    response = ask(worker, request)
    assert response["shared_evaluation"]
    expected = independent + [
        ask(worker, dict(j, name=j["name"] + "-solo")) for j in native
    ]
    for job, actual, single in zip(
        profiles + native, response["jobs"], expected, strict=True
    ):
        root, _ = verify(actual)
        assert root == run(job["name"])
        assert actual["studio_key"] == single["studio_key"]
        assert (
            Path(actual["game_module"]).read_bytes()
            == Path(single["game_module"]).read_bytes()
        )


def check_profiles(worker, path, jobs, independent, tag):
    """Compare fresh, reversed profiles with independent stages and modules."""
    request = {"batch": str(path), "keep_blender": True}
    source = run(tag) / "profiles.blend"
    shutil.copyfile(jobs[0]["input"], source)
    profiles = [
        dict(job, name=job["name"] + "-shared", input=str(source))
        for job in reversed(jobs)
    ]
    for fields in ({"frames": "1:2"}, {"clip": "other"}, {"input": "other.blend"}):
        wrong = [profiles[0], dict(profiles[1], **fields)]
        path.write_text(json.dumps({"profiles": wrong}))
        reject(worker, request, "identical input")
    too_many = [dict(profiles[0], name=f"{tag}-extra-{i}") for i in range(9)]
    direct = [dict(job, input="example.glb", direct_glb=True) for job in profiles]
    for rejected in (profiles[:1], too_many, direct):
        path.write_text(json.dumps({"profiles": rejected}))
        reject(worker, request, "2..8 Blender jobs")
    path.write_text(json.dumps([dict(profiles[0], invalid_field=True)]))
    reject(worker, request, "invalid_field")
    assert not any(run(job["name"]).exists() for job in profiles)
    path.write_text(json.dumps({"profiles": profiles}))
    response = ask(worker, request)
    assert response["shared_evaluation"]
    for job, actual, expected in zip(
        profiles, response["jobs"], reversed(independent), strict=True
    ):
        folder, _ = verify(actual)
        assert folder == run(job["name"])
        baseline = Path(expected["evidence"])
        for file in baseline.rglob("*"):
            if file.is_file() and file.name not in (
                "batch.json",
                "manifest.json",
                "blender.log",
            ):
                assert (
                    folder / file.relative_to(baseline)
                ).read_bytes() == file.read_bytes()

    # The path is identical but the source is gone. The worker must
    # reopen it, report the failure, then recover with a healthy child.
    source.unlink()
    missing = [dict(job, name=job["name"] + "-missing") for job in profiles]
    path.write_text(json.dumps({"profiles": missing}))
    reject(worker, request, "Blender batch failed")
    shutil.copyfile(jobs[0]["input"], source)
    small = [
        dict(
            job,
            name=job["name"] + "-small",
            frames="1:1",
            atlas_size=64,
            module_only=True,
        )
        for job in profiles
    ]
    path.write_text(json.dumps({"profiles": small}))
    for actual, job in zip(ask(worker, request)["jobs"], small, strict=True):
        folder = run(job["name"])
        stage = json.loads((folder / "stage/scene.brcstage").read_bytes())
        assert stage["times"] == [1] and stage["size"] == 64
        assert actual["module_only"] and Path(actual["game_module"]).is_file()
        assert not (folder / "Benchmark.rbxlx").exists()


def check(worker, tag, root, rig_path):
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
    assert len(packet["rig"]) == 4
    rig = {lamp["kind"]: lamp["keys"] for lamp in packet["rig"]}
    assert set(rig) == {"SUN", "POINT", "AREA", "SPOT"}
    a, b = rig["POINT"]
    assert a["frame"] != b["frame"] and a["brightness"] < b["brightness"]
    assert abs(a["color"][1] - 0.601243) < 1e-5
    assert abs(b["brightness"] / a["brightness"] - 65 / 25) < 1e-5
    assert rig["AREA"][0]["size"][0] > rig["AREA"][0]["size"][1]
    assert abs(rig["SPOT"][0]["angle"] - 65) < 1e-4
    plain = ask(worker, {"input": str(stage), "name": tag + "-plain"})
    _, plain_packet = verify(plain)
    assert "rig" not in plain_packet
    assert any(i["code"] == "ignored_lights" for i in plain["issues"])
    if rig_path is not None:
        jobs = [
            {
                "input": str(rig_path),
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
        assert not pair["shared_evaluation"]
        durations = [job["batch_extract_ms"] for job in pair["jobs"]]
        assert all(type(ms) is int and ms >= 0 for ms in durations)
        assert durations[0] == durations[1]
        for job, compiled in zip(jobs, pair["jobs"], strict=True):
            folder, _ = verify(compiled)
            assert folder == run(job["name"])
            single = ask(worker, dict(job, name=job["name"] + "-single"))
            assert single["batch_extract_ms"] is None
            assert (
                Path(compiled["game_module"]).read_bytes()
                == Path(single["game_module"]).read_bytes()
            )
        check_profiles(worker, path, jobs, pair["jobs"], tag)
        check_mixed(worker, path, jobs, pair["jobs"], tag)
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


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser()
    p.add_argument("name")
    p.add_argument("--check-batch", action="store_true")
    options = p.parse_args()
    binary = Path("target/release/brc").resolve()
    root = run(options.name + "-R0mobile").resolve(strict=True)
    rig_path = None
    if options.check_batch:
        rig_path = (run(options.name + "-source") / "rig.blend").resolve(strict=True)
    tag = "relight-test-" + uuid.uuid4().hex[:8]
    work = run(tag)
    work.mkdir()
    (work / "runs").mkdir()
    with chdir(work), text_worker(binary) as w:
        check(w, tag, root, rig_path)
    print("Light tracks, rejected inputs and mobile replay passed")
    if options.check_batch:
        print("Native profile isolation passed")
