"""Check both agent transports against real file and inline batches."""
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from contextlib import chdir
from pathlib import Path

from PIL import Image
from test_direct import triangle
from test_kit import runner
from test_source import rgb_png
from test_worker import binary_request, embedded


def check_packet(root, packet):
    xml = ET.parse(root / "Benchmark.rbxlx")
    chunks = xml.findall(".//Item[@class='StringValue']/Properties/string[@name='Value']")
    assert "".join(node.text for node in chunks).encode() == packet


def check_packet_spill(ask, job):
    width = 800
    pixels = bytes([17, 81, 234]) * width
    Path("oversize.png").write_bytes(rgb_png(width, width, [pixels] * width))
    row = ask(dict(job, name="spill", albedo="oversize.png"))
    root = Path(row["evidence"])
    packet = (root / "model/1.json").read_bytes()
    assert len(packet) > 3 * 1024 * 1024
    assert hashlib.sha256(packet).hexdigest() == row["packet_sha256"]
    check_packet(root, packet)
    pair = [dict(job, name="before-spill"), dict(job, name="batch-spill", albedo="oversize.png")]
    spill = ask({"batch": pair})["jobs"][1]
    assert spill["studio_key"] == row["studio_key"]
    assert (Path(spill["evidence"]) / "model/1.json").read_bytes() == packet


def sequence_checks(ask, fixtures, first, second):
    folder = fixtures / "sneaker"
    data = dict(directory=str(folder), prefix="walk", frames=[3, 1, 2],
                albedo=str(folder / "albedo.png"))
    def batch(**changes):
        return {"sequence": dict(data, **changes)}

    before = set(Path("runs").iterdir())
    plan = ask({"batch": batch(), "check": True})
    assert not plan["shared_evaluation"]
    for row, frame in zip(plan["jobs"], data["frames"], strict=True):
        assert Path(row["evidence"]) == Path(f"runs/walk-{frame}")
        assert Path(row["input"]) == folder / f"{frame}.json"
        assert row["albedo"] == data["albedo"]
    for frames in ([], [1, 1], [-1], [1.5], [True], list(range(65))):
        ask({"batch": batch(frames=frames)}, 2)
    for payload in [
        {"batch": batch(prefix="../walk")},
        {"batch": batch(directory="")},
        {"batch": batch(unknown=0)},
        {"batch": dict(batch(), profiles=[first])},
        {"batch": [dict(first, recover=True)]},
        {"batch": batch(), "check": True, "recover": True},
        {"batch": [dict(input="shape.glb", name="native", direct_glb=True)], "recover": True},
        dict(first, recover=True),
        {"list": True, "recover": True},
    ]:
        error = ask(payload, 2)
        assert "progress" not in error
    assert set(Path("runs").iterdir()) == before

    # Both transports expand identical jobs and preserve the requested order.
    built = ask({"batch": batch(), "recover": True})
    assert built["gate_passed"] is None
    for row, frame in zip(built["jobs"], data["frames"], strict=True):
        root = Path(row["evidence"])
        assert root == Path(f"runs/walk-{frame}")
        single = ask(dict(second, input=str(folder / f"{frame}.json"), name=f"single-{frame}"))
        assert row["studio_key"] == single["studio_key"]
        for file in ("Benchmark.rbxlx", "model/1.png", "model/1.json"):
            assert (root / file).read_bytes() == (Path(single["evidence"]) / file).read_bytes()

    broken = batch(prefix="partial", frames=[2, 3, 99999, 1])
    reply = ask({"batch": broken, "recover": True, "brief": True}, 2)
    progress = reply["progress"]
    assert "result" not in reply and "job 2" in reply["error"]
    assert progress["failed"] == {"index": 2, "input": str(folder / "99999.json"), "name": "partial-99999"}
    assert progress["total"] == 4 and progress["next"] == 3
    for row, frame in zip(progress["completed"], (2, 3), strict=True):
        root = Path(row["evidence"])
        assert root == Path(f"runs/partial-{frame}")
        assert row["studio_key"] == json.loads((root / "manifest.json").read_bytes())["studio_key"]
    assert not Path("runs/partial-1").exists()
    # Existing run names trigger delivery errors even when the next input is valid.
    jobs = [dict(first, name="walk-3"), dict(second, name="after-conflict")]
    reply = ask({"batch": jobs, "recover": True}, 2)
    assert reply["progress"]["completed"] == [] and reply["progress"]["next"] == 1
    assert not Path("runs/after-conflict").exists()
    Path("sequence.json").write_text(json.dumps(batch(prefix="partial", frames=[1])))
    retry = ask({"batch": "sequence.json", "recover": True})["jobs"][0]
    assert retry["studio_key"] == built["jobs"][1]["studio_key"]
    conflict = ask({"batch": jobs[:1], "recover": True}, 2)
    assert conflict["progress"]["next"] is None
    conflict = ask({"batch": jobs[:1]}, 2)
    assert "progress" not in conflict


