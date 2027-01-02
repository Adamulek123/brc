"""Offline agent workflow regression. Uses an original two-face mesh and no packages."""

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from test_source import digest as sha, encode_glb, rgb_png
from test_worker import ask as worker_ask, mcp_server, text_worker


def png(color):
    row = color * (768 // len(color))
    return rgb_png(256, 256, [row] * 256)


def source(
    normals=None,
    seam=False,
    external=None,
    dead=False,
    bad=False,
    singular=False,
    tangent=False,
):
    """Two coplanar faces share one duplicated corner and one index, plus a loose vertex."""
    xyz = [
        (0.0, 0.0, 0.0),
        (1.0, 0.0, 0.0),
        (1.0, 1.0, 0.0),
        (0.0, 1.0, 0.0),
        (0.0, 0.0, 0.0),
        (3.0, 3.0, 1.0),
    ]
    uv = [(x, y) for x, y, z in xyz]
    if seam:
        uv[4] = (1.0, 1.0)
    idx = [0, 0, 0] if dead else [0, 1, 2, 4, 2, 3, 1, 1, 2]
    if bad:
        idx[0] = 45
    data = bytearray()
    views = []
    attrs = []

    def stream(spec, rows, kind, component):
        offset = len(data)
        for row in rows:
            data.extend(struct.pack("<" + spec, *row))
        attrs.append(
            {
                "bufferView": len(views),
                "componentType": component,
                "type": kind,
                "count": len(rows),
            }
        )
        views.append(
            {"buffer": 0, "byteLength": len(data) - offset, "byteOffset": offset}
        )
        return len(views) - 1

    attributes = {"POSITION": stream("3f", xyz, "VEC3", 5126)}
    attrs[0].update(min=[0, 0, 0], max=[3, 3, 1])
    attributes["TEXCOORD_0"] = stream("2f", uv, "VEC2", 5126)
    if normals is not None:
        attributes["NORMAL"] = stream("3f", [normals] * len(xyz), "VEC3", 5126)
    if tangent:
        tangents = [(1.0, 0.0, 0.0, 1.0)] * len(xyz)
        tangents[4] = (1.0, 0.0, 0.0, -1.0)
        attributes["TANGENT"] = stream("4f", tangents, "VEC4", 5126)
    primitive = {
        "attributes": attributes,
        "indices": stream("I", [(i,) for i in idx], "SCALAR", 5125),
    }
    scene = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [{"mesh": 0}, {"mesh": 0, "translation": [1, 0, 0]}],
        "meshes": [{"primitives": [primitive]}],
        "accessors": attrs,
        "buffers": [{"byteLength": len(data)}],
        "bufferViews": views,
    }
    if singular:
        scene["nodes"][0]["scale"] = [0.0, 1.0, 1.0]
    if external:
        scene.update(
            images=[{"uri": external}],
            textures=[{"source": 0}],
            materials=[{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        )
        primitive["material"] = 0
    return encode_glb(scene, data)


def assert_repaired(path, vertices, *, seam=False, tangent=False):
    raw = path.read_bytes()
    size = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20 : 20 + size])
    binary = raw[28 + size :]
    assert len(binary) == doc["buffers"][0]["byteLength"]

    def attr(i, spec):
        a = doc["accessors"][i]
        view = doc["bufferViews"][a["bufferView"]]
        start = view["byteOffset"]
        rows = list(
            struct.iter_unpack(spec, binary[start : start + view["byteLength"]])
        )
        assert len(rows) == a["count"]
        return rows

    p = doc["meshes"][0]["primitives"][0]
    assert attr(p["attributes"]["NORMAL"], "<3f") == [(0.0, 0.0, 1.0)] * vertices
    positions = attr(p["attributes"]["POSITION"], "<3f")
    uv = attr(p["attributes"]["TEXCOORD_0"], "<2f")
    assert len(positions) == len(uv) == vertices
    if tangent:
        assert [x[-1] for x in attr(p["attributes"]["TANGENT"], "<4f")] == [
            1,
            1,
            1,
            -1,
            1,
        ]
    indices = [i for (i,) in attr(p["indices"], "<I")]
    assert indices == [
        0,
        1,
        2,
        0 if vertices == 4 else 3,
        2,
        vertices - 1,
    ]
    corners = [(0, 0), (1, 0), (1, 1), (0, 0), (1, 1), (0, 1)]
    assert [positions[i] for i in indices] == [(x, y, 0) for x, y in corners]
    if seam:
        corners[3] = (1, 1)
    assert [uv[i] for i in indices] == corners


