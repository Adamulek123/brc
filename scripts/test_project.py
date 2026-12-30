"""Exercise policies and safe cleanup in a disposable, offline workspace."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from test_kit import fixture, runner


def check_variants(exe, work):
    import xml.etree.ElementTree as ET
    from test_pack import grid

    run = runner(exe, work)
    assert run("--capabilities")["variants"]["experimental"]
    root = work / "props"
    (root / "nested").mkdir(parents=True)
    source = root / "lamp.glb"
    fixture(source)
    fixture(root / "nested/lamp.glb")
    plan = run("variants", "props", "--plan")
    assert len(plan["assets"]) == 2 and "directory" not in plan and plan["gate_passed"] is None
    long_name = "Alarm-Clock sample " + "x" * 36 + ".glb"
    fixture(root / long_name)
    slug = Path(long_name).stem[:48].replace(" ", "_")
    expected = f"{slug}_{hashlib.sha256(long_name.encode()).hexdigest()[:12]}"
    assert expected in run("variants", "props", "--plan")["assets"]
    assert expected in run("variants", f"props/{long_name}", "--plan")["assets"]
    (root / long_name).unlink()
    assert "nondecreasing" in run("variants", "props", "--low", "hero", code=2)["error"]
    assert not (work / "runs").exists()
    result = run("variants", "props")
    assert result["assets"].keys() == plan["assets"].keys()
    assert result["fits"] == result["unique_models"] == 1
    dest = work / result["directory"]
    assert json.loads((dest / "variants.json").read_bytes()) == result
    (model,) = (dest / "Import").glob("*.glb")
    script = ET.parse(dest / "BRCQuality.rbxmx").findtext(".//ProtectedString")
    studio = Path(__file__).resolve().parents[1] / "studio"
    assert script.endswith((studio / "Quality.luau").read_text(encoding="utf-8"))
    menu = "QualityMenu.client.luau"
    assert (dest / menu).read_text(encoding="utf-8") == (studio / menu).read_text(encoding="utf-8")
    for key, asset in result["assets"].items():
        assert key in script
        for tier in ("Low", "Medium", "High"):
            row = asset["tiers"][tier]
            assert model.stem == row["model"] and model.stem in script
            assert row["sha256"] == hashlib.sha256(model.read_bytes()).hexdigest()
    run("verify", str(model), "--sha256", row["sha256"])
    repeated = run("variants", "props/lamp.glb")
    (same_id,) = repeated["assets"]
    assert result["assets"][same_id]["source"] == "lamp.glb"
    assert repeated["assets"][same_id]["tiers"]["Low"]["model"] == model.stem

    policy = run("init")["policy"]
    config = work / "brc.json"
    # Real reductions and duplicate paths. Pin output to the native profile fits.
    source.write_bytes(grid(64))
    (root / "nested/lamp.glb").write_bytes(source.read_bytes())
    detailed = run("variants", "props")
    assert detailed["fits"] == detailed["unique_models"] == 3
    folder = work / detailed["directory"] / "Import"
    first, second = detailed["assets"].values()
    assert first["tiers"] == second["tiers"]
    for tier, profile in detailed["profiles"].items():
        selection = run("optimize", "props/lamp.glb", "--profile", profile, "--format", "glb", "--brief")["selected"]
        row = first["tiers"][tier]
        assert row["sha256"] == selection["glb_sha256"] and row["actual"] == selection["actual"]
        assert row["issue_counts"] == selection["issue_counts"]
        assert row["material_blocker_count"] == selection.get("material_blocker_count")
        for key, limit in detailed["limits"][tier].items():
            cost = {"parts": "mesh_parts", "texture_bytes": "texture_rgba_bytes"}.get(key, key)
            assert row["actual"][cost] <= limit
        run("verify", str(folder / (row["model"] + ".glb")), "--sha256", row["sha256"])
    assert run("optimize", "props/lamp.glb")["selected"]["glb_sha256"] == first["tiers"]["High"]["sha256"]
    fixture(source)
    fixture(root / "nested/lamp.glb")
    for key, cap in policy["profiles"]["tight"].items():
        invalid = json.loads(json.dumps(policy))
        invalid["profiles"]["compact"][key] = cap + 1
        config.write_text(json.dumps(invalid))
        assert "nondecreasing" in run("variants", "props", "--plan", code=2)["error"]
    policy["profiles"]["unused"] = dict(policy["profiles"]["standard"], triangles=15)
    config.write_text(json.dumps(policy))
    assert "unused" in run("variants", "props", "--plan", code=2)["error"]
    del policy["profiles"]["unused"]
    policy["profiles"]["compact"]["packet_bytes"] = 1
    config.write_text(json.dumps(policy), encoding="utf-8-sig")
    fixture(root / "glass.glb", alpha=True)
    (root / "bad.glb").write_bytes(b"bad")
    mixed = run("variants", "props", code=1)
    rows = {r["source"]: r for r in mixed["assets"].values()}
    assert "opaque" in rows["glass.glb"]["error"] and rows["bad.glb"]["error"]
    assert mixed["unique_models"] == 1 and not mixed["gate_passed"]
    low = rows["lamp.glb"]["tiers"]["Low"]
    assert low["rejected"] and low["fallback"] is None and "model" not in low
    assert low["diagnosis"]["action"] == low["next"]
    assert rows["lamp.glb"]["tiers"]["Medium"]["model"]
    assert len(list((work / mixed["directory"] / "Import").glob("*.glb"))) == 1
    run("variants", "props", "--low", "invalid", code=2)
    assert model.is_file()
    (root / "review.blend").touch()
    planned = run("variants", "props", "--plan", code=1)
    review = next(row for row in planned["assets"].values() if row["source"] == "review.blend")
    assert "individually" in review["next"] and "tiers" not in review
    for i in range(60):
        fixture(root / f"copy{i}.glb")
    assert "exceeds 64 models" in run("variants", "props", "--plan", code=2)["error"]


def check_refusal_reuse(exe, work):
    from test_fit_recovery import check_interrupted_probe
    from test_normal_fit import relief

    run = runner(exe, work)
    assets = work / "copies"
    assets.mkdir()
    relief(assets)
    original = assets / "fan.glb"
    twin = assets / "second.GLB"
    twin.write_bytes(original.read_bytes())
    limits = dict(triangles=1024, parts=12, texture_bytes=1310720, packet_bytes=8000)
    (work / "brc.json").write_text(json.dumps(dict(version=1, profiles=dict(standard=limits))))
    spec = dict(op="optimize", input="copies", format="module", probe_recovery=True)
    report = run("-", request=spec, code=1)
    first, second = report["assets"]
    assert report["fit_calls"] == 1 and report["summary"]["failed"] == 2
    assert second["reused_from"] == first["path"] and not list(work.rglob("*.rbxmx"))
    fit = second["fit"]
    assert fit["selected"] is None and fit["input"] == second["input"]
    assert fit["ms"] is None and fit["recovery"]["ms"] is None
    assert fit["control"] == first["fit"]["control"]
    assert fit["candidates"] == first["fit"]["candidates"]
    assert fit["recovery"]["trials"] == first["fit"]["recovery"]["trials"]
    for row in (first, second):
        assert row["fit"]["recovery"]["retry"]["fit"]["input"] == row["input"]
    original.unlink()
    replay = run("-", request=fit["recovery"]["retry"])["selected"]
    assert replay["actual"] == fit["recovery"]["smallest_tested_pass"]["actual"]
    assert run("verify", replay["module"])["packet_valid"]

    check_interrupted_probe(run, work)
    for path in (original, twin):
        path.write_bytes((work / "dark.glb").read_bytes())
    interrupted = run("optimize", "copies", "--probe-recovery", code=1)
    assert interrupted["fit_calls"] == 2
    for row in interrupted["assets"]:
        assert "reused_from" not in row and row["fit"]["recovery"]["probe_error"]


def check_mixed_texture_budget(exe, work):
    from test_source import rgb_png, triangle

    run = runner(exe, work)
    assets = work / "assets"
    assets.mkdir()
    (assets / "color.glb").write_bytes(triangle())
    (assets / "rough.glb").write_bytes(triangle(multiple=True))
    # Vary green only. The second material also reads it as roughness.
    gradient = rgb_png(2, 1, [bytes([180, 80, 150, 180, 180, 150])])
    for name in ("foo.png", "bar.png", "unused.png"):
        (assets / name).write_bytes(gradient)
    args = ("optimize", "assets", "--target", "roblox-mobile", "--format", "module", "--brief")
    limits = run(*args, "--plan")["limits"]
    for cap, code in ((12308, 0), (12307, 1)):
        (work / "caps.json").write_text(json.dumps(dict(limits, texture_bytes=cap)))
        report = run(*args, "--combined", "caps.json", code=code)
        if code:
            assert report["status"] == "blocked" and report["resource_passed"] is False
            continue
        assert report["gate_passed"] and report["actual"]["texture_bytes"] == cap
        for row, expected in zip(report["assets"], (4108, 8200), strict=True):
            module = row["fit"]["selected"]["module"]
            assert run("verify", module)["texture_rgba_bytes"] == expected


def check_directory_formats(exe, work):
    from test_worker import ask, text_worker

    run = runner(exe, work)
    assets = work / "assets"
    assets.mkdir()
    fixture(assets / "glass.glb", alpha=True)
    fixture(assets / "prop.glb")
    args = ("optimize", "assets", "--target", "roblox-mobile", "--brief")
    caps = run("--capabilities")["optimize"]
    assert caps["directory"]["format"]["enum"] == caps["format"]["enum"]
    assert caps["directory"]["format"]["default"] == caps["format"]["default"] == "auto"
    assert run("optimize", "assets", "--plan")["requested_format"] == "auto"
    assert run(*args, "--format", "auto", "--plan") == run(*args, "--plan")
    for fmt in ("glb", "auto"):
        plan = run(*args, "--format", fmt, "--plan")
        assert plan["requested_format"] == fmt and plan["status"] == "planned"
        for row in plan["assets"]:
            assert row["fit"]["format"] == fmt and "format_reason" not in row["fit"]
            assert row["fit"].get("selected") is None
    assert not (work / "runs").exists()

    strict = run(*args, "--format", "glb", "--out", "blocked", code=2)
    assert not (work / "blocked").exists()
    glass, prop = strict["assets"]
    assert strict["status"] == "blocked" and strict["actual"] is None
    assert glass["status"] == "failed" and "transparency" in glass["error"]
    assert prop["fit"]["selected"]["glb"] and not list(work.rglob("*.rbxmx"))

    spec = dict(op="optimize", input="assets", target="roblox-mobile")
    with text_worker(exe, work) as worker:
        mixed = ask(worker, spec)
        assert mixed["requested_format"] == "auto" and mixed["status"] == "ready"
        glass, prop = (row["fit"] for row in mixed["assets"])
        assert glass["format"] == "module" and "transparency" in glass["format_reason"]
        assert prop["format"] == "glb" and "format_reason" not in prop
        assert run("verify", glass["selected"]["module"])["packet_valid"]
        glb = prop["selected"]
        verified = run("verify", glb["glb"], "--sha256", glb["glb_sha256"])
        assert verified["glb_bytes"] == glb["glb_bytes"]
        assert mixed["actual"]["packet_bytes"] == sum(
            fit["selected"]["actual"]["packet_bytes"] for fit in (glass, prop)
        )

        totals = work / "caps.json"
        totals.write_text(json.dumps(dict(mixed["limits"], packet_bytes=0)))
        denied = ask(worker, dict(spec, combined=totals.name), code=1)
        assert denied["status"] == "blocked" and denied["resource_passed"] is False
        assert denied["rounds"][0]["violations"] == ["packet_bytes"]
        for row, fmt in zip(denied["assets"], ("module", "glb"), strict=True):
            assert row["initial"][fmt] and row["fit"]["format"] == fmt
            assert row["fit"]["selected"] is None and row["limits"]["packet_bytes"] == 0


def check_directory(exe, work):
    from test_folder_cache import check as check_folder_cache
    from test_grouped import check as check_grouped
    from test_pack import grid
    from test_source import encode_glb, png, triangle
    from test_worker import ask, text_worker

    with tempfile.TemporaryDirectory(dir=work) as fresh:
        check_directory_formats(exe, Path(fresh))
    with tempfile.TemporaryDirectory(dir=work) as fresh:
        check_folder_cache(exe, Path(fresh))
    with tempfile.TemporaryDirectory(dir=work) as fresh:
        check_grouped(exe, Path(fresh))

    run = runner(exe, work)
    args = ("optimize", "./assets", "--target", "roblox-mobile", "--brief")
    assets = work / "assets"
    assets.mkdir()
    run(*args, "--plan", code=2)
    assert run("--capabilities")["optimize"]["directory"]["max_models"] == 64
    # Manual-only directories never reach the individual fit option checks.
    placeholder = assets / "placeholder.blend"
    placeholder.touch()
    assert "manual review required for placeholder.blend" in run("audit", "assets", code=2)["error"]
    directory = dict(op="optimize", input="assets", target="roblox-mobile")
    conflict = dict(directory, fast=True, multi_angle=True)
    for plan_only in (False, True):
        error = run("-", request=dict(conflict, plan=plan_only), code=2)["error"]
        assert "fast" in error and "multi_angle" in error
    placeholder.unlink()
    # These images pass glTF document validation but Image::source would panic.
    bad = assets / "broken.glb"
    for image, missing in (({}, "URI"), ({"bufferView": 0}, "MIME type")):
        bad.write_bytes(encode_glb({
            "asset": {"version": "2.0"}, "images": [image], "buffers": [{"byteLength": 4}],
            "bufferViews": [{"buffer": 0, "byteLength": 4}],
        }, bytes(4)))
        reason = f"invalid GLB structure: missing image {missing}"
        error = run("audit", "assets", code=2)["error"]
        assert bad.name in error and reason in error
        (failed,) = run("variants", "assets", "--plan", code=1)["assets"].values()
        assert failed["source"] == bad.name and reason in failed["error"] and "tiers" not in failed
        for command in ("optimize", "watch"):
            (row,) = run(command, "assets", "--plan", code=2)["assets"]
            assert row["path"] == bad.name and reason in row["error"]
    bad.unlink()
    for name, color in [("c", 210), ("b", 50), ("a", 210)]:
        folder = assets / name
        folder.mkdir()
        (folder / "tile.GLB").write_bytes(triangle())
        (folder / "foo.png").write_bytes(png(color, 120, 80))
    with text_worker(exe, work) as worker:
        ask(worker, conflict, code=2, error="multi_angle")
        assert ask(worker, dict(directory, plan=True, fast=True))["status"] == "planned"
        assert ask(worker, dict(directory, plan=True, multi_angle=True))["status"] == "planned"
    totals = work / "caps.json"
    shared = (*args, "--combined", totals.name)
    plan = run(*args, "--plan")
    assert plan == run(*args, "--plan")
    assert plan["actual"] is None and plan["gate_passed"] is None
    assert plan["combined"] == plan["limits"] and plan["status"] == "planned"
    a, b, c = plan["assets"]
    assert [a["path"], b["path"], c["path"]] == ["a/tile.GLB", "b/tile.GLB", "c/tile.GLB"]
    assert c["duplicate_of"] == a["path"] and "duplicate_of" not in b
    assert a["source_sha256"] == b["source_sha256"]
    assert a["external_images"] != b["external_images"]
    for raw in ['{"parts":1,"parts":2}', '[]', '{}',
                json.dumps(dict(plan["limits"], weights={"no.glb": 3})),
                json.dumps(dict(plan["limits"], weights={a["path"]: 101}))]:
        totals.write_text(raw)
        run(*shared, "--plan", code=2)
    run(*args, "--reference", "x.png", code=2)
    run("optimize", a["input"], "--target", "roblox-mobile", "--combined", totals.name, code=2)
    outside = work / "outside"
    outside.mkdir()
    for link in (assets / "link", work / "runs"):
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outside), str(link))
        else:
            link.symlink_to(outside, target_is_directory=True)
        try:
            run(*args, "--plan", code=2)
            run("variants", "assets", code=2)
            assert not list(outside.iterdir())
        finally:
            if os.name == "nt":
                link.rmdir()
            else:
                link.unlink()
    assert not (work / "runs").exists()
    variants = run("variants", "assets")
    assert variants["fits"] == variants["unique_models"] == 2
    assert len({asset["tiers"]["Low"]["model"] for asset in variants["assets"].values()}) == 2
    inventory = run("audit", "assets")["assets"]
    assert len({row["content_sha256"] for row in inventory}) == 2
    ids = {row["path"]: row["id"] for row in inventory}
    assert ids == {row["source"]: key for key, row in variants["assets"].items()}
    result = run(*args, "--format", "module")
    assert result["requested_format"] == "module"
    assert result["fit_calls"] == 2 and result["summary"]["ready"] == 3
    assert result["gate_passed"] and result["resource_passed"]
    assert result["assets"][2]["reused_from"] == a["path"]
    selected = [r["fit"]["selected"] for r in result["assets"]]
    assert selected[0]["module"] == selected[2]["module"] != selected[1]["module"]
    for item in selected[:2]:
        run("verify", item["module"])
    costs = result["actual"]
    assert costs["triangles"] == costs["parts"] == 3
    for name, key in [("texture_bytes", "texture_rgba_bytes"), ("packet_bytes", "packet_bytes")]:
        assert costs[name] == sum(s["actual"][key] for s in selected)
    exported = run(*args, "--format", "glb", "--out", "Import")
    delivery = exported["delivery"]
    assert delivery["sources"] == ids
    assert delivery["files"] == 2 and len(delivery["sources"]) == 3
    assert len(list((work / "Import").glob("*.glb"))) == 2
    for row in exported["assets"]:
        dest = delivery["items"][delivery["sources"][row["path"]]]
        assert dest["sha256"] == row["fit"]["selected"]["glb_sha256"]
    assert run("handoff", delivery["manifest"])["gate_passed"]
    assert exported["actual"] == costs and exported["fit_calls"] == 2
    first, other, copy = exported["assets"]
    assert copy["reused_from"] == first["path"] and copy["fit"]["ms"] is None
    assert first["fit"]["selected"] == copy["fit"]["selected"]
    assert first["fit"]["selected"]["glb_sha256"] != other["fit"]["selected"]["glb_sha256"]
    for row in exported["assets"]:
        assert row["fit"]["input"] == row["input"] and row["decision"]["status"] == "passed"
        item = row["fit"]["selected"]
        manifest = json.loads((work / item["evidence"] / "manifest.json").read_bytes())
        assert manifest["source_sha256"] == row["source_sha256"]
        assert manifest["external_images"][0]["sha256"] == row["external_images"]["foo.png"]
        run("verify", item["glb"], "--sha256", item["glb_sha256"])

    totals.write_text(json.dumps(costs))
    assert run(*shared)["actual"] == costs
    # A smaller atlas can use shorter UV encodings even for a uniform map.
    totals.write_text(json.dumps(dict(costs, packet_bytes=costs["packet_bytes"] - 1)))
    smaller = run(*shared)
    assert smaller["actual"]["packet_bytes"] < costs["packet_bytes"]
    assert smaller["rounds"][0]["violations"] == ["packet_bytes"]
    for field in costs:
        cap = 0 if field == "packet_bytes" else costs[field] - 1
        totals.write_text(json.dumps(dict(costs, **{field: cap})))
        blocked = run(*shared, code=1)
        assert not blocked["resource_passed"] and blocked["status"] == "blocked"
        assert field in blocked["rounds"][0]["violations"]
        if field == "packet_bytes":
            # Two distinct external maps, measured once each in both rounds.
            assert blocked["fit_calls"] == 4 and blocked["summary"]["failed"] == 3
            assert blocked["assets"][2]["reused_from"] == a["path"]
            assert "reused_from" not in blocked["assets"][1]
            refused = run(*shared, "--format", "glb", code=1)
            assert refused["resource_passed"] is False and refused["fit_calls"] == 4
            for row in refused["assets"]:
                assert row["initial"]["glb"] and row["fit"]["selected"] is None
                assert row["fit"]["input"] == row["input"]

    (assets / "scene.blend").write_bytes(b"never launch Blender")
    manual = run(*args, code=1)
    assert manual["summary"]["manual_review"] == 1 and manual["actual"] is None
    (assets / "a/foo.png").unlink()
    (assets / "bad.glb").write_bytes(b"invalid")
    (assets / "escape.glb").write_bytes(triangle().replace(b"foo.png", b"../.png"))
    mixed = run(*args, code=2)
    assert mixed["status"] == "blocked" and mixed["actual"] is None
    assert mixed["summary"]["failed"] == 3 and mixed["summary"]["ready"] == 2

    morph = work / "morph"
    morph.mkdir()
    raw = triangle()
    size = int.from_bytes(raw[12:16], "little")
    doc = json.loads(raw[20:20 + size])
    doc["meshes"][0]["primitives"][0]["targets"] = [{"POSITION": 0}]
    (morph / "tile.glb").write_bytes(encode_glb(doc, raw[28 + size:]))
    plan_morph = ("optimize", "morph", "--target", "roblox-mobile", "--plan")
    missing, = run(*plan_morph, code=2)["assets"]
    assert missing["status"] == "failed" and "foo.png" in missing["error"]
    (morph / "foo.png").write_bytes(png(1, 2, 3))
    valid, = run(*plan_morph, code=1)["assets"]
    assert valid["status"] == "manual_review"

    pair = work / "pair"
    pair.mkdir()
    for name in ("hero.glb", "prop.glb"):
        (pair / name).write_bytes(grid(20))
    totals.write_text(json.dumps(dict(plan["limits"], triangles=640, weights={"hero.glb": 3})))
    policy = run("init")["policy"]
    policy["profiles"]["standard"]["triangles"] = 750
    (work / "brc.json").write_text(json.dumps(policy))
    spec = dict(op="optimize", input="pair", profile="standard", combined=totals.name, fast=True)
    draft = run("-", request=dict(spec, format="module"))
    assert draft["gate_passed"] is None and draft["status"] == "draft"
    assert draft["limits"]["triangles"] == 750 and draft["actual"]["triangles"] <= 640
    assert len(draft["rounds"]) == 2 and draft["fit_calls"] == 3
    assert [row["limits"]["triangles"] for row in draft["assets"]] == [480, 160]
    exported = run("-", request=dict(spec, format="glb"))
    assert exported["status"] == "draft" and exported["fit_calls"] == 3
    assert exported["actual"] == draft["actual"]
    hero, prop = exported["assets"]
    assert [hero["limits"]["triangles"], prop["limits"]["triangles"]] == [480, 160]
    assert hero["initial"]["glb"] == prop["initial"]["glb"]
    assert hero["fit"]["selected"]["glb"] != prop["fit"]["selected"]["glb"]
    for name in ((".GIT", "Runs") if os.name == "nt" else (".git", "runs")):
        (pair / name).mkdir()
        (pair / name / "old.glb").touch()
    tile = triangle(png(1, 2, 3))
    for i in range(62):
        (pair / f"{i}.glb").write_bytes(tile)
    assert run("-", request=dict(spec, plan=True))["summary"]["planned"] == 64
    (pair / "extra.glb").write_bytes(tile)
    assert "exceeds 64 models" in run("-", request=dict(spec, plan=True), code=2)["error"]


def check_profiles(exe, work):
    from test_worker import ask, text_worker

    run = runner(exe, work)
    config = work / "brc.json"
    request = {"op": "profiles"}
    builtin = run("profiles")
    assert builtin == run("-", request=request)
    assert builtin["source"] == "builtin" and "sha256" not in builtin
    assert builtin["requires_init_for_profile"] and "brc init" in builtin["next"]
    targets = run("--capabilities")["optimize"]["targets"]
    assert builtin["targets"] == {
        name: {"limits": spec["fallback"]} for name, spec in targets.items()
    }
    run("profiles", "--profile", "tight", code=2)
    run("-", request=dict(request, input=None), code=2)
    with text_worker(exe, work) as worker:
        assert ask(worker, request) == builtin
        assert not list(work.iterdir())
        initial = run("init")["policy"]
        assert builtin["profiles"] == initial["profiles"]
        assert builtin["version"] == initial["version"]
        standard = dict(initial["profiles"]["standard"], triangles=8500, texture_bytes=0)
        names = {"standard": standard, "tower": initial["profiles"]["tight"]}
        data = json.dumps(dict(version=1, profiles=names), indent=2).encode() + b"\n"
        config.write_bytes(data)
        local = ask(worker, request)
        assert local == run("profiles")
        assert local["source"] == "brc.json" and not local["requires_init_for_profile"]
        assert local["sha256"] == hashlib.sha256(data).hexdigest()
        assert local["profiles"] == names
        assert local["targets"] == {"roblox-auto": {"profile": "standard", "limits": standard}}
        assert config.read_bytes() == data and list(work.iterdir()) == [config]
        for bad in (b"not json", data + b" " * 65536, data.replace(b'"version": 1', b'"version": 2')):
            config.write_bytes(bad)
            ask(worker, request, code=2, error="brc.json")
            assert config.read_bytes() == bad
        config.unlink()
        assert ask(worker, request) == builtin

    config.mkdir()
    run("profiles", code=2)
    config.rmdir()
    target = work / "other.json"
    if os.name == "nt":
        import _winapi

        target.mkdir()
        _winapi.CreateJunction(str(target), str(config))
        try:
            assert "reparse point" in run("profiles", code=2)["error"]
            assert "reparse point" in run("variants", "prop.glb", "--plan", code=2)["error"]
        finally:
            config.rmdir()
    else:
        config.symlink_to(target)
        run("profiles", code=2)
        target.write_bytes(data)
        run("profiles", code=2)
        assert "link or special file" in run("variants", "prop.glb", "--plan", code=2)["error"]
        assert target.read_bytes() == data
    assert not (work / "runs").exists()


def check_detail_targets(exe, work):
    run = runner(exe, work)
    fixture(work / "prop.glb")
    args = ("optimize", "prop.glb", "--target")
    targets = run("--capabilities")["optimize"]["targets"]
    for name, limit in zip(("compact", "mobile", "detailed", "hero"), (1500, 6000, 10000, 16000)):
        target = "roblox-" + name
        plan = run(*args, target, "--plan")
        assert targets[target]["fallback"]["triangles"] == limit
        assert plan["limits"]["triangles"] == limit
        assert plan["plan"]["jobs"][1]["budget"] == limit
    auto = (*args, "roblox-auto")
    run(*auto, "--fast", code=2)
    assert not (work / "runs").exists()
    trial = run(*auto)
    assert trial["optimization"]["triangle_steps"] == [1500, 6000, 10000, 16000]
    assert trial["selected"]["budget"] == 1500 and len(trial["candidates"]) == 1
    assert len(trial["selected"]["multi_angle"]["views"]) == 5
    run("verify", trial["selected"]["glb"], "--sha256", trial["selected"]["glb_sha256"])
    config = work / "brc.json"
    policy = run("init")["policy"]
    for name in ("compact", "detailed", "hero"):
        assert policy["profiles"][name] == targets["roblox-" + name]["fallback"]
    standard = policy["profiles"]["standard"]
    for maximum, steps in [(16, [16]), (6000, [1500, 6000]), (8500, [1500, 6000, 8500])]:
        standard["triangles"] = maximum
        config.write_text(json.dumps(policy))
        plan = run(*auto, "--plan")
        available = run("profiles")["targets"]
        assert available["roblox-auto"]["limits"] == standard
        assert ("roblox-mobile" in available) == (maximum <= 6000)
        assert plan["optimization"]["triangle_steps"] == steps
        jobs = plan["plan"]["jobs"][1:]
        assert {j["budget"] for j in jobs} == set(steps)
        assert all(j["resource_limits"]["triangles"] == j["budget"] <= maximum for j in jobs)
    run(*args, "roblox-mobile", "--plan", code=2)
    assert run("optimize", "prop.glb", "--profile", "standard", "--plan")["limits"]["triangles"] == 8500
    assert run("optimize", "prop.glb", "--plan")["limits"]["triangles"] == 8500
    standard["triangles"] = 16001
    config.write_text(json.dumps(policy))
    for target in ("roblox-mobile", "roblox-auto"):
        message = run(*args, target, "--plan", code=2)["error"]
        assert "16000" in message and "--profile standard" not in message
    standard["triangles"] = 6000
    policy["profiles"]["broken"] = dict(standard, triangles=15)
    config.write_text(json.dumps(policy))
    for request in (("profiles",), (*auto, "--plan"), ("estimate", "prop.glb")):
        assert "broken" in run(*request, code=2)["error"]
    del policy["profiles"]["broken"]
    config.write_text(json.dumps(policy), encoding="utf-8-sig")
    assert run("profiles")["sha256"] == run(*auto, "--plan")["policy"]["sha256"]
    standard.update(triangles=4200, texture_bytes=0)
    config.write_text(json.dumps(policy))
    rejected = run(*auto, code=1)
    assert rejected["selected"] is None
    assert {row["budget"] for row in rejected["candidates"]} == {1500, 4200}
    del policy["profiles"]["hero"]
    config.write_text(json.dumps(policy))
    run(*args, "roblox-hero", "--plan", code=2)


def check_mobile_target(exe, work):
    run = runner(exe, work)
    fixture(work / "prop.glb")
    mobile = "roblox-mobile"
    args = ("optimize", "prop.glb", "--target", mobile)
    spec = {"op": "optimize", "input": "prop.glb", "target": mobile, "plan": True}
    config = work / "brc.json"
    optimize = run("--capabilities")["optimize"]
    caps = optimize["targets"][mobile]
    assert optimize["fast"]["visual"] == "disabled"
    assert caps["profile"] == "standard"
    missing_input = run("optimize", "--target", mobile, code=2)
    assert ".glb" in missing_input["error"] and ".blend" in missing_input["error"]
    single = run("optimize", "prop.glb", "--plan")
    assert single["format"] == "auto" and "format_reason" not in single
    assert single["policy"] == {"profile": "standard", "source": "builtin"}
    assert single["plan"]["source_evaluations"] == 1
    assert all(j["format"] == "auto" for j in single["plan"]["jobs"][1:])
    wire = run("-", request=dict(op="optimize", input="prop.glb", plan=True))
    for key in ("policy", "limits", "format", "requested_format"):
        assert wire[key] == single[key]
    named = run("optimize", "prop.glb", "--profile", "tight", code=2)
    assert "brc init" in named["error"] and "--target" not in named["error"]
    for path, hint in [
        ("lost file.glb", "project directory"),
        ("prop.gltf", "binary glTF"),
    ]:
        failure = run("optimize", path, "--target", mobile, "--plan", code=2)
        assert set(failure) == {"exit", "error"}
        assert path in failure["error"] and hint in failure["error"]
    run(*args, "--profile", "standard", code=2)
    run(*args, "--target", mobile, code=2)
    run(*args, "--triangles", "42", code=2)
    run(*args, "--reference", "missing.png", code=2)
    run("optimize", "prop.glb", "--target", "unknown", code=2)
    run("estimate", "prop.glb", "--target", mobile, code=2)
    for invalid in [
        dict(spec, profile="standard"),
        dict(spec, target="unknown"),
        dict(spec, op="estimate"),
        dict(spec, triangles=42),
    ]:
        run("-", request=invalid, code=2)
    plan = run(*args, "--plan")
    assert plan["policy"] == {
        "target": mobile,
        "profile": "standard",
        "source": "builtin",
    }
    assert plan["gate_passed"] is None and plan["plan"]["control"]
    assert single["limits"] == plan["limits"]
    assert plan["limits"] == {
        "triangles": 6000,
        "mesh_parts": 24,
        "texture_rgba_bytes": 1310720,
        "packet_bytes": 3200000,
    }
    request_plan = run("-", request=spec)
    assert request_plan["policy"] == plan["policy"]
    assert not config.exists() and not (work / "runs").exists()
    draft_plan = run(*args, "--fast", "--plan")
    assert draft_plan["limits"] == plan["limits"]
    assert draft_plan["plan"]["control"] is False
    assert len(draft_plan["plan"]["jobs"]) == 12
    assert not (work / "runs").exists()
    draft = run(*args, "--fast", "--brief")
    assert draft["policy"] == plan["policy"]
    assert draft["optimization"] == draft_plan["optimization"]
    assert (
        draft["optimization"]["fast"] and draft["optimization"]["layout"] == "standard"
    )
    assert not draft["optimization"]["retry_without_transfer"]
    assert draft["visual"] == "disabled" and "control" not in draft
    assert draft["resource_passed"] and draft["gate_passed"] is None
    selected = draft["selected"]
    assert selected["metrics"] is None and selected["visual_passed"] is None
    assert selected["decisions"]["review_other_angles"]
    assert not selected["decisions"]["retried_without_transfer"]
    run("verify", selected["glb"], "--sha256", selected["glb_sha256"])
    built = run(*args)
    assert built["gate_passed"] and built["policy"] == plan["policy"]
    assert built["optimization"] == plan["optimization"]
    assert built["visual"] == "coverage_control"
    assert plan["plan"]["jobs"][2]["when"] == "previous_transfer_rejected"
    assert not built["selected"]["decisions"]["normal_transfer"]
    assert not built["selected"]["decisions"]["retried_without_transfer"]
    fixture(work / "black.glb", black=True)
    dark = run("optimize", "black.glb", "--target", mobile)
    assert dark["gate_passed"] and dark["selected"]["coverage"]["iou"] == 1
    run("verify", built["selected"]["glb"], "--sha256", built["selected"]["glb_sha256"])
    # Keep both single-file outcomes in the dependency-free PR smoke suite.
    prop = run("optimize", "prop.glb", "--brief")
    assert prop["format"] == "glb" and prop["gate_passed"]
    assert prop["selected"]["actual"] == built["selected"]["actual"]
    run("verify", prop["selected"]["glb"], "--sha256", prop["selected"]["glb_sha256"])
    fixture(work / "glass.glb", alpha=True)
    glass = run("optimize", "glass.glb", "--brief")
    assert glass["format"] == "module" and "transparency" in glass["format_reason"]
    run("verify", glass["selected"]["module"])
    # A bad target must leave the worker usable for a scored reference build.
    jobs = [
        dict(spec, fast=True, reference=built["control"]["reference"]),
        dict(spec, plan=False, fast=True),
        dict(spec, target="unknown"),
        dict(spec, plan=False, brief=True, reference=built["control"]["reference"]),
    ]
    output = subprocess.check_output(
        [exe, "--worker"],
        cwd=work,
        input="".join(json.dumps(job) + "\n" for job in jobs),
        text=True,
        timeout=60,
    )
    conflict, fast, error, reply = map(json.loads, output.splitlines())
    assert conflict["exit"] == 2 and "conflicts" in conflict["error"]
    assert fast["exit"] == 0 and fast["result"]["selected"]["visual_passed"] is None
    run(*args, "--fast", "--reference", built["control"]["reference"], code=2)
    assert error["exit"] == 2 and reply["exit"] == 0
    result = reply["result"]
    assert result["visual"] == "provided_reference" and result["gate_passed"]
    assert result["selected"]["actual"] == built["selected"]["actual"]
    assert not config.exists()

    policy = run("init")["policy"]
    assert caps["fallback"] == policy["profiles"]["standard"]
    default = run("optimize", "prop.glb", "--plan")
    assert default["limits"] == plan["limits"]
    run("-", request=dict(spec, target=None), code=2)
    policy["profiles"]["standard"]["texture_bytes"] = 0
    data = json.dumps(policy).encode()
    config.write_bytes(data)
    blocked = run("optimize", "prop.glb", "--profile", "standard", "--fast", code=1)
    assert blocked["selected"] is None and blocked["resource_passed"] is False
    assert (
        blocked["gate_passed"] is None and blocked["limits"]["texture_rgba_bytes"] == 0
    )
    run("-", request=dict(spec, fast="yes"), code=2)
    run(
        "-",
        request={"op": "estimate", "input": "prop.glb", "fast": True},
        code=2,
    )
    rejected = run(*args, "--brief", code=1)
    assert rejected["selected"] is None and not rejected["resource_passed"]
    assert rejected["limits"]["texture_rgba_bytes"] == 0
    last = rejected["candidates"][-1]
    measured = last["actual"]["texture_rgba_bytes"]
    assert measured > 0
    assert f"texture_rgba_bytes was {measured} against a limit of 0" in rejected["next"]
    assert "increase" not in rejected["next"].lower()
    assert rejected["policy"] == dict(
        plan["policy"], source="brc.json", sha256=hashlib.sha256(data).hexdigest()
    )
    request_plan = run("-", request=spec)
    assert request_plan["limits"] == rejected["limits"]
    denied = run("optimize", "prop.glb", "--brief", code=1)
    assert denied["selected"] is None and denied["limits"] == rejected["limits"]
    assert denied["format"] == "glb" and "format_reason" not in denied
    assert config.read_bytes() == data
    del policy["profiles"]["standard"]
    for bad in [json.dumps(policy), "not json"]:
        config.write_text(bad)
        failure = run(*args, code=2)
        assert "brc.json" in failure["error"] and "--target" not in failure["error"]
        assert "brc.json" in run("optimize", "prop.glb", code=2)["error"]
        assert config.read_text() == bad


def check_blender_errors(exe, work):
    (work / "prop.blend").touch()
    bridge = work / "blender" / "scene_export.py"
    for variable in ("BRC_ROOT", "BLENDER"):
        if variable == "BLENDER":
            bridge.parent.mkdir()
            bridge.touch()
        proc = subprocess.run(
            [exe, "optimize", "prop.blend", "--target", "roblox-mobile", "--json"],
            cwd=work,
            env=dict(os.environ, BRC_ROOT=str(work), BLENDER=str(work / "absent.exe")),
            capture_output=True,
            timeout=30,
        )
        reply = json.loads(proc.stdout)
        assert proc.returncode == reply["exit"] == 2 and "result" not in reply
        assert variable in reply["error"] and "brc doctor --json" in reply["error"]


def check(exe, work):
    with tempfile.TemporaryDirectory(dir=work) as project:
        check_profiles(exe, Path(project))
    run = runner(exe, work)
    fixture(work / "prop.glb")
    run("estimate", "prop.glb", code=2)
    result = run("init")
    config = work / "brc.json"
    data = config.read_bytes()
    assert result["policy"] == json.loads(data)
    run("init", code=2)
    assert config.read_bytes() == data
    unknown = run("optimize", "prop.glb", "--profile", "typo", code=2)
    assert "typo" in unknown["error"] and "profiles" in unknown["error"]
    spec = {"op": "estimate", "input": "prop.glb", "profile": "tight"}
    estimate = run("-", request=spec)
    assert estimate["estimates"][0]["max_full_maps"] == 2
    assert estimate["policy"]["sha256"] == hashlib.sha256(data).hexdigest()
    run("optimize", "prop.glb", "--plan")
    for invalid in [
        '{"op":"estimate",' + json.dumps(spec)[1:],
        json.dumps(dict(spec, profile=None)),
        json.dumps(dict(spec, typo=True)),
    ]:
        run("-", code=2, wire=invalid)
    for invalid in [
        "[1,{}]",
        '{"version":1,"profiles":{"standard":[1,2,3,4]}}',
        '{"version":1,' + json.dumps(result["policy"])[1:],
    ]:
        config.write_text(invalid)
        run("estimate", "prop.glb", code=2)
        run("profiles", code=2)
    assert not (work / "runs").exists()
    config.write_bytes(data)
    built = run("optimize", "prop.glb", "--profile", "tight", "--format", "module", "--brief")
    module = work / built["selected"]["module"]
    saved = module.read_bytes()
    assert built["gate_passed"] and built["selected"]["coverage"]["iou"] == 1
    run("verify", str(module))
    policy = json.loads(data)
    policy["profiles"]["tight"]["texture_bytes"] = 0
    config.write_text(json.dumps(policy))
    # Cleanup is restricted to failed module manifests. Preserve GLB evidence.
    native = run("-", request=dict(spec, op="optimize"), code=1)
    assert native["format"] == "glb" and native["selected"] is None
    assert run("clean", "--days", "0")["count"] == 0
    denied = run("-", request=dict(spec, op="optimize", format="module"), code=1)
    assert denied["selected"] is None and not denied["resource_passed"]
    clean = run("clean")
    assert clean["count"] == 0

    def plan(*args, code=0):
        return run("clean", "--days", "0", *args, code=code)

    before = plan()
    assert not before["applied"] and before["count"] == len(denied["candidates"]) > 1
    keep = work / "runs" / before["directories"][0]
    (keep / "user-file").write_bytes(b"keep")
    plan("--apply", before["digest"], code=2)
    after = plan()
    assert after["count"] == before["count"] - 1
    applied = plan("--apply", after["digest"])
    assert applied["applied"]
    remaining = plan()
    assert remaining["directories"] == []
    assert (keep / "manifest.json").is_file() and (
        keep / "user-file"
    ).read_bytes() == b"keep"
    assert module.read_bytes() == saved


if __name__ == "__main__":
    from test_local_project import check as check_local_project
    from test_optimize_diagnosis import check as check_optimize_diagnosis

    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    for test in (check, check_mobile_target, check_blender_errors, check_detail_targets, check_directory,
                 check_refusal_reuse, check_mixed_texture_budget, check_optimize_diagnosis,
                 check_local_project, check_variants):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            test(Path(sys.argv[1]).resolve(), Path(temp))
    print("project policy and cleanup checks passed")