def binary_checks(ask):
    folder = Path("poses")
    folder.mkdir()
    ok = folder / "0.brcmesh"
    # Encode independently of the Python producer, including a light and two palette entries.
    source = dict(fov=36, distance=8, meshes=[dict(
        vertices=[[-1, 0, 0], [1, 0, 0], [0, 0, 1]], triangles=[[0, 1, 2, 1]],
        colors=[[1, 0, 0], [0, 1, 0]])], lights=[dict(position=[0, -2, 2], energy=20, size=1)])
    (folder / "0.json").write_text(json.dumps(source))
    data = struct.pack("<8sffII8f4I9f4I6f", b"BRCMESH1", 36, 8, 1, 1,
                       0, -2, 2, 20, 1, 1, 1, 1, 3, 1, 2, 0,
                       -1, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1, 2, 1, 1, 0, 0, 0, 1, 0)
    ok.write_bytes(data)
    sequence = dict(directory=str(folder), prefix="typed", format="brcmesh", frames=[0])
    plan = ask({"batch": {"sequence": sequence}, "check": True})
    assert plan["jobs"][0]["route"] == "brcmesh"
    assert plan["jobs"][0]["source_bytes"] == len(data)
    ask({"batch": {"sequence": dict(sequence, format="../bin")}}, 2)
    assert not Path("runs/typed-0").exists()
    row = ask({"batch": {"sequence": sequence}})["jobs"][0]
    assert row["source_sha256"] == hashlib.sha256(data).hexdigest()
    other = ask({"input": str(folder / "0.json"), "name": "ordinary"})
    assert row["packet_sha256"] == other["packet_sha256"]
    assert row["source_sha256"] != other["source_sha256"]
    bad = folder / "1.brcmesh"
    with bad.open("wb") as file:
        file.truncate(64 * 1024 * 1024 + 1)
    for check in (False, True):
        reply = ask({"input": str(bad), "name": "oversize", "check": check}, 2)
        assert "64 MiB" in reply["error"]
    bad.write_bytes(data[:-1])
    jobs = [dict(input=str(folder / "0.json"), name="mixed-first"),
            dict(input=str(bad), name="truncated"), dict(input=str(ok), name="untouched")]
    reply = ask({"batch": jobs, "recover": True}, 2)
    assert "BRCMESH" in reply["error"] and reply["progress"]["failed"]["index"] == 1
    assert reply["progress"]["next"] == 2 and not Path("runs/untouched").exists()
    assert not Path("runs/truncated").exists()
    bad.write_bytes(data)
    retry = ask({"batch": [jobs[1], dict(jobs[0], name="mixed-last")], "brief": True})
    assert [r["studio_key"] for r in retry["jobs"]] == [row["studio_key"]] * 2


