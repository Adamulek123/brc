"""Offline release CLI checks. All sources, edits and deliveries live in a temporary project."""

from contextlib import ExitStack, contextmanager
import copy
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

from test_kit import fixture, runner
from test_source import png, rgb_png, triangle


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def studio_report():
    bucket = {"count": 0, "paths": []}
    empty = dict(ids=0, objects=0, placements=0, references=0, repeated=0,
                 omitted=0, groups=[], unresolved=bucket)
    review = dict.fromkeys(("defaultCollision", "preciseCollision", "unknownCollision",
                            "partialTransparency", "alphaMode"), bucket)
    group = dict(id="9007199254740993", placements=2, references=2,
                 paths=["World/Seat#MeshId", "World/Seat[2]#MeshId"])
    mesh = dict(empty, ids=1, placements=2, references=2, repeated=1, groups=[group])
    return dict(schema="brc.studio-audit.v1", root="World", visited=3, parts=2,
                mesh=mesh, texture=empty, review=review, fullyTransparent=0,
                collidableCandidates=0, viewport=dict(status="unavailable"),
                operations=dict(placements=0, measured=0, knownTriangles=0))


def audit_groups(run, path):
    raw = studio_report()
    pair = dict(raw["mesh"]["groups"][0], id="10")
    other = dict(pair, id="2")
    triple = dict(other, placements=3, references=3)
    extra = dict(other, references=3)

    def inventory(*rows, objects=0, omitted=0, placements=0, references=0, repeated=0):
        return dict(raw["mesh"], groups=rows, ids=len(rows) + omitted - objects,
                    objects=objects, omitted=omitted,
                    placements=placements + sum(r["placements"] for r in rows),
                    references=references + sum(r["references"] for r in rows),
                    repeated=repeated + len(rows))

    def check(mesh, code, texture=None):
        save(path, dict(raw, visited=30, parts=14, mesh=mesh, texture=texture or raw["texture"]))
        run("audit", path.name, code=code)

    for first, second in ((triple, pair), (extra, pair), (pair, other)):
        check(inventory(first, second), 0)
        check(inventory(second, first), 2)

    check(inventory(omitted=1, placements=1, references=1), 2)
    check(inventory(pair, omitted=1, placements=3, references=3, repeated=1), 2)
    check(inventory(pair, omitted=2, placements=4, references=4, repeated=1), 2)
    check(inventory(pair, omitted=1, placements=2, references=3, repeated=1), 2)
    check(inventory(pair, omitted=2, placements=3, references=5, repeated=1), 0)
    check(inventory(triple, omitted=1, placements=2, references=4, repeated=1), 0)
    truncated = inventory(pair, omitted=1, placements=2, references=2, repeated=1)
    check(truncated, 0, truncated)
    check(truncated, 2, inventory(pair, other))
    check(inventory(pair, other), 2, truncated)

    huge = str(1 << 64)
    check(inventory(dict(pair, id=huge)), 0)
    for ordinal, code in (("1", 0), ("2", 2), (huge, 2)):
        mesh = inventory(dict(pair, id="object:" + ordinal), objects=1)
        check(mesh, code)
        save(path, dict(schema="brc.studio-handoff.v1", reports=[dict(raw, mesh=mesh)], placements=[]))
        run("audit", path.name, code=code)
    # Ordinals count all objects before Studio sorts and truncates the inventory.
    last = dict(pair, id="object:2")
    check(inventory(last, objects=2, omitted=1, placements=1, references=1), 0)

    # A hidden pair tied on both counts needs an unused ID after the visible row.
    first = dict(pair, id="object:1")
    tied = dict(omitted=1, placements=2, references=2, repeated=1)
    check(inventory(first, objects=1, **tied), 2)  # numeric IDs sort first
    check(raw["mesh"], 2, inventory(first, objects=1, **tied))
    check(inventory(first, objects=2, **tied), 0)
    check(inventory(last, objects=2, **tied), 2)
    check(inventory(dict(first, references=3), objects=1, **tied), 0)
    check(inventory(dict(triple, id="object:2"), first, objects=2, **tied), 2)
    check(inventory(last, objects=2, omitted=2, placements=3, references=3, repeated=1), 2)
    # Of nine omitted objects, eight are singletons. "10" sorts before "9".
    for ordinal, code in (("9", 2), ("10", 0)):
        row = dict(pair, id="object:" + ordinal)
        check(inventory(row, objects=10, omitted=9, placements=10, references=10, repeated=1), code)