def check_doctor(exe, root):
    from kit import BRIDGE_FILES

    kit = root / "kit with spaces"
    temp = root / "temporary files"
    project = root / "asset project"
    for folder in (kit, temp, project):
        folder.mkdir()
    binary = Path(shutil.copy2(exe, kit / exe.name))
    sentinel = temp / "brc-doctor-preserve"
    sentinel.write_bytes(b"keep")
    policy = project / "brc.json"
    policy.write_bytes(b"malformed user policy")
    env = dict(
        os.environ,
        PATH="",
        BRC_ROOT=str(kit),
        BLENDER="no-such-blender",
        TMP=str(temp),
        TEMP=str(temp),
        TMPDIR=str(temp),
    )

    def run(*args, code=0):
        p = subprocess.run(
            [binary, *args, "--json"],
            env=env,
            cwd=project,
            capture_output=True,
            timeout=60,
            check=False,
        )
        reply = json.loads(p.stdout)
        assert p.returncode == reply["exit"] == code, reply
        assert list(temp.iterdir()) == [sentinel] and sentinel.read_bytes() == b"keep"
        assert policy.read_bytes() == b"malformed user policy"
        return reply["result"]

    quick = run("doctor")
    assert quick["probe"] is None and not quick["runs_write_tested"]
    assert not quick["blender_required"] and not quick["blender_executable_found"]
    assert not quick["blender_bridge"] and "BRC_ROOT" in quick["blender_advice"]
    caps = run("--capabilities")
    assert quick["probe_cli"] == caps["doctor"]["probe_cli"]
    assert "doctor" in caps["exits"]["1"]
    probe = run("doctor", "--probe")["probe"]
    assert probe["passed"] and probe["resource_passed"] and probe["visual_passed"]
    assert probe["actual"]["triangles"] == 1 and probe["verify"]["packet_valid"]
    assert len(probe["verify"]["module_sha256"]) == 64
    assert list(project.iterdir()) == [policy]

    (kit / "blender").mkdir()
    for name in BRIDGE_FILES:
        (kit / name).write_bytes(b"# discovery only")
    env["BLENDER"] = str(binary)
    complete = run("doctor")
    assert complete["blender_bridge"] and complete["blender_executable_found"]
    assert complete["blender_advice"] is None and not complete["blender_executed"]
    (kit / "blender/light_fit.py").write_bytes(b"")
    assert run("doctor")["blender_bridge_missing"] == ["light_fit.py"]

    env.update(TMP=str(sentinel), TEMP=str(sentinel), TMPDIR=str(sentinel))
    assert run("doctor")["gate_passed"]
    failed = run("doctor", "--probe", code=1)["probe"]
    assert not failed["passed"] and failed["error"] and failed["action"]
    blocked = project / "runs"
    blocked.write_bytes(b"user data")
    assert run("doctor", code=1)["runs_advice"]
    assert blocked.read_bytes() == b"user data"