def preview_checks(ask, first, second):
    red = (255, 0, 0)
    Image.new("RGB", (256, 256), red).save("keyed.png", transparency=red)
    cloth = dict(first, name="quick-cloth", reference="runs/cloth/model/1.png")
    shoe = dict(second, name="quick-shoe")
    before = set(Path("runs").iterdir())
    for payload in [
        {"list": True}, {"capabilities": True}, {"scores_only": True},
        {"input": "shape.glb", "direct_glb": True},
        {"batch": [dict(input="shape.glb", name="quick-glb", direct_glb=True)]},
        {"batch": [cloth], "reference": cloth["reference"]},
        {"batch": [cloth, dict(shoe, preview_only=True)]},
        dict(cloth, reference="absent.png", check=True),
        dict(cloth, reference="keyed.png", check=True),
        dict(cloth, reference="keyed.png"),
        dict(cloth, reference=shoe["albedo"]),
    ]:
        ask(dict(payload, preview_only=True), 2)
    ask(cloth, 2)
    batch = {"batch": [cloth, shoe], "preview_only": True}
    plan = ask(dict(batch, check=True))
    assert plan["jobs"][0]["reference"] == cloth["reference"]
    assert all(row["preview_only"] for row in plan["jobs"])
    assert set(Path("runs").iterdir()) == before
    reply = ask(dict(batch, brief=True))
    assert reply["gate_passed"] is None
    for row, original in zip(reply["jobs"], (first, second), strict=True):
        root = Path(row["evidence"])
        files = {f.relative_to(root).as_posix() for f in root.rglob("*") if f.is_file()}
        assert files == {"model/1.png", "manifest.json"}
        manifest = json.loads((root / "manifest.json").read_bytes())
        assert not {"studio_key", "packet_sha256"} & manifest.keys()
        preview = root / "model/1.png"
        assert Path(row["preview"]) == preview
        png = preview.read_bytes()
        assert png == Path("runs", original["name"], "model/1.png").read_bytes()
        assert row["preview_only"] and "source_sha256" not in row
        assert row["preview_sha256"] == manifest["preview_sha256"] == hashlib.sha256(png).hexdigest()
    good, unscored = reply["jobs"]
    assert good["gate_passed"] and good["scored"]
    assert good["comparison"]["metrics"] == {"iou": 1.0, "color": 0.0}
    assert "gate_passed" not in unscored and unscored["scored"] is False
    reply = ask(dict(batch, batch=[dict(cloth, name="quick-pass")]))
    assert reply["gate_passed"]
    bad = dict(cloth, name="quick-bad", reference="runs/shoe/model/1.png")
    miss = ask(dict(batch, batch=[bad, dict(shoe, name="quick-again")], brief=True), 1)["result"]
    assert miss["gate_passed"] is False and not miss["jobs"][0]["comparison"]["passed"]
    assert len(miss["jobs"]) == 2
    jobs = [dict(bad, name="quick-first"), dict(shoe, name="quick-invalid", reference="keyed.png"),
            dict(shoe, name="quick-untouched")]
    recovery = ask(dict(batch, batch=jobs, recover=True), 2)["progress"]
    done, = recovery["completed"]
    assert done["gate_passed"] is False and done["comparison"] == miss["jobs"][0]["comparison"]
    assert recovery["failed"]["index"] == 1 and recovery["next"] == 2
    assert not Path("runs/quick-invalid").exists() and not Path("runs/quick-untouched").exists()
    fx = Path(first["input"]).parents[1] / "burst/6"
    burst = dict(input=str(fx.with_suffix(".json")), name="particles", snapshot_samples=4)
    ask(dict(burst, snapshot_samples=3), 2)
    ask({"batch": [dict(first, name="unused"), dict(burst, snapshot_samples=0)]}, 2)
    assert not Path("runs/unused").exists()
    plan = ask({"batch": [burst], "check": True, "snapshot_samples": 32})
    assert plan["jobs"][0]["snapshot_samples"] == 4
    result = ask({"batch": [dict(burst, reference=str(fx.with_suffix(".png")))],
                  "preview_only": True, "snapshot_samples": 32})
    assert result["gate_passed"] and result["jobs"][0]["snapshot_samples"] == 4
    actual = Path(result["jobs"][0]["preview"]).read_bytes()
    full = ask({"batch": [dict(input=burst["input"], name="particles-full")], "snapshot_samples": 4})
    assert full["jobs"][0]["snapshot_samples"] == 4
    assert actual == Path("runs/particles-full/model/1.png").read_bytes()
    keyed = dict(input="shape.glb", direct_glb=True, name="keyed-scene", reference="keyed.png")
    for check in (True, False):
        reply = ask(dict(keyed, check=check), 2)
        assert "transparency key" in reply["error"]
    sequence = {"sequence": {"directory": "poses", "format": "brcmesh",
                             "frames": [0, 9999], "prefix": "quick-binary"}}
    reply = ask(dict(batch, batch=sequence, recover=True), 2)
    done, = reply["progress"]["completed"]
    assert done["preview_only"] and "studio_key" not in done and Path(done["preview"]).is_file()
    assert reply["progress"]["failed"]["index"] == 1

    verdict_checks(ask, cloth, bad, shoe, good, miss["jobs"][0])


