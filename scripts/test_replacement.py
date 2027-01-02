"""Disposable MIT door fixture. Run from a checkout with the release CLI and Lune."""

import argparse
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

from lifecycle_door import source
from test_glb_structure import chunks, encode_glb, read


def dense_door(n=12):
    """Subdivide each box face without changing hinges, shared meshes or materials."""
    doc, data = chunks(source(2))
    buf = bytearray()

    def accessor(rows, fmt, **fields):
        buf.extend(bytes(-len(buf) % 4))
        start = len(buf)
        for row in rows:
            buf.extend(struct.pack("<" + fmt, *row))
        views.append(dict(buffer=0, byteOffset=start, byteLength=len(buf) - start))
        accessors.append(dict(bufferView=len(views) - 1, count=len(rows), **fields))
        return len(accessors) - 1

    views, accessors = [], []
    for mesh in doc["meshes"]:
        prim, = mesh["primitives"]
        attr = prim["attributes"]
        box = read(doc, data, attr["POSITION"])
        normals = read(doc, data, attr["NORMAL"])
        pos, normal, indices = [], [], []
        for face in range(0, 24, 4):
            a, b, _, d = box[face:face + 4]
            for y in range(n + 1):
                for x in range(n + 1):
                    i = len(pos)
                    pos.append(tuple(p + ((q - p) * x + (r - p) * y) / n for p, q, r in zip(a, b, d)))
                    normal.append(normals[face])
                    if x < n and y < n:
                        indices.extend((j,) for j in (i, i + 1, i + n + 2, i, i + n + 2, i + n + 1))
        attr["POSITION"] = accessor(pos, "3f", type="VEC3", componentType=5126,
                                    min=list(map(min, zip(*pos))), max=list(map(max, zip(*pos))))
        attr["NORMAL"] = accessor(normal, "3f", type="VEC3", componentType=5126)
        prim["indices"] = accessor(indices, "H", type="SCALAR", componentType=5123)
    doc.update(bufferViews=views, accessors=accessors, buffers=[dict(byteLength=len(buf))])
    return encode_glb(doc, buf)


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")


def boxes(glb, expected):
    # Decode the actual optimized nodes, mesh links and local geometry. Lune
    # supplies box stand-ins for the five MeshParts in each verified GLB.
    doc, raw = chunks(glb.read_bytes())
    original, _ = chunks(expected)
    assert doc["nodes"] == original["nodes"] and doc["scenes"] == original["scenes"]
    result = []

    def walk(index, parent):
        node = doc["nodes"][index]
        center = [a + b for a, b in zip(parent, node["translation"], strict=True)]
        if "mesh" in node:
            prim, = doc["meshes"][node["mesh"]]["primitives"]
            vertices = read(doc, raw, prim["attributes"]["POSITION"])
            assert all(min(axis) == -max(axis) < 0 for axis in zip(*vertices))
            result.append(dict(name=node["name"], position=center, size=[max(axis) * 2 for axis in zip(*vertices)]))
        for child in node.get("children", []):
            walk(child, center)

    walk(0, [0, 0, 0])
    assert len(result) == 5
    return result