def check_inspect_hints(root, ask):
    """The direct importer considers only the selected scene's bound materials."""
    import zlib

    raw = source((0, 0, 2), external="white.png")  # Normalizable, though not unit.
    end = 20 + struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20:end])
    binary = raw[end + 8:]
    mat = doc["materials"][0]
    pbr = mat["pbrMetallicRoughness"]
    attrs = doc["meshes"][0]["primitives"][0]["attributes"]

    def check(fmt, *codes):
        (root / "hint.glb").write_bytes(encode_glb(doc, binary))
        result = ask(op="inspect", input="hint.glb")
        hint = result["static_glb"]
        assert hint["recommended_format"] == fmt, hint
        assert hint["status"] == {"glb": "candidate", "module": "blocked", None: "unsupported"}[fmt]
        assert {b["code"] for b in hint["blockers"]} == set(codes), hint
        return result

    # Inactive geometry and an unreadable unused texture still have findings.
    doc["images"].append({"uri": "unused.png"})
    doc["materials"].append({"emissiveFactor": [1, 0, 0]})
    doc["meshes"].append({"primitives": [{"attributes": {"POSITION": 0}, "material": 1}]})
    doc["scenes"].append({"nodes": [2]})
    doc["nodes"].append({"mesh": 1})
    check(None, "missing_default_scene")
    doc["scene"] = 0
    report = check("glb")
    assert report["textures"]["rgba_bytes"] is None
    assert report["cost_drivers"]["largest_image"]["image"] == 0
    doc["scene"] = 1
    check(None, "missing_normals", "emission")

    # A strip still binds its image even though it contributes no triangles.
    primitives = doc["meshes"][0]["primitives"]
    primitives[0]["mode"] = 5
    inactive = check(None, "missing_normals", "emission")
    assert inactive["cost_drivers"]["largest_image"] is None
    doc["scene"] = 0
    strip = check(None, "unsupported_topology")
    assert strip["triangles"] == 0
    assert strip["cost_drivers"]["largest_image"] == report["cost_drivers"]["largest_image"]
    primitives.append({"attributes": attrs})
    mixed = check(None, "unsupported_topology")
    assert mixed["triangles"] == 4
    assert mixed["cost_drivers"]["largest_image"] == report["cost_drivers"]["largest_image"]
    primitives.pop()
    del primitives[0]["mode"]

    mat.update(alphaMode="BLEND", emissiveTexture={"index": 0})
    check("glb")
    pbr["baseColorFactor"] = [1, 1, 1, 0.9999]
    check("module", "transparency")
    mat["alphaMode"] = "MASK"
    pbr["baseColorFactor"][3] = 0.5
    check("glb")
    mat["alphaCutoff"] = 0.6
    check("module", "transparency")
    pbr["baseColorFactor"][3] = 1
    # tRNS adds an alpha plane even when the keyed color occurs nowhere.
    rgb = png(b"\xff" * 3)
    key = b"tRNS" + bytes(6)
    trns = struct.pack(">I", 6) + key + struct.pack(">I", zlib.crc32(key))
    (root / "key.png").write_bytes(rgb[:33] + trns + rgb[33:])
    doc["images"][0]["uri"] = "key.png"
    hint = check("module", "transparency")["static_glb"]
    assert hint["blockers"][0]["alpha_plane"]
    mat["alphaMode"] = "OPAQUE"
    check("glb")

    for ior in (0, 1, 1.5):
        mat["extensions"] = {"KHR_materials_ior": {"ior": ior}}
        check("glb")
    for ior in (-1, 0.5, "invalid", None):
        mat["extensions"] = {"KHR_materials_ior": {"ior": ior}}
        hint = check(None, "invalid_material_factor")["static_glb"]
        assert hint["blockers"][0]["factor"] == "ior"
    mat["alphaMode"] = "BLEND"
    mat["extensions"] = {"KHR_materials_ior": {"ior": 0.5}}
    check(None, "invalid_material_factor", "transparency")
    mat["alphaMode"] = "OPAQUE"

    mat["emissiveFactor"] = [1, 0, 0]
    mat["extensions"] = {
        "KHR_materials_transmission": {"transmissionFactor": 0.4},
        "KHR_materials_diffuse_transmission": {"diffuseTransmissionFactor": 0.1},
    }
    check("module", "transmission", "diffuse_transmission", "emission")
    mat["extensions"] = {"KHR_materials_emissive_strength": {"emissiveStrength": 0}}
    check("glb")
    attrs["TEXCOORD_1"] = attrs["TEXCOORD_0"]
    mat["occlusionTexture"] = {"index": 0, "texCoord": 1}
    check("glb")
    mat["normalTexture"] = mat.pop("occlusionTexture")
    check(None, "mixed_uv_sets")
    del mat["normalTexture"]
    doc["samplers"] = [{"wrapS": 33071}]
    doc["textures"][0]["sampler"] = 0
    check(None, "non_repeating_texture")
    del doc["textures"][0]["sampler"]
    doc["skins"] = [{"joints": [0]}]
    check(None, "animated")
    del doc["skins"]
    doc["nodes"][0]["extensions"] = {"EXT_mesh_gpu_instancing": {}}
    check(None, "gpu_instancing")
    del doc["nodes"][0]["extensions"]
    doc["extensionsUsed"] = ["KHR_materials_unlit"]
    check("glb")
    mat["extensions"]["KHR_materials_unlit"] = {}
    check(None, "unsupported_extension", "unsupported_material_extension")
    del mat["extensions"]["KHR_materials_unlit"]

    # Varying alpha on the loose vertex is ignored. Drawn vertices must agree.
    doc["images"][0]["uri"] = "white.png"
    mat["alphaMode"] = "BLEND"
    attrs["COLOR_0"] = len(doc["accessors"])
    doc["accessors"].append(dict(bufferView=len(doc["bufferViews"]), componentType=5121,
                                 type="VEC4", normalized=True, count=6))
    doc["bufferViews"].append(dict(buffer=0, byteOffset=len(binary), byteLength=24))
    binary += bytes([255] * 23 + [0])
    doc["buffers"][0]["byteLength"] = len(binary)
    check("glb")
    binary = binary[:-24] + bytes([255, 255, 255, 128] * 6)
    check("module", "transparency")
    binary = binary[:-24] + bytes([255] * 4) + binary[-20:]
    check(None, "varying_vertex_opacity")
    mat["alphaMode"] = "OPAQUE"
    check("glb")
    attrs["WEIGHTS_0"] = attrs.pop("COLOR_0")
    check(None, "joint_or_weight_attributes")