def verdict_checks(ask, cloth, bad, shoe, good, miss):
    caps = ask({"capabilities": True})
    assert caps["snapshot_verdict_only"] and caps["snapshot_fail_fast"] and caps["sequence_references"]
    invalid = dict(shoe, reference="keyed.png")
    request = dict(batch=[cloth, bad, invalid], verdict_only=True, recover=True)
    before = {p: p.stat().st_mtime_ns for p in Path("runs").rglob("*")}
    for options in [
        {}, shoe, dict(cloth, name="../escape"), dict(cloth, preview_only=True),
        dict(cloth, fail_fast=True), dict(cloth, input="shape.glb", direct_glb=True),
        dict(batch=[bad, shoe], fail_fast=True), dict(batch=[cloth], reference=cloth["reference"]),
        dict(batch=[dict(cloth, verdict_only=True)]), dict(batch=[cloth], fail_fast=True, check=True),
        dict(batch=[cloth, dict(cloth, name=cloth["name"].upper())]),
        dict(batch=[dict(cloth, name=str(i)) for i in range(65)]), dict(batch=[]),
        dict(invalid, check=True), invalid,
    ]:
        ask(dict(options, verdict_only=True), 2)
    missing = dict(directory="poses", prefix="take", frames=[0])
    error = ask(dict(batch={"sequence": missing}, verdict_only=True), 2)
    assert "job 0: verdict_only requires a reference" in error["error"], error
    for check in (True, False):
        item = ask(dict(cloth, verdict_only=True, check=check))
        if check:
            item, = item["jobs"]
        else:
            assert item["gate_passed"] and item["comparison"] == good["comparison"]
            digest = item["rgb_sha256"]
            with Image.open(good["preview"]) as image:
                assert image.mode == "RGB" and image.size == (256, 256)
                assert digest == hashlib.sha256(image.tobytes()).hexdigest()
        assert item["name"] == cloth["name"] and item["verdict_only"]
        assert not {"evidence", "preview", "preview_sha256", "studio_key"} & item.keys()
    early = ask(dict(request, fail_fast=True, brief=True), 1)["result"]
    assert early["selected"] == 3 and early["completed"] == 2 and early["first_failure"] == 1
    assert early["gate_passed"] is False and early["verdict_only"]
    left, right = early["jobs"]
    assert left["rgb_sha256"] == digest == right["rgb_sha256"]
    assert right["comparison"] == miss["comparison"] and not right["gate_passed"]
    progress = ask(request, 2)["progress"]
    assert progress["completed"] == early["jobs"]
    assert progress["failed"]["index"] == 2 and progress["next"] is None
    tail = dict(invalid, input="absent.json")
    failed = ask(dict(request, batch=[bad, tail], fail_fast=True), 1)
    assert failed["result"]["completed"] == 1
    failed = ask(dict(request, batch=[bad, cloth]), 1)
    assert failed["result"]["completed"] == 2
    Path("poses/0.png").write_bytes(Path("runs/typed-0/model/1.png").read_bytes())
    sequence = dict(directory="poses", frames=[0], prefix="rank", references="poses", format="brcmesh")
    reply = ask(dict(verdict_only=True, batch={"sequence": sequence}))
    assert reply["first_failure"] is None and reply["gate_passed"]
    ordinary = ask(dict(input="poses/0.json", reference="poses/0.png", verdict_only=True))
    assert reply["jobs"][0]["rgb_sha256"] == ordinary["rgb_sha256"]
    assert reply["jobs"][0]["name"] == "rank-0"
    Path("plain").write_bytes(Path(cloth["input"]).read_bytes())
    reply = ask(dict(cloth, input="plain", snapshot_samples=32, verdict_only=True))
    assert reply["rgb_sha256"] == digest
    assert before == {p: p.stat().st_mtime_ns for p in Path("runs").rglob("*")}