def audit(run, work, policy, source):
    path = work / "scan.json"
    audit_groups(run, path)
    raw = studio_report()
    save(path, raw)
    assert run("audit", "scan.json")["groups"][0]["id"] is None
    scan = run("audit", "Props")
    assert scan["schema"] == "brc.project-audit.v1"
    one, two = scan["assets"]
    assert one["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert one["triangles"] == 1 and one["texture_bytes"] == 4
    assert one["id"] != two["id"] and one["content_sha256"] == two["content_sha256"]
    policy["bindings"] = {"mesh": {"9007199254740993": one["path"]}}
    save(work / "brc.json", policy)
    hosts = [dict(id=one["id"], path="World/Seat"), dict(id=one["id"], path="World/Seat[2]"),
             dict(id="Old_123456789abc", path="World/Other")]
    export = dict(schema="brc.studio-handoff.v1", reports=[raw], placements=hosts)
    for obj in [dict(raw, root="Łódź"), dict(export, placements=[dict(id=one["id"], path="Świat/Łódź")])]:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8-sig").ljust(2 << 20)
        path.write_bytes(data)
        assert run("audit", "scan.json")["reports"] == obj.get("reports", [obj])
        path.write_bytes(data + b" ")
        assert "JSON exceeds 2 MiB" in run("audit", "scan.json", code=2)["error"]
        path.write_bytes(data.rstrip().replace("Łódź".encode(), b"\xff"))
        run("audit", "scan.json", code=2)
    save(path, export)
    result = run("audit", "scan.json", "--input", "Props")
    assert result["groups"][0]["id"] == one["id"]
    assert [r["source"] for r in result["placements"]] == [one["path"], one["path"], None]
    assert result["reports"] == [raw]
    bound = copy.deepcopy(raw)
    bound["mesh"].update(ids=0, objects=1)
    bound["mesh"]["groups"][0].update(id="object:1", faces=12)
    save(path, bound)
    assert run("audit", "scan.json", "--input", "Props")["groups"][0]["id"] is None
    save(path, dict(export, placements=hosts + hosts))
    run("audit", "scan.json", code=2)
    omitted = dict(raw["mesh"], ids=2, omitted=1)
    for placements, repeated, code in ((3, 1, 0), (4, 2, 0), (4, 1, 2)):
        mesh = dict(omitted, placements=placements, references=placements, repeated=repeated)
        save(path, dict(raw, visited=5, parts=4, mesh=mesh))
        run("audit", "scan.json", code=code)
    for change in ({"schema": "unknown"}, {"viewport": dict(status="skipped", triangles=0)},
                   {"mesh": dict(raw["mesh"], omitted=1)}, {"visited": 0}):
        save(path, dict(raw, **change))
        run("audit", "scan.json", code=2)
    for change in ({"id": 123}, {"faces": 0}, {"placements": 0}, {"references": 1}):
        bad = copy.deepcopy(raw)
        bad["mesh"]["groups"][0].update(change)
        save(path, bad)
        run("audit", "scan.json", code=2)
    save(work / "brc.json", dict(policy, bindings={"mesh": {"object:1": "a.glb"}}))
    run("profiles", code=2)
    save(work / "brc.json", policy)
    return one["id"]


def sync(run, work, asset):
    build = run("optimize", "Props", "--out", "Import1", "--brief")
    assert build["delivery"]["sources"]["a.glb"] == asset
    args = ("sync", "Import1/handoff.json", "--out", "Review1", "--studs-per-meter", "2")
    plan = run(*args, "--plan")
    assert plan["status"] == "planned" and not (work / "Review1").exists()
    ready = run(*args)
    assert ready["rows"] == plan["rows"] == json.loads((work / ready["index"]).read_bytes())
    version, row, alias = ready["rows"]
    assert version == "brc-sync-1" and row[1:] == alias[1:] and len(row) == 9
    assert ready["templates"] == ["BRC_" + row[1]]
    run(*args, code=2)
    directory = work / "Import1"
    entries = json.loads((directory / "handoff.json").read_bytes())
    output = entries[asset]
    check = run("verify", output["path"], "--sha256", output["sha256"])
    assert row[2:] == [check["mesh_parts"]] + [
        2 * n for key in ("min", "max") for n in check["bounds"][key]
    ]
    for scale in ("0", "nan", "1e90", "1e-80"):
        run("sync", "Import1/handoff.json", "--studs-per-meter", scale, code=2)
    bad = directory / "bad.json"
    other = directory / "other.glb"
    other.write_bytes(b"not a GLB")
    invalid = ("sync", "Import1/bad.json", "--out", "NoWrite")
    for alias, code in (("oak_0123456789ac", 0), ("oak_0123456789ab", 2)):
        save(bad, {"Oak_0123456789ab": output, alias: output})
        run(*invalid, "--plan", code=code)
        run(*invalid, "--plan", "--against", "Import1/handoff.json", code=code)
    run(*invalid, code=2)
    for entry in (dict(output, sha256="0"*64), dict(output, unknown=0),
                  dict(output, path="Props/a.glb"), dict(output, path="../a.glb"),
                  dict(output, path="Import1/other.glb"),
                  dict(path="Import1/other.glb", sha256=hashlib.sha256(other.read_bytes()).hexdigest())):
        save(bad, {**entries, "other_0123456789ab": entry})
        run(*invalid, code=2)
    bad.write_text('{"%s":{},"%s":%s}' % (asset, asset, json.dumps(output)))
    run(*invalid, code=2)
    bad.write_bytes(b" " * (1 << 20) + b"{}")
    run(*invalid, code=2)
    save(bad, {f"part_{n:012x}": output for n in range(513)})
    run(*invalid, code=2)
    assert not (work / "NoWrite").exists()
    return entries


@contextmanager
def watch_events(exe, work, *args):
    lines = queue.Queue()
    with subprocess.Popen([exe, *args, "--debounce-ms", "250", "--json"], cwd=work,
                          stdout=subprocess.PIPE) as proc:
        def collect():
            for line in proc.stdout:
                lines.put(line)

        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        try:
            yield proc, lines
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            reader.join(timeout=10)


@contextmanager
def watch_after_lock(exe, work, path, *args):
    # Metadata remains readable during a Windows sharing violation.
    # Unlocking changes no timestamps, so only an idle retry can recover.
    import _winapi

    with ExitStack() as running:
        handle = _winapi.CreateFile(str(path), _winapi.GENERIC_READ, 0, 0, _winapi.OPEN_EXISTING, 0, 0)
        try:
            proc, lines = running.enter_context(watch_events(exe, work, *args))
            error = json.loads(lines.get(timeout=30))
            assert error["exit"] == 2, error
            time.sleep(3.75)
            assert proc.poll() is None and lines.empty()
        finally:
            _winapi.CloseHandle(handle)
        yield error, lines


def stream(exe, work, image):
    if os.name == "nt":
        with watch_after_lock(exe, work, image, "watch") as (error, lines):
            row = error["result"]["assets"][0]
            assert row["status"] == "failed" and "os error 32" in row["error"], error
            assert row["source_sha256"] and "external_images" not in row
            old = image.stat()
            temp = work / "incoming"
            temp.write_bytes(png(16, 144, 42))
            assert temp.stat().st_size == old.st_size and temp.read_bytes() != image.read_bytes()
            os.utime(temp, ns=(old.st_atime_ns, old.st_mtime_ns))
            temp.replace(image)
            assert image.stat().st_mtime_ns == old.st_mtime_ns
            ready = json.loads(lines.get(timeout=30))
            assert ready["exit"] == 0 and ready["result"]["status"] == "ready", ready
            assert len(ready["result"]["changes"]["changed"]) == 2, ready

    # Watch a real process across a failed change, a burst of writes and recovery.
    with watch_events(exe, work, "watch") as (proc, lines):
        def event():
            return json.loads(lines.get(timeout=30))

        assert event()["result"]["status"] == "unchanged"
        image.write_bytes(b"invalid")
        assert event()["exit"] != 0
        for n in range(3):
            image.write_bytes(png(12, 144, n+40))
            time.sleep(0.03)
        ready = event()
        assert ready["exit"] == 0 and ready["result"]["status"] == "ready", ready

        def replace(path, data):
            old = path.stat()
            assert old.st_size == len(data) and data != path.read_bytes()
            temp = work / "incoming"
            temp.write_bytes(data)
            os.utime(temp, ns=(old.st_atime_ns, old.st_mtime_ns))
            temp.replace(path)
            assert path.stat().st_mtime_ns == old.st_mtime_ns
            return event()

        source = image.parent / "a.glb"
        original = source.read_bytes()
        assert replace(source, b"!" * len(original))["exit"] != 0
        assert replace(source, original)["result"]["status"] == "unchanged"
        ready = replace(image, png(16, 144, 42))
        assert len(ready["result"]["changes"]["changed"]) == 2, ready
        policy = work / "brc.json"
        ready = replace(policy, policy.read_bytes().replace(b'"parts": 24', b'"parts": 23'))
        assert ready["result"]["changes"]["changed"] == [], ready
        (work / "runs" / "ignored.glb").write_bytes(b"unrelated")
        time.sleep(3.75)
        assert lines.empty() and proc.poll() is None


def review_restart(exe, run, work, args, ready):
    def snapshot():
        return {p: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).digest() if p.is_file() else None)
                for p in (work / ready["revision"]).parent.rglob("*")}

    def check(reply):
        assert reply["status"] == "unchanged"
        for key in ("revision", "fingerprint", "report"):
            assert reply[key] == ready[key]
        assert reply["manifest"] == ready["sync"]["manifest"]
        assert reply["sync"]["index"] == ready["sync"]["index"]
        for key in ("html", "report", "html_sha256", "report_sha256"):
            assert reply["review"][key] == ready["review"][key]
        assert "changes" not in reply and "build" not in reply
        assert "comparisons" not in reply["review"]
        assert all(key not in json.dumps(reply) for key in ('"proposal"', '"updates"', 'updates.json'))

    before = snapshot()
    for mode in ("--once", "--plan"):
        check(run(*args, mode))
        assert snapshot() == before
    with watch_events(exe, work, *args) as (proc, lines):
        first = json.loads(lines.get(timeout=30))
        assert first["exit"] == 0
        check(first["result"])
        time.sleep(3.75)
        assert proc.poll() is None and lines.empty()
    assert snapshot() == before