def test(args):
    root = Path(__file__).resolve().parents[1]
    work = args.out.resolve()
    work.mkdir(parents=True)
    exe = args.brc.resolve()

    def cli(label, *cmd):
        run = subprocess.run([exe, *cmd, "--json"], cwd=work, capture_output=True, timeout=120)
        (work / f"{label}.json").write_bytes(run.stdout)
        reply = json.loads(run.stdout)
        assert run.returncode == reply["exit"] == 0, reply
        return reply["result"]

    def lune():
        subprocess.run([args.lune, "run", "studio/Sync/tests/sync.luau", package, work],
                       cwd=root, check=True, timeout=120)

    def prepare(out, snapshot="snapshot.json", rejected=None, project=work):
        cmd = [sys.executable, "-B", root / "scripts/replacement.py", snapshot, "--out", out, "--brc", exe]
        run = subprocess.run(cmd, cwd=project, capture_output=True, timeout=180, text=True)
        if rejected:
            assert run.returncode != 0 and rejected in run.stderr, run.stderr
            assert not (project / out / "replacement.json").exists()
            (work / f"{out}.log").write_text(run.stderr, encoding="utf-8")
        else:
            assert run.returncode == 0, run.stderr
            print(run.stdout.strip())

    package = work / "BRCSync.rbxmx"
    subprocess.run([args.rojo, "build", "studio/Sync", "-o", package], cwd=root, check=True)
    cli("capabilities", "--capabilities")
    cli("profiles", "profiles")
    prop = work / "Props/Doors/Door.glb"
    prop.parent.mkdir(parents=True)
    original = dense_door()
    prop.write_bytes(original)
    asset, = cli("project", "audit", "Props")["assets"]
    sku = asset["id"]
    assert asset["triangles"] == 8640

    # Start with a real, high-detail managed visual of the very same source.
    before = cli("baseline", "optimize", prop.relative_to(work), "--format", "glb", "--preserve-structure",
                 "--target", "roblox-detailed", "--multi-angle", "--out", "Previous")
    item, = before["delivery"]["items"].values()
    assert cli("old-handoff", "handoff", "Previous/handoff.json")["gate_passed"]
    old = cli("old-verify", "verify", item["path"], "--sha256", item["sha256"])
    assert old["triangles"] == 8640 and old["gate_passed"]
    sync = cli("old-sync", "sync", "Previous/handoff.json", "--plan")["rows"]
    sync[1][0] = sku
    save(work / "before.json", dict(sync=sync, sha256=item["sha256"], boxes=boxes(work / item["path"], original)))
    lune()

    budget = dict(triangles=600, texture_bytes=1310720, packet_bytes=3200000, parts=24)
    save(work / "brc.json", dict(version=1, profiles=dict(standard=budget)))
    with tempfile.TemporaryDirectory(dir=work) as temp:
        project, outside = Path(temp) / "project", Path(temp) / "outside"
        shutil.copytree(work / "Props", project / "Props")
        for name in ("snapshot.json", "brc.json"):
            shutil.copyfile(work / name, project / name)
        outside.mkdir()
        runs = project / "runs"
        runs.write_bytes(b"keep")
        prepare("WrongType", rejected="local runs directory", project=project)
        assert runs.read_bytes() == b"keep"
        runs.unlink()
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(outside), str(runs))
        else:
            runs.symlink_to(outside, target_is_directory=True)
        prepare("Redirected", rejected="local runs directory", project=project)
        assert not list(outside.iterdir())
        assert not (project / "Redirected").exists()
    prop.write_bytes(source(1))
    prepare("Changed", rejected="Source changed")
    prop.write_bytes(original)
    snapshot = json.loads((work / "snapshot.json").read_bytes())
    snapshot["hosts"][1]["key"] = snapshot["hosts"][0]["key"]
    save(work / "duplicate.json", snapshot)
    prepare("Duplicate", "duplicate.json", "duplicate BRCPlacement")
    # A second path with identical content reuses the fit, but still consumes budget.
    alias = prop.with_name("Twin.glb")
    alias.write_bytes(original)
    audit = cli("alias-inventory", "audit", "Props")
    twin, = [a for a in audit["assets"] if a["id"] != sku]
    snapshot = json.loads((work / "snapshot.json").read_bytes())
    snapshot["hosts"][0]["id"] = snapshot["handoff"]["placements"][0]["id"] = twin["id"]
    save(work / "aliases.json", snapshot)
    prepare("Combined", "aliases.json", "Combined triangles")
    assert len(list((work / "Combined").glob("*/build.json"))) == 1
    alias.unlink()
    prepare("Review")
    folder = work / "Review" / sku
    result = json.loads((folder / "build.json").read_bytes())["result"]
    fit = result["selected"]
    assert 0 < fit["actual"]["triangles"] <= 600
    structure = fit["structure"].copy()
    assert 0 < structure.pop("stored_triangles") < fit["actual"]["triangles"]
    assert structure == dict(nodes=8, meshes=3, mesh_instances=5, stored_primitives=3)
    delivery, = result["delivery"]["items"].values()
    save(work / "after.json", dict(sha256=delivery["sha256"], boxes=boxes(work / delivery["path"], original)))
    assert (folder / "Views/index.html").is_file()
    lune()
    print(json.dumps(dict(old=old["triangles"], actual=fit["actual"], limits=result["limits"],
                          structure=fit["structure"], sha256=delivery["sha256"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--brc", type=Path, required=True)
    parser.add_argument("--rojo", default="rojo")
    parser.add_argument("--lune", default="lune")
    test(parser.parse_args())