def snapshots(ask):
    fixtures = Path(__file__).resolve().parents[1] / "fixtures"
    first = dict(name="cloth", input=str(fixtures / "dropped/1.json"))
    second = dict(name="shoe", input=str(fixtures / "sneaker/1.json"),
                  albedo=str(fixtures / "sneaker/albedo.png"))
    third = dict(first, name="later", input=str(fixtures / "dropped/8.json"))
    batch = [first, second, third]
    before = set(Path("runs").iterdir())
    large = [dict(first, name=f"pose{i}") for i in range(64)]
    limit = ask({"batch": large, "check": True})
    assert len(limit["jobs"]) == 64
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
        packet = (folder / "model/1.json").read_bytes()
        assert hashlib.sha256(packet).hexdigest() == full["packet_sha256"]
        check_packet(folder, packet)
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
    # A speculative failure must not survive the request. Retry with a valid
    # source one byte beyond the limit for preparing a pose ahead of time.
    padded = Path(first["input"]).read_bytes().ljust(2 * 1024 * 1024 + 1, b" ")
    Path(missing[1]["input"]).write_bytes(padded)
    resumed = ask({"batch": [dict(first, name="new-left"), missing[1]], "recover": True})
    assert resumed["jobs"][1]["source_sha256"] == hashlib.sha256(padded).hexdigest()
    assert resumed["jobs"][1]["packet_sha256"] == resumed["jobs"][0]["packet_sha256"]
    Path("poses.json").write_text(json.dumps([dict(first, name="recovery")]))
    recovered = ask({"batch": "poses.json"})
    assert recovered["jobs"][0]["studio_key"] == result["jobs"][0]["studio_key"]
    preview_checks(ask, first, second)
    check_packet_spill(ask, second)
    sequence_checks(ask, fixtures, first, second)


