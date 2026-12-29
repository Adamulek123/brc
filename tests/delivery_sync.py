"""Black-box delivery → sync test for two different, single-mesh opaque props."""

import argparse
import hashlib
import json
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def geometry(path):
    # Independent check of bounds, using actual interleaved POSITION bytes.
    data = path.read_bytes()
    end = 20 + struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20:end])
    (mesh,) = doc["meshes"]
    (primitive,) = mesh["primitives"]
    pos = doc["accessors"][primitive["attributes"]["POSITION"]]
    assert pos["componentType"] == 5126 and pos["type"] == "VEC3"
    view = doc["bufferViews"][pos["bufferView"]]
    start = end + 8 + view.get("byteOffset", 0) + pos.get("byteOffset", 0)
    axes = list(
        zip(
            *(
                struct.unpack_from("<3f", data, start + i * view.get("byteStride", 12))
                for i in range(pos["count"])
            )
        )
    )
    return [min(axis) for axis in axes] + [max(axis) for axis in axes]


def test(args):
    root, brc, verifier = args.out, args.brc, args.verifier or args.brc
    root.mkdir()
    scripts = Path(__file__).resolve().parent
    prepare = args.sync / "prepare.py"
    files = [
        brc,
        verifier,
        args.base,
        args.replacement,
        scripts / "delivery_sync.py",
        scripts / "placements.luau",
        scripts / "delivery_bounds.luau",
        *sorted(p for p in args.sync.rglob("*") if p.is_file()),
    ]

    def snapshot():
        return {str(p): sha(p) for p in files}

    before = snapshot()
    save(root / "inputs.json", before)

    def run(*cmd, cwd=root, expect=0):
        argv = list(map(str, cmd))
        start = time.monotonic()
        result = subprocess.run(
            argv, cwd=cwd, capture_output=True, timeout=120, check=False
        )
        out = result.stdout.decode("utf-8", "replace")
        err = result.stderr.decode("utf-8", "replace")
        entry = {
            "cwd": str(cwd),
            "argv": argv,
            "seconds": round(time.monotonic() - start, 3),
            "exit": result.returncode,
            "stdout": out,
            "stderr": err,
        }
        with (root / "commands.jsonl").open("a", encoding="utf-8") as log:
            print(json.dumps(entry), file=log)
        if result.returncode != expect:
            raise AssertionError(
                f"{argv} exited {result.returncode}, expected {expect}\n{out}{err}"
            )
        return out if not expect else err or out

    def native(*cmd, **kwargs):
        reply = json.loads(run(*cmd, **kwargs))
        assert reply["exit"] == kwargs.get("expect", 0), reply
        return reply["result"]

    scale = args.studs_per_meter

    def index(manifest, dest, cli=verifier, **kwargs):
        return run(
            sys.executable,
            "-B",
            prepare,
            manifest,
            dest,
            "--brc",
            cli,
            "--studs-per-meter",
            str(scale),
            **kwargs,
        )

    versions = {
        str(cli): run(cli, "--version").strip()
        for cli in dict.fromkeys([brc, verifier])
    }
    versions["lune"] = run(args.lune, "--version").strip()
    versions["python"] = sys.version
    features = native(brc, "--capabilities", "--json")
    assert features["optimize"]["out"] and features["optimize"]["compact_reply"]
    if verifier != brc:
        native(verifier, "--capabilities", "--json")

    prefix = "Long-panel-" + "x" * 37
    names = ["A-panel.glb", prefix + "-east.glb", prefix + "-west.glb"]
    ids = {
        n: Path(n).stem[:48] + "_" + hashlib.sha256(n.encode()).hexdigest()[:12]
        for n in names
    }
    changed = ids[names[-1]]
    assert len(changed) == 61 and len(set(ids.values())) == 3
    manifest = "Import/handoff.json"
    summary = {
        "versions": versions,
        "ids": ids,
        "changed": changed,
        "scale": scale,
        "revisions": [],
    }
    for rev in (1, 2):
        project = root / f"v{rev}"
        (project / "assets").mkdir(parents=True)
        for name in names:
            src = args.replacement if rev == 2 and ids[name] == changed else args.base
            shutil.copyfile(src, project / "assets" / name)
        cmd = (
            brc,
            "optimize",
            "assets",
            "--format",
            "auto",
            "--out",
            "Import",
            "--compact-reply",
            "--json",
        )
        native(*cmd, "--plan", cwd=project)
        assert not (project / "Import").exists()
        build = native(*cmd, cwd=project)
        assert (
            build["gate_passed"]
            and build["resource_passed"]
            and build["status"] == "ready"
        )
        assert build["compact_reply"] and build["delivery"]["files"] == rev
        report = read(project / build["delivery"]["report"])
        rows = read(project / manifest)
        assert (
            report["delivery"]["sources"] == ids and report["delivery"]["items"] == rows
        )
        assert {a["path"]: a["id"] for a in build["assets"]} == ids
        assert (
            set(rows) == set(ids.values())
            and len({r["path"] for r in rows.values()}) == rev
        )
        assert rows[ids[names[0]]] == rows[ids[names[1]]]
        handoff = native(brc, "handoff", manifest, "--json", cwd=project)
        assert handoff["verdicts"] == dict.fromkeys(rows, "ok")
        expected = {}
        for sku, row in rows.items():
            path, digest = project / row["path"], row["sha256"]
            assert sha(path) == digest
            checked = native(
                brc, "verify", row["path"], "--sha256", digest, "--json", cwd=project
            )
            assert checked["gate_passed"] and checked["glb_sha256"] == digest
            assert checked["mesh_parts"] == 1
            expected[sku] = [digest, 1, *(x * scale for x in geometry(path))]
        if rev == 1 and verifier != brc:
            assert "bounds" not in checked
            advice = index(manifest, "Old", brc, cwd=project, expect=1)
            assert all(x in advice for x in ("result.bounds", "--brc", "GLB bounds")), (
                advice
            )
            assert not (project / "Old/sync.json").exists()
            summary["legacy_refusal"] = advice.strip()
        index(manifest, "Ready", cwd=project)
        sync = project / "Ready/sync.json"
        version, *entries = read(sync)
        assert version == "brc-sync-1" and len(entries) == len(rows)
        assert {sku: values for sku, *values in entries} == expected
        assert list(sync.parent.iterdir()) == [sync]
        original = sha(sync)
        index(manifest, "Repeat", cwd=project)
        assert sha(project / "Repeat/sync.json") == original
        index(manifest, "Ready", cwd=project, expect=1)
        assert sha(sync) == original
        summary["revisions"].append(
            {
                "manifest": sha(project / manifest),
                "index": original,
                "actual": build["actual"],
                "limits": build["combined"],
                "advisories": [a["advisories"] for a in build["assets"]],
            }
        )

    diff = native(
        brc,
        "handoff",
        manifest,
        "--against",
        "../v1/" + manifest,
        "--json",
        cwd=root / "v2",
    )["manifest_changes"]
    assert diff["changed"] == [changed] and not diff["added"] and not diff["removed"]
    assert sorted(diff["unchanged"]) == sorted(set(rows) - {changed})
    summary["diff"] = diff
    for case in ("missing", "tampered"):
        project = root / case
        shared = rows[ids[names[0]]]["path"]
        for file in (manifest, shared, rows[changed]["path"]):
            if file == shared and case == "missing":
                continue
            dest = project / file
            dest.parent.mkdir(parents=True, exist_ok=True)
            # Replace the shared GLB with a different, structurally valid delivery.
            source = rows[changed]["path"] if file == shared else file
            shutil.copyfile(root / "v2" / source, dest)
        assert sha(project / manifest) == sha(root / "v2" / manifest)
        check = native(brc, "handoff", manifest, "--json", cwd=project, expect=1)
        summary[case] = check["verdicts"]
        assert not check["gate_passed"] and check["verdicts"][changed] == "ok"
        expected = "missing" if case == "missing" else "swapped"
        assert all(check["verdicts"][ids[n]] == expected for n in names[:2])
        err = index(manifest, "Ready", cwd=project, expect=1)
        assert (
            "digest mismatch" if case == "tampered" else Path(shared).name
        ) in err, err
        assert not (project / "Ready/sync.json").exists()

    save(root / "preparation.json", summary)
    placement = (
        args.lune,
        "run",
        scripts / "placements.luau",
        args.sync / "Sync.luau",
        changed,
    )
    try:
        summary["placements"] = run(*placement).strip()
        summary["bounds"] = run(
            args.lune,
            "run",
            scripts / "delivery_bounds.luau",
            args.sync / "Sync.luau",
            changed,
            scripts / "placements.luau",
        ).strip()
    finally:
        assert before == snapshot(), (
            "Inputs changed during acceptance. Retain evidence and rerun."
        )
    save(root / "result.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O so assertions are enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("brc", "sync", "base", "replacement", "out", "verifier", "lune"):
        parser.add_argument(
            "--" + key, type=lambda s: Path(s).resolve(), required=key != "verifier"
        )
    parser.add_argument("--studs-per-meter", type=float, default=1.0)
    test(parser.parse_args())
