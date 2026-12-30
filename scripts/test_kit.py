"""Offline agent smoke test. Python standard library only, no checkout assets required."""

import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from test_source import encode_glb, rgb_png, triangle


def fixture(path, alpha=False, black=False):
    vertices = [0, 0, 0, 1, 0, 0, 0, 1, 0]
    binary = struct.pack("<18f", *vertices, *([0, 0, 1] * 3))
    scene = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}}]}],
        "buffers": [{"byteLength": 72}],
        "bufferViews": [
            {"buffer": 0, "byteLength": 36},
            {"buffer": 0, "byteOffset": 36, "byteLength": 36},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [1, 1, 0],
            },
            {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
        ],
    }
    if alpha:
        scene["materials"] = [
            {
                "alphaMode": "BLEND",
                "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 0.7]},
            }
        ]
        scene["meshes"][0]["primitives"][0]["material"] = 0
    if black:
        scene["materials"] = [
            {"pbrMetallicRoughness": {"baseColorFactor": [0, 0, 0, 1]}}
        ]
        scene["meshes"][0]["primitives"][0]["material"] = 0
    path.write_bytes(encode_glb(scene, binary))


def runner(exe, work):
    def run(*args, code=0, request=None, wire=None):
        if request is not None:
            assert wire is None
            wire = json.dumps(request)
        data = wire.encode() if wire is not None else None
        p = subprocess.run(
            [exe, "--json", *args],
            input=data,
            check=False,
            capture_output=True,
            cwd=work,
            timeout=60,
        )
        assert p.returncode == code and len(p.stdout.splitlines()) == 1, (
            p.stdout,
            p.stderr,
        )
        reply = json.loads(p.stdout)
        assert reply["exit"] == code
        return reply.get("result", reply)

    return run