def exercise(request, embedded):
    def ask(payload, exit_code=0):
        response = json.loads(request(json.dumps(payload).encode()))
        assert response["exit"] == exit_code, response
        return response.get("result") if not exit_code else response

    caps = ask({"capabilities": True})
    assert caps["protocol"] == 1
    for key in ("benchmark_suites", "scores_only", "focus", "keep_blender"):
        assert caps[key] is (not embedded), key
    assert caps["fit"]["keep_blender_jsonl"] is (not embedded)
    assert ("cache_dir" in caps["optimize"]["directory"]) is (not embedded)
    assert caps["snapshot_preview_only"] and caps["snapshot_reference"]
    assert caps["snapshot_samples"] == {"default": 32, "minimum": 4}
    assert caps["snapshot_sequence"] and caps["snapshot_recovery"]
    if embedded:
        ask({"focus": ["burst/6"]}, 2)
        ask({"scores_only": True, "all": True}, 2)
    assert "object" in caps["batch"]
    Path("assets").mkdir()
    triangle(Path("assets/shape.glb"))
    folder = dict(op="optimize", input="assets", cache_dir="cache", out="delivery")
    if embedded:
        for plan in (True, False):
            assert "cache_dir" in ask(dict(folder, plan=plan), 2)["error"]
        del folder["cache_dir"]
    assert ask(dict(folder, plan=True))["status"] == "planned"
    assert not any(Path(name).exists() for name in ("cache", "delivery", "runs"))
    triangle(Path("shape.glb"))
    fit = dict(input="shape.glb", triangles=3000, texture_bytes=524288, packet_bytes=1600000)
    reply = ask({"fit": fit, "check": True})
    assert reply["plan"]["control"]
    for bad in ([fit, dict(fit, parts=None)], [fit, dict(fit, extra=True)], [fit] * 65):
        ask(bad, 2)
    Path("source.blend").write_bytes(b"preflight only")
    if embedded:
        error = ask({"fit": dict(fit, input="source.blend"), "keep_blender": True}, 2)
        assert "keep_blender requires a .blend input on the JSON Lines worker" in error["error"], error
    Path("source.brcstage").write_bytes(b"preflight only")
    error = ask({"input": "source.brcstage", "frames": "1:2"}, 2)
    assert "stage already sampled" in error["error"], error
    error = ask({"input": "source.blend", "frames": "2:1", "check": True}, 2)
    assert "expected START:END[:STEP]" in error["error"], error
    ask({"fit": dict(fit, triangles=1)}, 2)
    a = dict(name="first", input="shape.glb", direct_glb=True, atlas_size=64)
    b = dict(a, name="second", mobile=True, module_only=True)
    for payload in [
        {"batch": [a, dict(b, lods=3)]},
        {"batch": [a, dict(b, brief=True)]},
        {"batch": [a, dict(b, check=True)]},
        {"batch": [a, dict(b, snapshot_samples=4)]},
        dict(a, snapshot_samples=4),
        {"batch": [a, dict(b, batch=[a])]},
        {"batch": [a, dict(b, name="FIRST")]},
        {"batch": [a, dict(b, input="absent.glb")], "check": True},
        {"batch": [a], "check": True, "brief": True},
        {"input": "shape.glb", "direct_glb": True, "reference": "absent.png", "check": True},
        {"capabilities": True, "input": "shape.glb"},
        {"check": True},
    ]:
        ask(payload, 2)
    duplicate = b'{"batch":[{"input":"shape.glb","input":"shape.glb","name":"valid","direct_glb":true}]}'
    error = json.loads(request(duplicate))
    assert error["exit"] == 2 and "duplicate field" in error["error"]
    for batch in ([{}] * 65, {"direct_glbs": [{}] * 65}):
        reply = ask({"batch": batch}, 2)
        assert "1..64" in reply["error"]
    with Path("large.blend").open("wb") as file:
        file.truncate(64 * 1024 * 1024 + 1)
    large = dict(input="large.blend", direct_blend=True, check=True)
    reply = ask(large, 2)
    assert "64 MiB" in reply["error"]
    batch = {"direct_glbs": [a, b]}
    plan = ask({"batch": batch, "check": True})
    assert [row["route"] for row in plan["jobs"]] == ["direct_glb"] * 2
    assert [row["budget"] for row in plan["jobs"]] == [18000, 6000]
    assert caps["direct_glb_decode_plan"]
    assert [row["decode_job"] for row in plan["jobs"]] == [0, 0]
    independent = ask({"batch": [a, b], "check": True})
    assert [row["budget"] for row in independent["jobs"]] == [18000, 6000]
    assert all("decode_job" not in row for row in independent["jobs"])
    # Distinct spellings are independent, even when they resolve to the same file.
    paths = ["shape.glb", "./shape.glb"]
    entries = [
        dict(b, name=f"tier-{i}", input=paths[k])
        for i, k in enumerate([0, 0, 0, 0, 0, 1, 1, 1, 1])
    ]
    grouped = ask({"batch": {"direct_glbs": entries}, "check": True})
    assert [j["decode_job"] for j in grouped["jobs"]] == [0, 0, 0, 0, 4, 5, 6, 6, 6]
    profiles = [dict(name=f"blend-{i}", input="source.blend", direct_blend=True) for i in range(2)]
    mixed = ask({"batch": dict(batch, profiles=profiles), "check": True})
    assert [j.get("decode_job") for j in mixed["jobs"]] == [None, None, 2, 2]
    assert not Path("runs").exists()
    full = ask({"batch": batch})
    fitted = ask({"fit": fit, "brief": True})
    assert fitted["selected"]["visual_passed"]
    original = Path(fitted["selected"]["module"]).resolve(strict=True)
    expected = original.read_bytes()
    packed = ask([fit, dict(fit, packet_bytes=1), fit], 1)["result"]["fits"]
    assert [r["exit"] for r in packed] == [0, 1, 0]
    modules = [original] + [
        Path(row["result"]["selected"]["module"]).resolve(strict=True)
        for row in (packed[0], packed[2])
    ]
    assert len({path.parent for path in modules}) == 3
    for path in modules:
        assert path.read_bytes() == expected
    src = Path(fit["input"])
    data = src.read_bytes()
    src.write_bytes(b"broken")
    reply = ask([fit], 2)
    assert reply["result"]["fits"][0]["exit"] == 2
    src.write_bytes(data)
    reply = ask([fit])
    assert reply["fits"][0]["exit"] == 0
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
    reply = ask(dict(scored, check=True))
    assert reply["jobs"][0]["reference"]
    failed = ask(dict(scored, brief=True), 1)["result"]
    assert failed["gate_passed"] is False
    actual = json.loads((Path(failed["evidence"]) / "manifest.json").read_bytes())
    assert failed["comparison"]["metrics"] == actual["comparison"]["metrics"]
    assert failed["comparison"]["regions"] == actual["comparison"]["regions"][:1]
    assert "evaluated_json" in caps["batch_inputs"]
    assert "brcmesh" in caps["batch_inputs"] and "brcmesh" in caps["inputs"]
    assert caps["brcmesh"] == {"version": 1, "max_bytes": 64 * 1024 * 1024}
    binary_checks(ask)
    snapshots(ask)
    reply = ask({"capabilities": True})
    assert reply == caps


