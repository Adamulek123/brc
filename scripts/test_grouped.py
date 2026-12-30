"""Exercise a single delivery with independent budgets and common-root IDs."""

import hashlib
import json
import os
from pathlib import Path

from test_kit import runner
from test_local_project import studio_report
from test_source import encode_glb, png, rgb_png, triangle


def check(exe, work):
    run = runner(exe, work)
    root = work / "inputs"
    config = work / "brc.json"
    cap = dict(triangles=192, parts=2, texture_bytes=524288, packet_bytes=800000)
    groups = dict(Foundry=cap, Harbor=cap)
    paths = ["Foundry/item-001.glb", "Harbor/item-001.glb"]
    policy = dict(version=1, profiles=dict(standard=cap), bindings={"mesh": {"9007199254740993": paths[1]}})
    spec = dict(op="optimize", input="inputs", groups=True, plan=True)
    args = ("optimize", "inputs", "--groups", "--cache-dir", "Cache", "--format", "glb",
            "--brief", "--compact-reply", "--out")
    for i, group in enumerate(groups):
        folder = root / group
        folder.mkdir(parents=True)
        (folder / "item-001.glb").write_bytes(triangle())
        (folder / "foo.png").write_bytes(png(120 + i * 40, 100, 50))

    def configure(limits):
        config.write_text(json.dumps(dict(policy, groups=limits)))

    run("-", request=spec, code=2)
    for bad in [[], None, {"mesh": {"1": "../escape.glb"}}, {"mesh": {"object:1": paths[1]}}]:
        config.write_text(json.dumps(dict(policy, groups=groups, bindings=bad)))
        run("-", request=spec, code=2)
    for bad in [{}, [], None, {"../escape": cap}, {"Foundry": cap, "Foundry/sub": cap},
                {"Foundry": cap, "foundry": cap}, {"FOUNDRY": cap, "Harbor": cap},
                {"Foundry": cap}, dict(groups, Missing=cap), dict(groups, Foundry=list(cap.values())),
                dict(groups, Harbor=dict(cap, unknown=0)), dict(groups, Harbor=dict(cap, parts=-1)),
                dict(groups, Harbor=dict(cap, triangles=2**64)), {str(i): cap for i in range(9)}]:
        configure(bad)
        run("-", request=spec, code=2)
    configure(groups)
    config.write_text(config.read_text().replace('"groups":', '"groups": {}, "groups":'))
    run("-", request=spec, code=2)
    configure(groups)
    for bad in [dict(fast=True), dict(combined="brc.json"), dict(input="inputs/Foundry/item-001.glb"),
                dict(out="inputs/Export"), dict(cache_dir="inputs/Cache"),
                dict(against="brc.json"), dict(against="../handoff.json", out="Unsafe")]:
        run("-", request=dict(spec, **bad), code=2)
    for extra in [root / "unclaimed.glb", root / "Harbor" / "scene.blend"]:
        extra.touch()
        run("-", request=spec, code=2)
        extra.unlink()
    # Ordinary scans ignore compiler and VCS directories. A grouped build
    # must reject them instead of silently publishing an incomplete group.
    for reserved in ("runs", ".git"):
        hidden = root / "Harbor" / reserved / "hidden.glb"
        hidden.parent.mkdir()
        hidden.write_bytes(triangle())
        run(*args, "Incomplete", code=2)
        assert not (work / "Incomplete").exists()
        assert len(run("optimize", "inputs", "--plan")["assets"]) == 2
        hidden.unlink()
        hidden.parent.rmdir()
    link = root / "Harbor" / "redirect"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(root / "Foundry"), str(link))
    else:
        link.symlink_to(root / "Foundry", target_is_directory=True)
    run("-", request=spec, code=2)
    if os.name == "nt":
        link.rmdir()
    else:
        link.unlink()
    plan = run(*args, "One", "--plan")
    assert plan["status"] == "planned" and plan["gate_passed"] is None and not plan["fit_calls"]
    assert plan["policy"]["sha256"] == hashlib.sha256(config.read_bytes()).hexdigest()
    assert [r["path"] for r in plan["assets"]] == paths
    assert not any((work / p).exists() for p in ("Cache", "runs", "One"))
    ordinary = run("optimize", "inputs", "--out", "Control")
    ids = dict(zip(paths, ["item-001_700efc6c8f92", "item-001_50285a5c98fc"]))
    assert ordinary["delivery"]["sources"] == ids and "groups" not in ordinary
    (work / "scan.json").write_text(json.dumps(studio_report()))
    audit = run("audit", "scan.json", "--input", "inputs")
    assert {a["path"]: a["id"] for a in audit["assets"]} == ids
    assert audit["groups"][0]["id"] == ids[paths[1]]
    first = run(*args, "One")
    assert first["fit_calls"] == 2 and [r["id"] for r in first["assets"]] == list(ids.values())
    ready = run("explain", first["delivery"]["report"])
    assert ready["reported_status"] == "ready" and ready["shared_measured"]
    assert not ready["shared_failures"] and [r["path"] for r in ready["assets"]] == paths
    old = first["delivery"]["manifest"]
    assert run("handoff", old)["gate_passed"]
    assert all(Path(r["file"]).parent == Path("One") for r in first["assets"])
    entry = json.loads((work / old).read_bytes())[ids[paths[0]]]
    (work / "aliases.json").write_text(json.dumps({"Oak_0123456789ab": entry, "oak_0123456789ab": entry}))
    run(*args, "Unsafe", "--against", "aliases.json", code=2)
    assert not (work / "Unsafe").exists()
    second = run(*args, "Two", "--against", old)
    assert second["cache"]["hits"] == 2 and second["fit_calls"] == 0
    assert second["visual_changes"] == []
    image = root / "Harbor/foo.png"
    before = image.stat()
    image.write_bytes(png(180, 100, 50))
    os.utime(image, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert before.st_size == image.stat().st_size
    edited = run(*args, "Three", "--against", old)
    assert edited["fit_calls"] == edited["cache"]["hits"] == 1
    assert edited["groups"]["Harbor"]["fit_calls"] == 1
    assert edited["groups"]["Foundry"]["fit_calls"] == 0
    changes = run("handoff", edited["delivery"]["manifest"], "--against", old)["manifest_changes"]
    assert changes == edited["manifest_changes"] and changes["changed"] == [ids[paths[1]]]
    sync = run("sync", edited["delivery"]["manifest"], "--against", old, "--out", "Index")
    assert sync["changes"] == changes and sync["glbs"] == 2
    assert json.loads((work / sync["index"]).read_bytes()) == sync["rows"]
    changed, = edited["visual_changes"]
    assert changed["id"] == ids[paths[1]] and changed["metrics"]["iou"] >= .95
    detail = json.loads((work / edited["delivery"]["report"]).read_bytes())
    assert detail["delivery"]["sources"] == ids
    assert set(detail["groups"]) == set(groups) and detail["visual_changes"] == [changed]
    # A policy change forces refitting, even when the outputs are identical.
    configure(dict(groups, Harbor=dict(cap, parts=1)))
    fresh = run(*args, "Four", "--against", edited["delivery"]["manifest"])
    assert fresh["fit_calls"] == 2 and not fresh["visual_changes"]
    # A spare part in Foundry cannot rescue Harbor. Charge aliases separately.
    copy = root / "Harbor/item-002.glb"
    copy.write_bytes((root / paths[1]).read_bytes())
    blocked = run(*args, "Denied", code=1)
    assert blocked["resource_passed"] is False and blocked["groups"]["Foundry"]["status"] == "ready"
    assert blocked["groups"]["Harbor"]["actual"]["parts"] == 2
    assert blocked["diagnosis"]["group"] == "Harbor" and not (work / "Denied").exists()
    (work / "blocked.json").write_text(json.dumps(blocked))
    explained = run("explain", "blocked.json")
    assert explained["reported_status"] == "blocked" and explained["shared_measured"]
    failure, = explained["shared_failures"]
    assert (failure["group"], failure["check"], failure["actual"], failure["limit"]) == ("Harbor", "parts", 2, 1)
    copy.write_bytes(b"invalid")
    failed = run(*args, "Denied", code=2)
    assert failed["diagnosis"]["asset"] == 2 and not (work / "Denied").exists()
    assert run("handoff", old)["gate_passed"]

    # Different source bytes and independent fits can yield identical output.
    copy.unlink()
    original = triangle(png(180, 90, 50))
    size = int.from_bytes(original[12:16], "little")
    doc = json.loads(original[20:20 + size])
    doc["asset"]["generator"] = "Same mesh, different metadata"
    (root / paths[0]).write_bytes(original)
    (root / paths[1]).write_bytes(encode_glb(doc, original[28 + size:]))
    for mode, fmt in (([], "glb"), (["--groups"], "glb"), (["--groups"], "module")):
        dest = f"Equal{fmt}{len(mode)}"
        result = run("optimize", "inputs", *mode, "--format", fmt, "--out", dest)
        a, b = result["assets"]
        assert result["fit_calls"] == 2 and a["source_sha256"] != b["source_sha256"]
        assert a["fit"]["selected"][fmt] != b["fit"]["selected"][fmt]
        delivery = result["delivery"]
        assert delivery["files"] == 1 and delivery["sources"] == ids
        assert delivery["items"][ids[paths[0]]] == delivery["items"][ids[paths[1]]]
        assert len(list((work / dest).iterdir())) == 2
        assert run("handoff", delivery["manifest"])["gate_passed"]

    # Rounding an equal split can give identical props slightly different caps.
    # Both searches still produce the same 128px GLB.
    panels = work / "panels" / "Tiles"
    panels.mkdir(parents=True)
    pixels = rgb_png(2, 1, [bytes([180, 80, 150, 180, 180, 150])])
    for i in range(3):
        (panels / f"tile{i}.glb").write_bytes(triangle(pixels))
    budget = dict(cap, parts=4)
    config.write_text(json.dumps(dict(version=1, profiles=dict(standard=budget), groups=dict(Tiles=budget))))
    for mode in ([], ["--groups"]):
        split = run("optimize", "panels", *mode, "--out", f"Tiles{len(mode)}", "--compact-reply")
        assert split["fit_calls"] == 3 and split["delivery"]["files"] == 1
        assert len({row["file"] for row in split["assets"]}) == 1
        assert len({row["id"] for row in split["assets"]}) == 3
        assert len(split.get("groups", {}).get("Tiles", split)["rounds"]) == 2

    # Exercise the exact maximum in one command without running 512 unique fits.
    limits = {}
    for group in [*groups, *(f"extra{i}" for i in range(6))]:
        limits[group] = dict(cap, parts=64, triangles=64)
        folder = root / group
        folder.mkdir(exist_ok=True)
        for i in range(1, 65):
            (folder / f"item-{i:03}.glb").write_bytes(triangle(png(150, 100, 60)))
    configure(limits)
    run("optimize", "inputs", "--plan", code=2)
    maximum = run(*args, "Max")
    assert maximum["summary"]["ready"] == 512 and maximum["fit_calls"] == 1
    report = maximum["delivery"]["report"]
    assert len(run("explain", report)["assets"]) == 512
    # Keep the per-group bound even when the total still fits the project.
    invalid = json.loads((work / report).read_bytes())
    invalid["assets"][0]["path"] = "Harbor/extra.glb"
    (work / "invalid.json").write_text(json.dumps(invalid))
    assert "1..64 assets per group" in run("explain", "invalid.json", code=2)["error"]
    assert len(run("handoff", maximum["delivery"]["manifest"])["items"]) == 512
    aliases = run("sync", maximum["delivery"]["manifest"], "--against", old)
    assert maximum["delivery"]["files"] == len(aliases["templates"]) == 1
    assert aliases["glbs"] == 512 and len(aliases["changes"]["added"]) == 510
    assert {row[0] for row in aliases["rows"][1:]} == {row["id"] for row in maximum["assets"]}
    (root / "Harbor/item-065.glb").touch()
    assert "64 models" in run("-", request=spec, code=2)["error"]
