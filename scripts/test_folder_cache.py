"""Incremental directory builds in disposable trusted projects, CLI and JSON."""

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from test_kit import fixture, runner
from test_pack import grid
from test_source import png, triangle


def check(exe, work):
    run = runner(exe, work)
    assets = work / "assets"
    assets.mkdir()
    tile = assets / "tile.glb"
    tile.write_bytes(triangle())
    image = assets / "foo.png"
    image.write_bytes(png(210, 120, 80))
    cache = work / ".local" / "fits"
    args = ("optimize", "assets", "--cache-dir", ".local/fits")
    spec = dict(op="optimize", input="assets", cache_dir=".local/fits")
    assert run("--capabilities")["optimize"]["directory"]["cache_dir"]
    assert run(*args, "--plan")["status"] == "planned"
    assert not cache.exists() and not (work / "runs").exists()
    for path in ("", ".", "../escape", "a/../b", "assets/cache", "runs/cache", "brc.json",
                 ".git", "Import", "Import/index", str(work / "absolute")):
        run("-", request=dict(spec, cache_dir=path, out="Import"), code=2)
    run("-", request=dict(spec, input="assets/tile.glb"), code=2)
    run("-", request=dict(spec, fast=True), code=2)
    outside = work / "elsewhere"
    outside.mkdir()
    link = work / "link"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    run("-", request=dict(spec, cache_dir="link/cache"), code=2)
    assert not list(outside.iterdir()) and not (work / "Import").exists()

    def build(*options, hits=0, misses=1, invalid=0, code=0):
        result = run(*args, *options, code=code)
        assert result["cache"] == dict(hits=hits, misses=misses, invalid=invalid), result["cache"]
        assert result["fit_calls"] == misses
        return result

    cold = build("--out", "One")
    original = cold["assets"][0]["fit"]["selected"]
    assert run("handoff", cold["delivery"]["manifest"])["gate_passed"]
    ordinary = run("optimize", "assets")
    assert "cache" not in ordinary and ordinary["fit_calls"] == 1
    assert ordinary["actual"] == cold["actual"]
    assert original["glb_sha256"] == ordinary["assets"][0]["fit"]["selected"]["glb_sha256"]
    alias = assets / "alias.glb"
    alias.write_bytes(tile.read_bytes())
    fixture(assets / "glass.glb", alpha=True)
    mixed = build("--out", "Two", hits=1)
    first, glass, last = mixed["assets"]
    assert [r["cache"] for r in mixed["assets"]] == ["hit", "miss", "reused"]
    assert first["fit"]["input"] == first["input"] and first["fit"]["ms"] is None
    assert last["reused_from"] == first["path"] and mixed["actual"]["parts"] == 3
    assert glass["fit"]["format_reason"] and glass["fit"]["selected"]["module_sha256"]
    warm = run("-", request=dict(spec, out="Three", compact_reply=True))
    assert warm["fit_calls"] == 0 and warm["cache"]["hits"] == 2
    assert [r["cache"] for r in warm["assets"]] == ["hit", "hit", "reused"]
    assert warm["assets"][1]["format_reason"] == glass["fit"]["format_reason"]
    assert warm["assets"][1]["advisories"] == glass["decision"]["advisories"]
    detailed = json.loads((work / warm["delivery"]["report"]).read_bytes())
    assert detailed["delivery"]["sources"] == mixed["delivery"]["sources"]
    assert run("handoff", warm["delivery"]["manifest"])["gate_passed"]
    assert warm["actual"] == mixed["actual"]
    assert all(Path(r["file"]).parent == Path("Three") for r in warm["assets"])
    alias.unlink()

    # Tampered or missing evidence must refit only the affected selection.
    module = work / glass["fit"]["selected"]["module"]
    other = work / "other.glb"
    other.write_bytes(triangle(png(200, 125, 70)))
    alternate = run("optimize", other.name, "--format", "module")["selected"]
    assert alternate["actual"] == glass["fit"]["selected"]["actual"]
    module.write_bytes((work / alternate["module"]).read_bytes())
    assert run("verify", str(module))["packet_valid"]
    assert build(hits=1, invalid=1)["assets"][0]["cache"] == "miss"
    (assets / "glass.glb").unlink()
    (work / original["glb"]).write_bytes(b"damaged")
    repaired = build(invalid=1)
    (work / repaired["assets"][0]["fit"]["control"]["reference"]).unlink()
    repaired = build(invalid=1)
    (work / repaired["assets"][0]["fit"]["selected"]["evidence"] / "manifest.json").unlink()
    build(invalid=1)
    for index in cache.glob("*.idx"):
        index.write_bytes(b"partial")
    build(invalid=1)
    build(hits=1, misses=0)

    # Both external bytes and the complete GLB count, even with fixed stat data.
    def edit(path, data):
        before = path.stat()
        assert before.st_size == len(data)
        path.write_bytes(data)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

    edit(image, png(190, 120, 80))
    changed = build()["assets"][0]
    assert changed["fit"]["selected"]["glb_sha256"] != original["glb_sha256"]
    image.unlink()
    assert build(misses=0, code=2)["status"] == "blocked"
    image.write_bytes(png(190, 120, 80))
    tile.write_bytes(triangle(png(170, 110, 50)))
    build()
    edit(tile, triangle(png(150, 110, 50)))
    build()
    for options in [("--format", "glb"), ("--format", "module"), ("--brief",),
                    ("--multi-angle",), ("--target", "roblox-auto"), ("--probe-recovery",)]:
        build(*options)
        build(*options, hits=1, misses=0)

    policy = run("init")["policy"]
    profiles = policy["profiles"]
    profiles["other"] = profiles["standard"].copy()
    config = work / "brc.json"
    config.write_text(json.dumps(policy))
    build("--profile", "other")
    build("--profile", "standard")
    profiles["standard"]["packet_bytes"] -= 1
    config.write_text(json.dumps(policy))
    build("--profile", "standard")
    profiles["standard"]["packet_bytes"] = 0
    config.write_text(json.dumps(policy))
    for _ in range(2):
        assert build("--out", "Blocked", code=1)["status"] == "blocked"
        assert not (work / "Blocked").exists()

    # Identical GLBs can receive different caps on the second round.
    profiles["standard"] = dict(profiles["other"], triangles=750)
    config.write_text(json.dumps(policy))
    for path in (tile, alias):
        path.write_bytes(grid(20))
    totals = work / "caps.json"
    shared = ("--combined", totals.name)
    for priority in ("alias.glb", "tile.glb"):
        totals.write_text(json.dumps(dict(profiles["other"], triangles=640, weights={priority: 3})))
        split = build(*shared, misses=3)
        again = build(*shared, hits=3, misses=0)
        assert again["rounds"] == split["rounds"] and len(split["rounds"]) == 2
        for row in again["assets"]:
            assert row["limits"]["triangles"] == (480 if row["path"] == priority else 160)
            assert row["cache"] == "hit" and row["initial_cache"] in ("hit", "reused")
    totals.write_text(json.dumps(dict(profiles["other"], parts=1)))
    build(*shared, code=1)
    assert build(*shared, "--out", "Blocked", hits=1, misses=0, code=1)["part_blocker"]
    assert not (work / "Blocked").exists()

    # Independent publishers can race. A valid index for another key is a miss.
    alias.unlink()
    before = set(cache.iterdir())
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda dest: run(*args, "--out", dest), ("Four", "Five")))
    assert all(run("handoff", r["delivery"]["manifest"])["gate_passed"] for r in results)
    index, = set(cache.iterdir()) - before
    data = index.read_bytes()
    assert hashlib.sha256(data[64:]).hexdigest().encode() == data[:64]
    index.write_bytes(next(p for p in before if p.stat().st_size > 64).read_bytes())
    build(invalid=1)
    for key, value in [("evidence", "../elsewhere"), ("visual_passed", False)]:
        entry = json.loads(index.read_bytes()[64:])
        entry["fit"]["selected"][key] = value
        data = json.dumps(entry).encode()
        index.write_bytes(hashlib.sha256(data).hexdigest().encode() + data)
        build(invalid=1)
    build(hits=1, misses=0)