def mobile_preview_checks(exe, work):
    run = runner(exe, work)
    caps = run("--capabilities")
    assert "roblox-mobile" in caps["optimize"]["targets"] and "preview_cli" in caps
    triangle(work / "small prop.glb")
    result = run("optimize", "small prop.glb", "--target", "roblox-mobile", "--format", "module", "--brief")
    selected = result["selected"]
    module = selected["module"]
    verified = run("verify", module)
    assert all(selected["actual"][key] <= limit for key, limit in result["limits"].items())
    assert selected["actual"] == {
        "triangles": verified["triangles"][0],
        "mesh_parts": verified["mesh_parts_by_lod"][0],
        "texture_rgba_bytes": verified["texture_rgba_bytes"],
        "packet_bytes": verified["packet_bytes"],
    }

    # A successful verify must not let a later preview accept changed bytes.
    path = work / module
    place = path.with_suffix(".rbxlx")
    original = path.read_bytes()
    digest = verified["packet_sha256"].encode()
    path.write_bytes(original.replace(digest, b"0" * 64, 1))
    failure = run("preview", module, code=2)
    assert "packet SHA-256 mismatch" in failure["error"], failure
    assert not place.exists()

    path.write_bytes(original)
    preview = run("preview", module)
    assert work / preview["output"] == place and place.is_file()
    assert preview["module_sha256"] == verified["module_sha256"] == hashlib.sha256(original).hexdigest()


def main():
    if len(sys.argv) == 2:
        exercise(embedded(sys.argv[1]), True)
        return
    exe, bridge = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        mobile_preview_checks(exe, Path(temp))
    for use_bridge in (False, True):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            if use_bridge:
                subprocess.run([sys.executable, Path(__file__).resolve(), bridge], cwd=temp, check=True)
                continue
            with subprocess.Popen([exe, "--worker"], cwd=temp, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as w:
                with w.stdin, chdir(temp):
                    exercise(binary_request(w), False)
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
            preview = json.loads(subprocess.check_output([exe, "--preview-only", "--input", pose,
                                 "--reference", "runs/cli-pose/model/1.png", "--name", "still"], cwd=temp))
            assert preview["gate_passed"] and preview["preview_only"]
            with tempfile.TemporaryDirectory(dir=temp) as empty:
                block = Path(empty, "runs")
                block.write_bytes(b"occupied")
                result = json.loads(subprocess.check_output([exe, "--verdict-only", "--input", pose,
                                    "--reference", pose.with_suffix(".png")], cwd=empty))
                assert result["gate_passed"] and result["name"] is None
                assert list(Path(empty).iterdir()) == [block] and block.read_bytes() == b"occupied"
            jobs.write_text(json.dumps([dict(name="quick-cli", input=str(pose))]))
            preview = json.loads(subprocess.check_output([exe, "--batch", jobs, "--preview-only"], cwd=temp))
            assert preview["jobs"][0]["preview_only"] and preview["gate_passed"] is None
            jobs.write_text(json.dumps({"sequence": {
                "directory": str(pose.parent), "frames": [8, 1], "prefix": "take"
            }}))
            sequence = json.loads(subprocess.check_output([exe, "--batch", jobs], cwd=temp))
            assert [Path(row["evidence"]).name for row in sequence["jobs"]] == ["take-8", "take-1"]
            assert sequence["jobs"][1]["studio_key"] == reply["jobs"][0]["studio_key"]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for agent checks")
    main()
