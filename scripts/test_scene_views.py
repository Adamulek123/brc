"""Check scene verdicts against full exports with Pillow, without starting Blender.

Run from the checkout with Python 3.11+, the release CLI and the embedded library.
Optionally supply a third argument, rig.blend from blender/relight_probe.py, for
mixed direct Blender, GLB and stage batches.
"""
import ctypes
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
from contextlib import chdir
from functools import cache
from pathlib import Path

from PIL import Image, ImageChops


def cli(exe, *args, code=0):
    p = subprocess.run([exe, *args], capture_output=True)
    assert p.returncode == code, (args, p.returncode, p.stdout, p.stderr)
    if code != 2:
        return json.loads(p.stdout)
    assert p.stderr and not p.stdout, (p.stdout, p.stderr)


def animated_stage(folder):
    # Frame 17 is the second sampled pose, so its preview stem is "2".
    stage = json.loads((folder / "scene.brcstage").read_bytes())
    stage.update(times=[1, 17], particles=[[], []])
    center = stage["center"][0]
    for obj in stage["objects"]:
        (index, sample), = obj["samples"]
        assert sample == 0
        data = bytearray((folder / f"{index}-0.bin").read_bytes())
        for offset in range(0, len(data), 24):
            x, = struct.unpack_from("<f", data, offset)
            struct.pack_into("<f", data, offset, center + (x - center) * 0.6)
        (folder / f"{index}-1.bin").write_bytes(data)
        obj["samples"].append([index, 1])
    path = folder / "moving.brcstage"
    path.write_text(json.dumps(stage), encoding="utf-8")
    return str(path)


@cache
def expected(preview, reference):
    with Image.open(preview) as image, Image.open(reference) as ref:
        assert image.size == ref.size == (256, 256) and image.mode == "RGB"
        rgb = image.tobytes()
        target = ref.convert("RGB").tobytes()
    common = union = delta = 0
    for a, b in zip(struct.iter_unpack("3B", rgb), struct.iter_unpack("3B", target), strict=True):
        x, y = max(a) >= 48, max(b) >= 48
        if x or y:
            union += 1
            common += x and y
            delta += sum(abs(u - v) for u, v in zip(a, b))
    return hashlib.sha256(rgb).hexdigest(), common / union, delta / (765 * union)


def check_row(row, job, models):
    assert row["verdict_only"] is True and row["views"].keys() == job["scene_views"].keys(), row
    assert not {"evidence", "game_module", "studio_key", "preview", "packet_sha256"} & row.keys()
    if "name" in job:
        assert row["name"] == job["name"]
    passed = True
    for stem, reference in job["scene_views"].items():
        actual = row["views"][stem]
        digest, iou, color = expected(models[job["input"]] / f"{stem}.png", reference)
        assert actual["rgb_sha256"] == digest, (stem, actual, digest)
        assert actual["metrics"]["iou"] == iou and actual["metrics"]["color"] == color, (
            stem, actual, iou, color)
        assert actual["passed"] is (iou >= 0.95 and color <= 0.06), actual
        passed &= actual["passed"]
    assert row["gate_passed"] is passed, row


def check_batch(result, jobs, models, completed=None):
    count = len(jobs) if completed is None else completed
    assert result["selected"] == len(jobs) and result["completed"] == count, result
    assert result["verdict_only"] is True
    first = None
    for i, (row, job) in enumerate(zip(result["jobs"], jobs[:count], strict=True)):
        check_row(row, job, models)
        if first is None and not row["gate_passed"]:
            first = i
    assert result["first_failure"] == first and result["gate_passed"] is (first is None)