def exercise(exe, root):
    def cli(*args, code=0):
        result = subprocess.run(
            [exe, *args, "--json"],
            cwd=root,
            capture_output=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == code, result
        reply = json.loads(result.stdout)
        assert reply["exit"] == code, reply
        return reply["error"] if code == 2 else reply.get("result")

    check_doctor(exe, root)
    check_profiles(exe, root)
    (root / "white.png").write_bytes(png(b"\xff" * 3))
    (root / "black.png").write_bytes(png(b"\0" * 3))
    (root / "input.glb").write_bytes(source(external="white.png"))
    before = sha(root / "input.glb")
    doctor = cli("doctor")
    assert doctor["native_glb"]
    inspected = cli("inspect", "input.glb")
    assert inspected["static_glb"]["recommended_format"] is None
    assert inspected["static_glb"]["blockers"] == [
        {"code": "missing_normals", "mesh": 0, "primitive": 0}
    ]
    assert inspected["cost_drivers"] == {
        "largest_mesh": {"mesh": 0, "instances": 2, "triangles": 6},
        "largest_image": {"image": 0, "width": 256, "height": 256, "rgba_bytes": 256**2 * 4},
    }
    assert inspected["triangles"] == 6 and inspected["stored_triangles"] == 3
    assert inspected["textures"]["rgba_bytes"] == 256**2 * 4
    assert {i["code"] for i in inspected["issues"]} == {
        "missing_normals",
        "unreferenced_vertices",
        "zero_area_triangles",
    }
    assert inspected["repairable"] and inspected["source_sha256"] == before
    repaired = cli("repair", "input.glb", "--output", "clean.glb")
    assert repaired["after"]["static_glb"]["status"] == "candidate"
    assert repaired["after"]["triangles"] == 4 and not repaired["after"]["issues"]
    assert_repaired(root / "clean.glb", 4)
    cli("repair", "input.glb", "--output", "input.glb", code=2)
    cli("repair", "input.glb", "--output", "clean.glb", code=2)
    assert sha(root / "input.glb") == before
    assert sha(root / "clean.glb") == repaired["after"]["source_sha256"]
    same = cli("compare", "white.png", "white.png")
    assert same["metrics"]["iou"] == 1
    mismatch = cli("compare", "white.png", "black.png", code=1)
    assert not mismatch["gate_passed"]
    cli("compare", "black.png", "white.png", code=2)
    assert not (root / "runs").exists()
    with text_worker(exe, cwd=root) as worker:

        def ask(code=0, *, error=None, **data):
            return worker_ask(worker, data, code, error=error)

        check_inspect_hints(root, ask)
        for opts, code in [({"normals": (0, 0, 0)}, "invalid_normals"),
                           ({"normals": (0, 0, 1e-25)}, "invalid_normals"),
                           ({"normals": (0, 0, 1), "dead": True}, "empty_geometry")]:
            (root / "hint.glb").write_bytes(source(**opts))
            hint = ask(op="inspect", input="hint.glb")["static_glb"]
            assert hint["recommended_format"] is None and hint["blockers"][0]["code"] == code
        inspection = ask(op="inspect", input="input.glb")
        assert inspection == inspected
        for opts, count in [
            ({"seam": True}, 5),
            ({"normals": (0, 0, 0)}, 4),
            ({"normals": (0, 0, 1)}, 4),
            ({"normals": (0, 0, 1), "tangent": True}, 5),
        ]:
            (root / "source.glb").write_bytes(source(**opts))
            ask(op="repair", input="source.glb", output="good.glb")
            assert_repaired(
                root / "good.glb", count,
                seam=opts.get("seam", False), tangent=opts.get("tangent", False),
            )
            (root / "good.glb").unlink()
        for raw in [
            source(bad=True),
            source(dead=True),
            source(tangent=True),
            source(external="../white.png"),
            source()[:-1],
            source() + b"suffix",
            b"",
        ]:
            (root / "source.glb").write_bytes(raw)
            ask(2, op="repair", input="source.glb", output="bad.glb")
            assert not (root / "bad.glb").exists()
        ask(2, op="doctor", input="input.glb")
        ask(2, op="doctor", probe=True)
        ask(2, op="repair", input="input.glb", output="no.glb", extra=True)
        assert not (root / "no.glb").exists()
        (root / "missing.glb").write_bytes(
            source(external="missing.png", singular=True)
        )
        missing = ask(op="inspect", input="missing.glb")
        assert missing["textures"]["external_failures"] == [
            {"index": 0, "uri": "missing.png", "code": "missing_image"}
        ]
        assert {b["code"] for b in missing["static_glb"]["blockers"]} == {
            "missing_image", "missing_normals", "singular_transform"
        }
        issues = missing["issues"]
        assert {"singular_transform", "missing_image"} <= {x["code"] for x in issues}
        job = {
            "name": "control",
            "input": "clean.glb",
            "direct_glb": True,
            "lods": 5,
            "atlas_size": 64,
        }
        full = ask(**job)
        path = root / full["game_module"]
        actual = ask(op="verify", input=full["game_module"], sha256=sha(path))
        assert actual["packet_sha256"] == full["studio_key"].split("-")[-1]
        assert actual["packet_bytes"] == full["packet_bytes"]
        assert actual["texture_rgba_bytes"] == full["texture_rgba_bytes"]
        assert actual["triangles"] == full["triangles"]
        verified = cli("verify", path)
        assert verified == dict(actual, expected_sha256=None)
        assert actual["duration_seconds"] == 0 and actual["sampled_poses"]["changed_intervals"] == 0
        pin = sha(path)
        entry = dict(path=full["game_module"], sha256=pin.upper())
        (root / "bad.rbxmx").write_bytes(b"broken")
        place = root / "préview [1].rbxlx"
        made = cli("preview", path, "--output", place, "--freeze-static")
        assert made["output"] == str(place)
        assert made["module_sha256"] == pin and not made["studio_opened"]
        assert b"local freezeStatic = true" in place.read_bytes()
        assert path.read_bytes()[len(b'<roblox version="4">'):-len(b"</roblox>")] in place.read_bytes()
        existing = sha(place)
        cli("preview", path, "--output", place, code=2)
        cli("preview", "bad.rbxmx", code=2)
        assert not (root / "bad.rbxlx").exists() and sha(place) == existing
        if sys.platform != "win32":
            # POSIX permits paths that cannot round-trip through a JSON string.
            invalid = root / "preview-\udcff.rbxmx"
            invalid.write_bytes(path.read_bytes())
            before_files = set(root.iterdir())
            for args in [(path, "--output", invalid.with_suffix(".rbxlx")), (invalid,)]:
                assert "output path must be UTF-8" in cli("preview", *args, code=2)
                assert set(root.iterdir()) == before_files
        manifest = root / "approved.json"
        manifest.write_text(json.dumps(dict(
            good=entry, missing=dict(entry, path="lost.rbxmx"),
            invalid=dict(entry, path="bad.rbxmx"), wrong=dict(entry, sha256="0" * 64),
        )))
        audit = cli("handoff", manifest, "--verdicts-out", "report.json", code=1)
        assert json.loads((root / "report.json").read_bytes()) == audit["verdicts"]
        cli("handoff", manifest, "--verdicts-out", "report.json", code=2)
        cli("handoff", manifest, "--verdicts-out", "../unsafe.json", code=2)
        assert json.loads((root / "report.json").read_bytes()) == audit["verdicts"]
        assert audit["verdicts"] == dict(good="ok", missing="missing", invalid="corrupt", wrong="swapped")
        assert audit["items"]["good"]["packet_bytes"] == actual["packet_bytes"]
        # A shared module still has independent identity and budget verdicts per SKU.
        wrong = dict(entry, sha256="0" * 64)
        manifest.write_text(json.dumps(dict(a=wrong, b=entry, c=wrong, d=entry)))
        repeated = cli("handoff", manifest, "--packet-bytes", str(actual["packet_bytes"] - 1), code=1)
        assert repeated["verdicts"] == dict(a="swapped", b="over_budget", c="swapped", d="over_budget")
        items = repeated["items"]
        assert items["a"] == items["c"] == audit["items"]["wrong"]
        assert items["b"] == items["d"] == dict(
            audit["items"]["good"], status="over_budget", excess={"packet_bytes": 1}
        )
        manifest.write_text(json.dumps(dict(good=entry, second=entry)))
        options = ("handoff", manifest, "--search", "runs", "--stage", "shipment", "--deduplicate")
        assert cli(*options, "--revoke", pin)["verdicts"] == dict(good="revoked", second="revoked")
        assert not list((root / "shipment").iterdir())
        limited = cli(*options, "--module-bytes", str(path.stat().st_size - 1), code=1)
        assert limited["items"]["good"]["excess"] == {"module_bytes": 1}
        assert cli(*options)["verdicts"] == dict(good="ok", second="duplicate")
        assert cli(*options)["items"]["good"]["stage"] == "verified_existing"
        dest = root / "shipment/good.rbxmx"
        recalled = cli(*options, "--revoke", pin, code=1)
        assert not recalled["gate_passed"] and sha(dest) == pin
        assert recalled["verdicts"] == dict(good="revoked_staged", second="revoked")
        dest.write_bytes(b"stale")
        assert cli(*options, "--exclude", "second", code=1)["verdicts"]["good"] == "stage_failed"
        assert dest.read_bytes() == b"stale"
        cli(*options, "--search", "../warehouse", code=2)
        manifest.write_text('{"a":{},"a":{}}')
        cli("handoff", manifest, code=2)
        mismatch = ask(1, op="verify", input=full["game_module"], sha256="0" * 64)
        assert not mismatch["gate_passed"]
        for invalid in [None, "", "z" * 64]:
            ask(2, op="verify", input=full["game_module"], sha256=invalid)
        raw = path.read_bytes()
        for old, new in [
            (b"runtimeOnly=true", b"runtimeOnly=false"),
            (b"</roblox>", b"</roblox>!"),
            (b"model/1-", b"model/1-0"),
        ]:
            assert old in raw
            (root / "broken.rbxmx").write_bytes(raw.replace(old, new, 1))
            ask(2, op="verify", input="broken.rbxmx")
        # Exercise integrity and semantic validation separately.
        old, new = b'"version":1', b'"version":2'
        packet = (root / full["evidence"] / "model/1.json").read_bytes()
        assert old in packet
        changed = raw.replace(old, new, 1)
        broken = root / "broken.rbxmx"
        broken.write_bytes(changed)
        ask(2, op="verify", input=broken.name, error="packet SHA-256 mismatch")
        digest = hashlib.sha256(packet.replace(old, new, 1)).hexdigest()
        broken.write_bytes(changed.replace(actual["packet_sha256"].encode(), digest.encode(), 1))
        ask(2, op="verify", input=broken.name, error="invalid scene packet")
        # A nonuniform map must cross the 180k XML property boundary.
        (root / "gradient.png").write_bytes(png(bytes(range(256))))
        (root / "large.glb").write_bytes(source((0, 0, 1), external="gradient.png"))
        large = ask(**dict(job, name="large", input="large.glb", atlas_size=256))
        module = large["game_module"]
        large_check = ask(op="verify", input=module)
        assert large_check["packet_bytes"] == large["packet_bytes"] > 180_000
        packet_digest = sha(root / large["evidence"] / "model/1.json")
        assert large_check["packet_sha256"] == packet_digest
        wrong_pin = ask(1, op="verify", input=module, sha256=packet_digest)
        assert large_check["decision"]["status"] == "passed"
        assert wrong_pin == dict(
            large_check, expected_sha256=packet_digest, gate_passed=False,
            decision=dict(
                large_check["decision"], status="blocked", next={"action": "withhold"},
                checks=dict(large_check["decision"]["checks"], files=False),
            ),
        )
        raw = (root / module).read_bytes()
        chunk = b'<string name="Name">1</string>'
        assert chunk in raw
        (root / "wrong-part.rbxmx").write_bytes(
            raw.replace(chunk, chunk.replace(b"1", b"2"), 1)
        )
        ask(2, op="verify", input="wrong-part.rbxmx")
        fit = ask(
            1,
            fit={
                "input": "clean.glb",
                "triangles": 64,
                "texture_bytes": 0,
                "packet_bytes": 1,
            },
        )
        (root / "miss.json").write_text(json.dumps({"result": fit, "exit": 1}))
        miss = ask(op="explain", input="miss.json")
        assert "texture_rgba_bytes" in {x["code"] for x in miss["actions"]}
        for budget_only in (True, False):
            passing = ask(
                brief=True,
                fit={
                    "input": "clean.glb",
                    "triangles": 64,
                    "texture_bytes": 1310720,
                    "packet_bytes": 2000000,
                    "budget_only": budget_only,
                },
            )
            selected = passing["selected"]
            assert selected["module"]
            (root / "pass.json").write_text(json.dumps(passing))
            explained = ask(op="explain", input="pass.json")
            assert explained["reported_gate"] is (None if budget_only else True)
            assert explained["actions"][0]["code"] == (
                "unscored" if budget_only else "verified_fit"
            )
            verified = ask(op="verify", input=selected["module"])
            assert verified["packet_valid"]
        diagnostic = {
            "fit": True,
            "gate_passed": False,
            "candidates": [
                {
                    "visual_passed": False,
                    "metrics": {"iou": 0.8, "color": 0.01},
                    "coverage": {"iou": mask},
                }
                for mask in (0.7, 0.98)
            ],
        }
        (root / "coverage.json").write_text(json.dumps(diagnostic))
        notes = ask(op="explain", input="coverage.json")
        assert notes["visual_misses"] == 2
        assert {a["code"]: a["count"] for a in notes["actions"]} == {
            "iou": 2,
            "coverage_loss": 1,
            "lit_mask_difference": 1,
        }
        manifest = cli("explain", "runs/control/manifest.json")
        assert manifest["actions"][0]["code"] == "unscored"
        doctor = ask(op="doctor")
        assert doctor["blender_executed"] is False
    with mcp_server(exe, root) as rpc:
        tools = {t["name"]: t for t in rpc("tools/list")["tools"]}
        for name in ("doctor", "inspect", "compare", "explain", "repair", "verify"):
            assert f"brc_{name}" in tools

        def call(name, code=0, **args):
            reply = rpc("tools/call", {"name": "brc_" + name, "arguments": args})[
                "structuredContent"
            ]
            assert reply["exit"] == code, reply
            return reply.get("result")

        assert not tools["brc_handoff"]["annotations"]["readOnlyHint"]
        assert tools["brc_handoff"]["inputSchema"]["required"] == ["manifest"]
        approved = dict(item=dict(path=full["game_module"], sha256=sha(root / full["game_module"])))
        (root / "signed.json").write_text(json.dumps(approved))
        for bad in (dict(manifest="../signed.json"), dict(manifest=str(root / "signed.json")),
                    dict(stage="no-search"), dict(search=[]), dict(search=["../runs"]),
                    dict(search=["runs"], stage="../escape"), dict(verdicts_out="../escape.json"),
                    dict(search=["runs"], stage="pickup", verdicts_out="no.json"),
                    dict(stage=None), dict(unknown=True)):
            call("handoff", 2, **{"manifest": "signed.json", **bad})
        assert not (root / "pickup").exists() and not (root / "no.json").exists()
        checked = call("handoff", manifest="signed.json", verdicts_out="checked.json")
        assert checked["verdicts"] == json.loads((root / "checked.json").read_bytes()) == {"item": "ok"}
        call("handoff", 2, manifest="signed.json", verdicts_out="checked.json")
        staged = call("handoff", manifest="signed.json", search=["runs"], stage="pickup")
        assert staged["items"]["item"]["stage"] == "copied"
        recalled = call("handoff", 1, manifest="signed.json", search=["runs"],
                        stage="pickup", revoke=[approved["item"]["sha256"]])
        assert not recalled["gate_passed"] and recalled["verdicts"] == {"item": "revoked_staged"}
        assert sha(root / "pickup/item.rbxmx") == approved["item"]["sha256"]
        inspection = call("inspect", input="input.glb")
        assert inspection == inspected
        result = call("repair", input="input.glb", output="mcp.glb")
        assert result["after"] == repaired["after"]
        call("repair", 2, input="input.glb", output="../escape.glb")
        call("inspect", 2, input=str(root / "input.glb"))
        verified = call("verify", input=full["game_module"])
        assert verified["packet_valid"]
        call("compare", 1, input="white.png", other="black.png")
        call("explain", input="miss.json")


def check_profiles(exe, root):
    from test_kit import runner

    project = root / "policies" / "asset project"
    project.mkdir(parents=True)
    # A parent policy supplies the init defaults but must never be inherited.
    defaults = runner(exe, project.parent)("init")["policy"]["profiles"]
    config = project / "brc.json"
    run = runner(exe, project)
    assert "profiles" in run("--capabilities")["operations"]

    def snapshot():
        return {
            p.name: (p.lstat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in project.iterdir()
        }

    with text_worker(exe, project) as worker, mcp_server(exe, project) as rpc:
        tool = next(t for t in rpc("tools/list")["tools"] if t["name"] == "brc_profiles")
        assert tool["annotations"]["readOnlyHint"] and not tool["inputSchema"].get("required")

        def check(source=None, profiles=None):
            before = snapshot()
            code = 2 if source is None else 0
            cli = run("profiles", code=code)
            result = worker_ask(worker, {"op": "profiles"}, code)
            call = rpc("tools/call", {"name": "brc_profiles", "arguments": {}})
            reply = call["structuredContent"]
            assert reply["exit"] == code and call["isError"] is bool(code), call
            diagnosis = worker_ask(worker, {"op": "doctor"})["project_policy"]
            expected = {None: "invalid", "builtin": "absent", "brc.json": "valid"}
            assert diagnosis["status"] == expected[source]
            assert diagnosis["profile_count"] == (len(profiles) if source == "brc.json" else 0)
            assert "Hero Prop" not in json.dumps(diagnosis)
            if code:
                assert "brc profiles" in diagnosis["advice"]
                assert cli["error"] and reply["error"] and result is None
            else:
                assert cli == result == reply["result"]
                assert cli["op"] == "profiles" and cli["source"] == source, cli
                assert cli["profiles"] == profiles, cli
            assert snapshot() == before

        check("builtin", defaults)
        named = {"Hero Prop": defaults["hero"], "tiny": dict(defaults["tight"], texture_bytes=0)}
        raw = json.dumps(dict(version=1, profiles=named)).encode()
        config.write_bytes(raw)
        check("brc.json", named)
        duplicate = b'{"version":1,' + raw[1:]
        for bad in (b"{", b'{"version":1,"profiles":{}}', duplicate, raw.ljust(65537)):
            config.write_bytes(bad)
            check()
        config.unlink()
        check("builtin", defaults)

        outside = project.parent / "brc.json"
        try:
            config.symlink_to(outside)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:  # Windows symlink privilege
                raise
            import _winapi

            target = project.parent / "redirect"
            target.mkdir()
            _winapi.CreateJunction(str(target), str(config))
            check()
            target.rmdir()
        else:
            check()
            outside.unlink()
        check()  # A dangling link is not a missing policy.


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for automation checks")
    work = Path(".local/agent28")
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as directory:
        exercise(Path(sys.argv[1]).resolve(), Path(directory).resolve())
    print("Agent automation checks passed")