def check(exe, work):
    from test_automation import png
    from test_worker import text_worker

    run = runner(exe, work)
    spec = {
        "input": "small asset.glb",
        "triangles": 3000,
        "texture_bytes": 524288,
        "packet_bytes": 1600000,
        "parts": 12,
    }
    opts = [
        "fit",
        spec["input"],
        "--triangles",
        str(spec["triangles"]),
        "--texture-bytes",
        str(spec["texture_bytes"]),
        "--packet-bytes",
        str(spec["packet_bytes"]),
        "--parts",
        str(spec["parts"]),
    ]
    fixture(work / spec["input"])
    caps = run("--capabilities")
    assert caps["fit"]["inputs"] == ["glb", "blend"] and caps["benchmark_suites"]
    assert caps["fit"]["array"]["max_jobs"] == 64
    assert caps["fit"]["keep_blender_jsonl"]
    assert caps["fit"]["schema"]["properties"]["bake_normals"]["default"] is False
    assert caps["fit"]["schema"]["properties"]["format"]["default"] == "module"
    assert caps["optimize"]["format"]["enum"] == ["module", "glb", "auto"]
    assert caps["optimize"]["single_file_cli"]["format"] == "auto"
    worker_caps = run("-", request={"capabilities": True})
    assert worker_caps == caps
    listing = run("--list")
    assert listing["cases"]
    for args in [("fit",), (*opts, "--unknown")]:
        failure = run(*args, code=2)
        assert "error" in failure
    for invalid in [
        {"fit": None},
        {"fit": []},
        {"fit": spec, "input": spec["input"]},
        {"fit": dict(spec, parts=-1)},
        {"fit": dict(spec, parts=None)},
        {"fit": dict(spec, reference=None)},
        {"fit": dict(spec, extra=True)},
        {"fit": dict(spec, reference="missing.png")},
        {"fit": dict(spec, triangles=6001)},
        {"fit": dict(spec, bake_normals=True)},
        {"fit": dict(spec, adaptive=True, bake_normals="yes")},
        [],
        [spec] * 65,
        [spec, []],
        [spec, {"fit": spec}],
        [spec, dict(spec, triangles=0)],
        [spec, dict(spec, plan=True)],
        [spec, dict(spec, input="bad.blend")],
    ]:
        failure = run("-", request=invalid, code=2)
        assert "error" in failure
    failure = run(
        "-", request={"fit": dict(spec, input="bad.blend"), "keep_blender": True}, code=2
    )
    assert "fit keep_blender requires the JSON Lines worker" in failure["error"]
    plan = run(*opts, "--plan")
    cli_plan = run(*opts, "--adaptive", "--bake-normals", "--plan")
    json_plan = run(
        "-", request={"fit": dict(spec, adaptive=True, bake_normals=True, plan=True)}
    )
    assert cli_plan["bake_normals"] and json_plan["bake_normals"]
    assert plan["plan"]["control"] and plan["gate_passed"] is None
    jobs = plan["plan"]["jobs"]
    assert len(jobs) == 13
    assert {row["source_bytes"] for row in jobs} == {
        (work / spec["input"]).stat().st_size
    }
    assert len({row["evidence"] for row in jobs}) == len(jobs)
    assert not (work / "runs").exists()
    full = run(*opts)
    chosen = full["selected"]
    assert chosen["visual_passed"] and chosen["actual"]["triangles"] == 1
    assert chosen["decisions"]["visual_risks"] == []
    assert caps["visual_risks"]["advisory_only"]
    # One primitive plus a much smaller instance. Shared positions weld
    # across object/normal splits, while a displaced fitting stays separate.
    # Changing source units must not turn the 2% fitting into a degenerate face.
    for scale, offset in [(1, 0), (1, 0.75), (0.0001, 0.75)]:
        raw = (work / spec["input"]).read_bytes()
        length = struct.unpack_from("<I", raw, 12)[0]
        doc = json.loads(raw[20 : 20 + length])
        doc["nodes"][0]["scale"] = [scale] * 3
        doc["nodes"].append(dict(
            mesh=0, scale=[0.02 * scale] * 3, translation=[offset * scale, offset * scale, 0]
        ))
        doc["scenes"][0]["nodes"].append(1)
        (work / "pieces.glb").write_bytes(encode_glb(doc, raw[28 + length :]))
        fit = run("fit", "pieces.glb", *opts[2:], "--budget-only", "--brief")
        risks = fit["selected"]["decisions"]["visual_risks"]
        assert fit["selected"]["actual"]["triangles"] == 2
        assert [r["code"] for r in risks] == (["small_components"] if offset else [])
        if offset:
            evidence = risks[0]["evidence"]
            assert evidence["basis"] == "source"
            assert evidence["components"] == 2 and evidence["small_components"] == 1
    for fine in (False, True):
        # Broad two-tone boundary vs narrow strokes in both directions.
        def color(x, y):
            return 255 * ((x % 9 < 2 or y % 9 < 2) if fine else x < 128)

        pixels = [bytes(color(x, y) for x in range(256) for _ in range(3)) for y in range(256)]
        (work / "pattern.glb").write_bytes(triangle(rgb_png(256, 256, pixels)))
        pattern = dict(spec, input="pattern.glb", texture_bytes=65536, budget_only=True)
        result = run("-", request={"fit": pattern})
        risks = result["selected"]["decisions"]["visual_risks"]
        assert [r["code"] for r in risks] == (["fine_texture_detail"] if fine else [])
    module = (work / chosen["module"]).read_bytes()
    assert b"CompiledScene" in module
    rows = run("-", request=[spec, dict(spec, parts=0), spec], code=1)["fits"]
    assert [r["exit"] for r in rows] == [0, 1, 0]
    assert rows[1]["result"]["selected"] is None
    paths = [work / r["result"]["control"]["reference"] for r in rows]
    assert len(set(paths)) == 3 and len({p.read_bytes() for p in paths}) == 1
    for r in (rows[0], rows[2]):
        result = r["result"]
        selected = result["selected"]
        assert (work / selected["module"]).read_bytes() == module
        evidence = work / selected["evidence"] / "manifest.json"
        comparison = json.loads(evidence.read_bytes())["comparison"]
        assert comparison["reference"] == result["control"]["reference"]
        assert comparison["metrics"] == chosen["metrics"]
    # Different paths allow overlap. Independent publication is required
    # even with identical content, repeated pairs and an unpaired tail.
    twin = dict(spec, input="second.glb")
    fixture(work / twin["input"])
    batch = [spec, twin] * 4 + [spec]
    paired = run("-", request=batch)["fits"]
    assert [r["result"]["input"] for r in paired] == [j["input"] for j in batch]
    modules = [work / r["result"]["selected"]["module"] for r in paired]
    assert len(set(modules)) == len(batch)
    assert all(p.read_bytes() == module for p in modules)
    assert all(r["result"]["selected"]["metrics"] == chosen["metrics"] for r in paired)
    refusal = run("-", request=[spec, dict(twin, parts=0), spec], code=1)["fits"]
    assert [r["exit"] for r in refusal] == [0, 1, 0]
    assert refusal[1]["result"]["selected"] is None
    # A small file with a translucent material must use the ordinary renderer.
    fixture(work / twin["input"], alpha=True)
    solo = run("-", request=[twin])["fits"][0]["result"]["selected"]
    same = run("-", request=[spec, twin])["fits"][1]["result"]["selected"]
    assert solo["metrics"] == same["metrics"]
    risks = solo["decisions"]["visual_risks"]
    assert risks == same["decisions"]["visual_risks"]
    assert [r["code"] for r in risks] == ["material_transparency"]
    assert risks[0]["evidence"]["tiles_with_alpha_below_255"] == 1
    assert risks[0]["uncertainty"] and risks[0]["check"]
    assert (work / solo["module"]).read_bytes() == (work / same["module"]).read_bytes()
    mixed = run("-", request=[spec, dict(spec, input="absent.glb"), spec], code=2)
    assert [r["exit"] for r in mixed["fits"]] == [0, 2, 0]
    assert "absent.glb" in mixed["fits"][1]["error"]
    independent = run(
        "--input",
        spec["input"],
        "--mobile",
        "--direct-glb",
        "--atlas-size",
        "256",
        "--module-only",
        "--budget",
        "3000",
        "--name",
        "independent",
    )
    assert (work / independent["game_module"]).read_bytes() == module
    reference = run(
        "-", request={"fit": dict(spec, reference=full["control"]["reference"])}
    )
    assert reference["gate_passed"]
    budget = run(*opts, "--budget-only")
    assert budget["gate_passed"] is None
    white = work / "white.png"
    white.write_bytes(png(b"\xff" * 3))
    published = set(work.rglob("Scene.rbxmx"))
    missed = run(*opts, "--reference", white.name, code=1)
    assert missed["candidates"] and set(work.rglob("Scene.rbxmx")) == published
    assert missed["resource_passed"] and missed["gate_passed"] is False
    assert missed["selected"] is None and all(
        c["visual_passed"] is False
        and not (work / c["evidence"] / "Scene.rbxmx").exists()
        for c in missed["candidates"]
    )
    rejected = run("-", code=1, request={"fit": dict(spec, texture_bytes=0)})
    assert rejected["candidates"] and set(work.rglob("Scene.rbxmx")) == published
    assert rejected["selected"] is None and rejected["resource_passed"] is False
    assert all(
        not (work / c["evidence"] / "Scene.rbxmx").exists()
        for c in rejected["candidates"]
    )
    with text_worker(exe, cwd=work) as worker:
        for obj, expected in [
            ([spec, dict(spec, reference=white.name), spec], 1),
            ([spec, dict(spec, input="absent.glb")], 2),
            ({"fit": spec, "keep_blender": True}, 2),
            ({"fit": dict(spec, parts=0)}, 1),
            ({"fit": {}}, 2),
            ({"fit": spec, "brief": True}, 0),
        ]:
            print(json.dumps(obj), file=worker.stdin, flush=True)
            reply = json.loads(worker.stdout.readline())
            assert reply["exit"] == expected, reply
            if isinstance(obj, list):
                rows = reply["result"]["fits"]
                assert rows[0]["exit"] == 0 and rows[1]["exit"] == expected
                if expected == 1:
                    assert rows[1]["result"]["gate_passed"] is False
                    assert rows[2]["result"]["gate_passed"] is True
        assert reply["result"]["selected"]["actual"] == chosen["actual"]
    with subprocess.Popen(
        [exe, "mcp", "--root", work],
        cwd=work.parent,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as server:

        def rpc(method, params=None, notify=False):
            req = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            if not notify:
                req["id"] = 7
            print(json.dumps(req), file=server.stdin, flush=True)
            if not notify:
                reply = json.loads(server.stdout.readline())
                assert reply["id"] == 7, reply
                return reply

        premature = rpc("tools/list")
        assert "error" in premature
        version = "2025-11-25"
        initialized = rpc(
            "initialize",
            {
                "protocolVersion": version,
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        assert initialized["result"]["protocolVersion"] == version
        rpc("notifications/initialized", notify=True)
        tools = rpc("tools/list")["result"]["tools"]
        assert {"brc_fit", "brc_optimize"} <= {t["name"] for t in tools}
        schema = next(t["inputSchema"] for t in tools if t["name"] == "brc_optimize")
        assert schema["properties"]["profile"]["type"] == "string"

        def call(name, **args):
            return rpc("tools/call", {"name": name, "arguments": args})["result"]

        def expect_error(name, message, **args):
            failure = call(name, **args)
            reply = failure["structuredContent"]
            assert failure["isError"] and reply["exit"] == 2, reply
            assert message in reply["error"], reply

        glb_error = "expected relative .glb path without parent traversal"
        expect_error("brc_optimize", glb_error, input="../asset.glb")
        expect_error("brc_optimize", "expected input", input=spec["input"], adaptive=True)
        expect_error(
            "brc_optimize", "fast conflicts with reference",
            input=spec["input"], fast=True, reference=white.name,
        )
        detail = call("brc_optimize", input=spec["input"], target="roblox-hero", plan=True)
        assert detail["structuredContent"]["result"]["limits"]["triangles"] == 16000
        stepped = call("brc_optimize", input=spec["input"], target="roblox-auto")
        assert stepped["structuredContent"]["result"]["selected"]["budget"] == 1500
        draft = call("brc_optimize", input=spec["input"], fast=True)
        draft = draft["structuredContent"]["result"]
        assert draft["resource_passed"] and draft["gate_passed"] is None
        assert draft["selected"]["visual_passed"] is None
        assert draft["decision"]["status"] == "unscored"
        assert not draft["decision"]["blockers"]
        for fast in (True, False):
            result = call("brc_optimize", input=twin["input"], fast=fast)["structuredContent"]["result"]
            decision = result["decision"]
            assert decision["status"] == ("unscored" if fast else "passed")
            assert "review_transparency" in decision["advisories"]
            assert decision["visual_risks"] == result["selected"]["decisions"]["visual_risks"] == risks
        auto = call("brc_optimize", input=spec["input"])["structuredContent"]["result"]
        assert auto["selected"]["decisions"]["normal_transfer"] is False
        assert auto["visual"] == "coverage_control"
        assert auto["decision"]["status"] == "passed"
        assert auto["decision"]["active_visual"] == auto["visual"]
        assert not auto["decision"]["blockers"]

        checked = call("brc_optimize", input=spec["input"], multi_angle=True)
        assert checked["structuredContent"]["result"]["selected"]["multi_angle"]["passed"]
        named = dict(input=spec["input"], profile="field")
        expect_error("brc_optimize", "brc init", **named, plan=True)
        policy = work / "brc.json"
        budget = dict(triangles=5200, parts=11, texture_bytes=1310720, packet_bytes=3100000)
        policy.write_text(json.dumps(dict(version=1, profiles=dict(field=budget))), encoding="utf-8")
        expect_error("brc_optimize", "unknown profile", input=spec["input"], profile="missing")
        expect_error("brc_optimize", "omit unused", input=spec["input"], profile=None)
        expect_error("brc_optimize", "expected input", **named, target="roblox-mobile")
        runs_before = set((work / "runs").iterdir())
        plan = call("brc_optimize", **named, plan=True)["structuredContent"]["result"]
        assert set((work / "runs").iterdir()) == runs_before
        assert plan["decision"]["status"] == "planned"
        assert "visual_risks" not in plan["decision"]
        assert "jobs" not in plan["plan"] and plan["plan"]["route"]
        assert "import" in plan["plan"]["pending"]
        detailed = call("brc_optimize", **named, plan=True, full_plan=True)["structuredContent"]["result"]
        assert len(detailed["plan"]["jobs"]) == plan["plan"]["job_count"] > 0
        expect_error("brc_optimize", "requires plan", **named, full_plan=True)
        expect_error("brc_optimize", "boolean", **named, plan=True, full_plan=1)
        assert plan["policy"]["profile"] == "field" and plan["limits"]["triangles"] == 5200
        built = call("brc_optimize", **named)["structuredContent"]["result"]
        cli = run("optimize", spec["input"], "--profile", "field")
        assert built["policy"] == plan["policy"] == cli["policy"]
        assert built["limits"] == plan["limits"] == cli["limits"]
        assert built["selected"]["actual"] == cli["selected"]["actual"]
        assert (work / built["selected"]["glb"]).read_bytes() == (work / cli["selected"]["glb"]).read_bytes()
        run("verify", built["selected"]["glb"], "--sha256", cli["selected"]["glb_sha256"])
        checked = call("brc_optimize", **named, multi_angle=True)["structuredContent"]["result"]
        assert checked["limits"] == cli["limits"]
        assert checked["selected"]["multi_angle"]["passed"]
        policy.unlink()

        doctor = rpc("tools/call", {"name": "brc_doctor"})["result"]
        assert not doctor["isError"]
        for ref in ["../other.png", str(white)]:
            expect_error(
                "brc_fit_batch", "expected relative .png path without parent traversal",
                jobs=[spec, dict(spec, reference=ref)],
            )
        expect_error("brc_fit_blend", "expected relative .blend path", **spec)
        for text, code in [("{", -32700), ("a" * 66000, -32600)]:
            print(text, file=server.stdin, flush=True)
            reply = json.loads(server.stdout.readline())
            assert reply["error"]["code"] == code
        before = set((work / "runs").iterdir())
        for data in [
            dict(spec, input="../a.glb"),
            dict(spec, input=str(work / spec["input"])),
            dict(spec, input="x.blend"),
        ]:
            expect_error("brc_fit", glb_error, **data)
        planned = call("brc_fit", **spec, plan=True)
        assert not planned["isError"]
        assert set((work / "runs").iterdir()) == before
        batch = call("brc_fit_batch", jobs=[spec, spec])
        assert (
            not batch["isError"]
            and len(batch["structuredContent"]["result"]["fits"]) == 2
        )
        mixed = call("brc_fit_batch", jobs=[
            spec, dict(spec, reference=white.name), dict(spec, packet_bytes=1), twin
        ])
        assert mixed["isError"]
        assert json.loads(mixed["content"][0]["text"]) == mixed["structuredContent"]
        rows = mixed["structuredContent"]["result"]["fits"]
        assert [row["exit"] for row in rows] == [0, 1, 1, 0]
        decisions = [row["result"]["decision"] for row in rows]
        assert [d["status"] for d in decisions] == ["passed", "blocked", "blocked", "passed"]
        assert [d["blockers"] for d in decisions] == [[], ["visual"], ["resources"], []]
        assert decisions[0]["visual_risks"] == []
        assert decisions[3]["visual_risks"] == risks
        assert all("visual_risks" not in d for d in decisions[1:3])
        result = call("brc_fit", **spec)
        assert (
            not result["isError"]
            and json.loads(result["content"][0]["text"]) == result["structuredContent"]
        ), result
        assert (
            work / result["structuredContent"]["result"]["selected"]["module"]
        ).read_bytes() == module
        server.stdin.close()
    assert server.returncode == 0


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for kit checks")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check(Path(sys.argv[1]).resolve(strict=True), Path(temp))
    print("Agent kit, standalone parity, rejection, JSON Lines and MCP passed")