def fixtures(exe, source, blend):
    models = {}

    def export(job, *stems):
        args = []
        for key, value in job.items():
            args.append("--" + key.replace("_", "-"))
            if value is not True:
                args.append(str(value))
        root = Path(cli(exe, *args)["evidence"]).resolve()
        models[job["input"]] = root / "model"
        return dict(job, scene_views={s: str(root / "model" / f"{s}.png") for s in stems})

    metal = export(dict(input=str(source), name="metal", direct_glb=True, atlas_size=128, lods=3),
                   "lod2", "1", "unlit", "lod1")
    model = models[metal["input"]]
    stage = animated_stage(model.parent / "stage")
    moving = export(dict(input=stage, name="moving", lods=2), "2", "lod1", "1", "unlit")
    assert expected(models[stage] / "2.png", moving["scene_views"]["1"])[1] < 0.95
    jobs = [metal, moving]
    if blend:
        jobs.insert(1, export(dict(input=str(blend), name="rig", direct_blend=True,
                                   relightable=True, frames="1:25:24"), "2", "unlit"))

    shifted = Path("shifted reference.png").resolve()
    with Image.open(model / "unlit.png") as original:
        ImageChops.offset(original, 37, 19).save(shifted)
    legacy = cli(exe, "--input", source, "--direct-glb", "--atlas-size", "128",
                 "--reference", shifted, "--name", "legacy", code=1)["comparison"]
    assert legacy["passed"] is False
    Image.new("RGB", (256, 256)).save("blank.png")
    Image.new("RGBA", (256, 256), (255, 0, 0, 127)).save("transparent.png")
    Image.new("RGB", (255, 256), "red").save("small.png")
    # Keep the foreground mask exact and force an error in the color gate alone.
    with Image.open(model / "lod1.png") as original:
        pixels = bytearray(original.tobytes())
        for i in range(0, len(pixels), 3):
            if max(pixels[i:i + 3]) >= 48:
                pixels[i:i + 3] = b"\xff\x00\x00" if pixels[i] < 128 else b"\x00\xff\xff"
        Image.frombytes("RGB", original.size, bytes(pixels)).save("recolored.png")
    bad = dict(metal, name="miss", scene_views=dict(metal["scene_views"], unlit=str(shifted)))
    # A lit-only miss must fail the whole job even though unlit still passes.
    lit = dict(moving, name="lit", scene_views={"2": moving["scene_views"]["1"],
                                               "unlit": moving["scene_views"]["unlit"]})
    return jobs, bad, lit, legacy, models


def duplicate_views(path):
    # The second spelling decodes to the same stem. Both paths are valid.
    return '{"1":%s,"\\u0031":%s}' % (json.dumps(path), json.dumps(path))


def exercise(request, jobs, bad, lit, legacy, models):
    def ask(payload, code=0):
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        reply = json.loads(request(raw.encode()))
        assert reply["exit"] == code, (payload, reply)
        if code == 2:
            assert reply["error"] and "result" not in reply
            return reply
        return reply["result"]

    metal, moving = jobs[0], jobs[-1]
    single = dict(metal, verdict_only=True)
    batch = dict(batch=jobs, verdict_only=True)
    ref = metal["scene_views"]["1"]
    caps = ask({"capabilities": True})["scene_views"]
    assert caps["verdict_only"] and caps["fail_fast"] and caps["recover"]
    plans = ask(dict(batch, check=True))["jobs"]
    for plan, job in zip(plans, jobs, strict=True):
        assert plan["scene_views"] == job["scene_views"] and "evidence" not in plan
    null_views = ask(dict(metal, scene_views=None), 2)
    assert "null" in null_views["error"]
    for payload in [
        metal, dict(single, module_only=True), dict(single, reference=ref),
        dict(single, preview_only=True), dict(single, fail_fast=True),
        dict(single, recover=True), dict(single, name="../escape"),
        dict(single, snapshot_samples=4), dict(single, direct_glb=False),
        dict(single, lods=1, scene_views={"lod1": ref}),
        dict(moving, verdict_only=True, scene_views={"17": ref}),
        dict(batch, scene_views={"1": ref}), dict(batch, reference=ref),
        dict(batch, batch=[single]), dict(batch, batch=[metal, dict(moving, module_only=True)]),
        dict(batch, batch=[metal, dict(moving, name="METAL")]),
        dict(batch, batch=[metal, dict(moving, reference=ref)]),
        dict(batch, batch=[metal, dict(input=moving["input"], name="missing")]),
        dict(batch, batch={"direct_glbs": [metal]}), dict(batch, check=True, fail_fast=True),
    ]:
        ask(payload, 2)
    for views in [{}, [], "1", {"1": 1}, {"1": ""}, {"1": "missing.png"},
                  {"1": "../small.png"}, {"1": "../blank.png"}, {"1": "../transparent.png"}]:
        ask(dict(single, scene_views=views), 2)
    for key in ("0", "01", "+1", "1.png", "2", "UNLIT", "lod0", "lod01", "lod3", "ColorMap"):
        ask(dict(single, scene_views={"unlit": ref, key: ref}), 2)
    for payload in [single, dict(batch, batch=[metal])]:
        raw = json.dumps(payload).replace(json.dumps(metal["scene_views"]), duplicate_views(ref))
        ask(raw, 2)

    for brief in (False, True):
        check_row(ask(dict(single, brief=brief)), metal, models)
        miss = ask(dict(bad, verdict_only=True, brief=brief), 1)
        check_row(miss, bad, models)
        unlit = miss["views"]["unlit"]
        assert unlit["regions"] == legacy["regions"][:1 if brief else None]
        for key in ("iou", "color"):
            assert unlit["metrics"][key] == legacy["metrics"][key]
        check_batch(ask(dict(batch, brief=brief)), jobs, models)
    # The second job reads the same source with a different atlas. Compare
    # to an independent request, then check a reference failure on that job.
    other = dict(metal, name="second", mobile=True, lods=1, atlas_size=32, scene_views={"1": ref})
    def measured(payload):
        reply = json.loads(request(json.dumps(payload).encode()))
        assert reply["exit"] in (0, 1)
        return reply["result"]
    separate = measured(dict(other, verdict_only=True))
    pair = measured(dict(batch, batch=[metal, other]))
    assert pair["jobs"][1] == separate
    missing = dict(other, scene_views={"1": "../missing.png"})
    interrupted = ask(dict(batch, batch=[metal, missing], recover=True), 2)["progress"]
    assert interrupted["failed"]["index"] == 1 and len(interrupted["completed"]) == 1
    only_second = dict(moving, scene_views={"2": moving["scene_views"]["2"]})
    check_row(ask(dict(only_second, verdict_only=True)), only_second, models)
    lod = dict(single, scene_views=dict(metal["scene_views"], lod1="../recolored.png"))
    failed = ask(lod, 1)
    check_row(failed, lod, models)
    assert failed["views"]["lod1"]["metrics"]["iou"] == 1
    assert failed["views"]["lod1"]["passed"] is False
    invalid = dict(moving, name="broken", scene_views={"1": "../blank.png"})
    sequence = [metal, bad, invalid, moving]
    recover = dict(batch=sequence, verdict_only=True, recover=True)
    early = ask(dict(recover, fail_fast=True, brief=True), 1)
    check_batch(early, sequence, models, completed=2)
    interrupted = ask(recover, 2)["progress"]
    assert interrupted["completed"] == early["jobs"]
    assert interrupted["total"] == 4 and interrupted["next"] == 3
    assert interrupted["failed"] == dict(index=2, input=invalid["input"], name="broken")
    no_recovery = ask(dict(recover, recover=False), 2)
    assert "progress" not in no_recovery
    last = ask(dict(recover, batch=[invalid]), 2)
    assert last["progress"]["next"] is None
    retry = [lit, metal, moving]
    result = ask(dict(recover, batch=retry), 1)
    check_batch(result, retry, models)
    assert result["jobs"][0]["views"]["unlit"]["passed"]
    assert not result["jobs"][0]["views"]["2"]["passed"]