def review_updates(exe, run, work):
    models = work / "Models"
    models.mkdir()
    prop = models / "prop.glb"
    fixture(prop)
    fixture(models / "other.glb", black=True)
    for i, name in enumerate(("pier.glb", "barrel.glb")):
        (models / name).write_bytes(triangle(embedded=png(10+i, 100, 66)))
    ids = {row["path"]: row["id"] for row in run("audit", "Models")["assets"]}
    expected = {ids["prop.glb"]: ["World/<script>", "World/Pier"],
                ids["pier.glb"]: ["World/Barrel"], ids["barrel.glb"]: ["World/Łódź & East"]}
    hosts = [dict(id=key, path=path) for key, paths in expected.items() for path in paths]
    hosts.append(dict(id=ids["other.glb"], path="World/prop.glb"))
    handoff = dict(schema="brc.studio-handoff.v1", reports=[studio_report()], placements=hosts)
    save(work / "hosts.json", handoff)
    args = ("watch", "Models", "--out", "Updates", "--audit", "hosts.json")
    for bad in ("Models/cache", "Updates", "Updates/cache", "runs/cache"):
        run(*args, "--cache-dir", bad, "--plan", code=2)
    args += ("--cache-dir", "Reuse")
    assert run(*args, "--plan")["status"] == "planned"
    assert not (work / "Reuse").exists() and not (work / "Updates").exists()
    continuous = args
    args += ("--once",)
    baseline = run(*args)
    assert baseline["review"]["status"] == "baseline" and not baseline["review"]["comparisons"]
    assert "proposal" not in baseline["review"] and baseline["build"]["cache"]["misses"] == 4
    if os.name == "nt":
        with watch_after_lock(exe, work, work / "hosts.json", *continuous) as (error, lines):
            assert "os error 32" in error["error"], error
            assert json.loads(lines.get(timeout=30))["result"]["status"] == "unchanged"
    assert run(*args)["status"] == "unchanged"
    assert run("watch", "Models", "--out", "Updates", "--audit", "hosts.json", "--once")["status"] == "unchanged"
    save(work / "Reuse/nested.json", handoff)
    run("watch", "Models", "--out", "Updates", "--cache-dir", "Reuse",
        "--audit", "Reuse/nested.json", "--plan", code=2)
    save(work / "hosts.json", dict(handoff, placements=hosts + hosts))
    run(*args, code=2)
    save(work / "hosts.json", handoff)
    for i, name in enumerate(("prop.glb", "pier.glb", "barrel.glb")):
        (models / name).write_bytes(triangle(embedded=png(120+i, 100, 66)))
    result = run(*args)
    assert result["build"]["cache"]["hits"] == 1 and result["build"]["fit_calls"] == 3
    assert sorted(result["changes"]["changed"]) == sorted(expected)
    review = result["review"]
    assert review["status"] == "verified" and review["comparisons"] == 3
    assert "&lt;script&gt;" in (work / review["html"]).read_text(encoding="utf-8")
    items = json.loads((work / review["report"]).read_bytes())["items"]
    assert len(items) == 3 and {item["id"]: item["placements"] for item in items} == expected
    for item in items:
        comparison = item["comparison"]
        views = json.loads((work / comparison["report"]).read_bytes())["views"]
        assert len(views) == 5 and all(v["passed"] for v in views)
    index = json.loads((work / review["proposal"]["index"]).read_bytes())
    full = json.loads((work / result["sync"]["index"]).read_bytes())
    assert index[0] == "brc-sync-1" and len(index) == 4
    assert {row[0] for row in index[1:]} == set(expected) and all(row in full for row in index)
    review_restart(exe, run, work, continuous, result)
    fixture(prop, alpha=True)
    second = work / result["revision"]
    missing = work / comparison["html"]
    page = missing.read_bytes()
    missing.unlink()
    run(*args, code=2)
    missing.write_bytes(page)
    fit = json.loads((second / "report.json").read_bytes())["assets"][0]["fit"]
    for path in [second / name for name in ("sync.json", "report.json", "revision.json", "revision.sha256",
                                              "updates.json", "review.json", "index.html", "complete")] + [
            work / comparison["report"], work / comparison["html"], work / fit["control"]["reference"]]:
        data = path.read_bytes()
        path.write_bytes(data + b" ")
        run(*args, code=2)
        path.write_bytes(data)
    blocked = run(*args, code=1)
    assert blocked["status"] == "blocked" and "sync" not in blocked
    failed = work / blocked["revision"]
    assert all(not (failed / name).exists() for name in ("sync.json", "updates.json", "complete"))
    assert json.loads((failed / "review.json").read_bytes())["items"][0]["comparison"]["status"] == "unsupported"
    # A mapped, passing edit sorts before the unsupported prop. The later
    # failure must withhold even the already collected Sync row.
    barrel = models / "barrel.glb"
    saved_barrel = barrel.read_bytes()
    barrel.write_bytes(triangle(embedded=png(200, 100, 66)))
    mixed = run(*args, code=1)
    assert mixed["status"] == "blocked" and mixed["previous"] == result["revision"]
    assert "proposal" not in mixed["review"] and "sync" not in mixed
    failed = work / mixed["revision"]
    assert all(not (failed / name).exists() for name in ("sync.json", "updates.json", "complete"))
    items = json.loads((failed / "review.json").read_bytes())["items"]
    assert [(row["path"], row["comparison"]["status"]) for row in items] == [
        ("barrel.glb", "verified"), ("prop.glb", "unsupported")]
    assert items[0]["output_changed"] and items[0]["placements"] == expected[ids["barrel.glb"]]
    barrel.write_bytes(saved_barrel)
    prop.write_bytes(triangle())
    (models / "foo.png").write_bytes(png(14, 17, 18))
    blocked = run(*args, code=1)
    assert blocked["previous"] == result["revision"] and blocked["review"]["status"] == "blocked"
    fixture(prop)
    recovered = run(*args)
    assert recovered["previous"] == result["revision"] and recovered["build"]["fit_calls"] == 0
    # A thin stripe passes the folder score but vanishes under the atlas
    # ceiling. The independent visual gate must retain all five views.
    policy = json.loads((work / "brc.json").read_bytes())
    policy["profiles"]["standard"]["texture_bytes"] = 32768
    save(work / "brc.json", policy)
    stripe = rgb_png(256, 256, [(b"\x00" if y == 64 else b"\xff") * 768 for y in range(256)])
    prop.write_bytes(triangle(embedded=stripe))
    blocked = run(*args, code=1)
    assert blocked["status"] == "blocked" and "sync" not in blocked
    failed = work / blocked["revision"]
    assert all(not (failed / name).exists() for name in ("sync.json", "updates.json", "complete"))
    verdict = json.loads((failed / "review.json").read_bytes())["items"][0]["comparison"]
    assert verdict["status"] == "failed" and "lost_base_texture" in verdict["failed_checks"]
    assert (work / verdict["html"]).is_file()
    assert len(json.loads((work / verdict["report"]).read_bytes())["views"]) == 5