def embedded(bridge):
    lib = ctypes.CDLL(str(bridge))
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

    return request


def command_line(exe, jobs, bad, lit, models):
    metal = jobs[0]
    args = ["--input", metal["input"], "--direct-glb", "--atlas-size", "128",
            "--verdict-only", "--scene-views"]
    # Invalid options must fail even with a writable output directory.
    views = json.dumps(metal["scene_views"])
    cli(exe, *args[:-2], "--scene-views", views, code=2)
    cli(exe, *args, views, "--module-only", code=2)
    cli(exe, *args, views, "--reference", metal["scene_views"]["unlit"], code=2)
    check_row(cli(exe, *args, views, "--name", metal["name"]), metal, models)
    assert not list(Path(".").iterdir())
    block = Path("runs")
    block.write_bytes(b"occupied")
    for job, code in [(metal, 0), (bad, 1)]:
        row = cli(exe, *args, json.dumps(job["scene_views"]), "--name", job["name"], code=code)
        check_row(row, job, models)
    cli(exe, *args, duplicate_views(metal["scene_views"]["1"]), code=2)
    cli(exe, *args, "{}", code=2)
    result = cli(exe, "--batch", "../batch.json", "--verdict-only", "--fail-fast", code=1)
    check_batch(result, [lit, *jobs], models, completed=1)
    return block


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    exe, bridge, *extra = [Path(p).resolve(strict=True) for p in sys.argv[1:]]
    blend, = extra or [None]
    source = Path(".local/surfaces/CompareMetallic.glb").resolve(strict=True)
    pins = json.loads(Path("assets/surfaces.json").read_bytes())["models"]
    assert hashlib.sha256(source.read_bytes()).hexdigest() == pins[source.stem]
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp, chdir(temp):
        cases = fixtures(exe, source, blend)
        jobs, bad, lit, _, models = cases
        Path("batch.json").write_text(json.dumps([lit, *jobs]), encoding="utf-8")
        Path("blocked").mkdir()
        with chdir("blocked"):
            block = command_line(exe, jobs, bad, lit, models)
            with subprocess.Popen([exe, "--worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as w:
                def request(data):
                    w.stdin.write(data + b"\n")
                    w.stdin.flush()
                    return w.stdout.readline()

                exercise(request, *cases)
            assert w.returncode == 0
            exercise(embedded(bridge), *cases)
            assert list(Path(".").iterdir()) == [block] and block.read_bytes() == b"occupied"


if __name__ == "__main__":
    main()