def check(exe, work):
    from test_glb_structure import doors, encode_glb

    run = runner(exe, work)
    planned = run("init", "--plan")
    assert not (work / "brc.json").exists()
    policy = run("init")["policy"]
    assert policy == planned["policy"]
    props = work / "Props"
    props.mkdir()
    source = props / "a.glb"
    source.write_bytes(triangle())
    twin = props / "b.glb"
    twin.write_bytes(source.read_bytes())
    image = props / "foo.png"
    image.write_bytes(png(175, 100, 25))
    asset = audit(run, work, policy, source)
    assert run("watch", "--plan")["status"] == "planned"
    save(work / "limits.json", policy["profiles"]["standard"])
    assert run("watch", "--combined", "limits.json", "--plan")["status"] == "planned"
    assert not (work / "runs").exists() and not (work / "Revisions").exists()
    run("watch", "--out", "Props/out", "--plan", code=2)
    run("watch", "--out", "../out", "--once", code=2)
    entries = sync(run, work, asset)
    first = run("watch", "--once")
    assert first["status"] == "ready" and first["previous"] is None
    root = work / "Revisions"
    assert (root / "r000001" / "complete").is_file()
    assert run("watch", "--once")["status"] == "unchanged"
    index = work / first["sync"]["index"]
    original = index.read_bytes()
    index.write_bytes(b'["brc-sync-1"]')
    run("watch", "--once", code=2)
    index.write_bytes(original)
    run("watch", "--once", "--studs-per-meter", "2", code=2)
    (root / "r000002").mkdir()  # Interrupted revisions are preserved and skipped.
    image.write_bytes(png(135, 80, 120))
    second = run("watch", "--once")
    assert second["previous"] == first["revision"] and Path(second["revision"]).name == "r000003"
    assert second["changes"]["changed"] == sorted(entries)
    first_path = work / first["sync"]["manifest"]
    assert json.loads(first_path.read_bytes()).keys() == entries.keys()
    check_sync = run("sync", second["sync"]["manifest"], "--against", "Import1/handoff.json")
    assert second["changes"] == check_sync["changes"]
    stream(exe, work, image)
    policy["profiles"]["standard"]["parts"] = 0
    save(work / "brc.json", policy)
    blocked = run("watch", "--once", code=1)
    assert blocked["status"] == "blocked" and "sync" not in blocked
    policy["profiles"]["standard"]["parts"] = 24
    save(work / "brc.json", policy)
    twin.unlink()
    fixture(props / "glass.glb", alpha=True)
    mixed = run("watch", "--once")
    assert len(mixed["sync"]["skipped_modules"]) == 1
    assert mixed["changes"]["removed"] == sorted(set(entries) - {asset})
    assert mixed["changes"]["unchanged"] == [asset]
    source.unlink()
    modules = run("watch", "--once")
    assert modules["sync"]["glbs"] == 0 and "index" not in modules["sync"]
    run("sync", modules["sync"]["manifest"], code=2)
    manifest = work / modules["sync"]["manifest"]
    artifact = work / next(iter(json.loads(manifest.read_bytes()).values()))["path"]
    artifact.write_bytes(b"corrupt")
    run("watch", "--once", code=2)

    # This door at 0.28 m/stud produced identical index bytes but a different
    # f64 after parsing. An unchanged restart must accept the original bytes.
    doors_dir = work / "Doors"
    doors_dir.mkdir()
    (doors_dir / "door.glb").write_bytes(encode_glb(*doors()))
    scale = "3.5714285714285716"
    args = ("watch", "Doors", "--out", "DoorHistory", "--once", "--studs-per-meter", scale)
    first = run(*args)
    repeat = run(*args)
    assert repeat["status"] == "unchanged" and repeat["revision"] == first["revision"]
    regenerated = run("sync", first["sync"]["manifest"], "--out", "DoorReview",
                      "--studs-per-meter", scale)
    assert (work / regenerated["index"]).read_bytes() == (work / first["sync"]["index"]).read_bytes()
    review_updates(exe, run, work)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check(Path(sys.argv[1]).resolve(), Path(temp))
    print("Local project checks passed")
