"""Mixed module and static GLB handoffs using only local BRC outputs."""

import json
import os
import sys
import tempfile
from pathlib import Path

from test_kit import fixture, runner
from test_source import digest
from test_worker import mcp_server


def check(exe, work):
    run = runner(exe, work)
    fixture(work / "input.glb")
    glb = run("optimize", "input.glb", "--format", "glb")["selected"]
    module = run("optimize", "input.glb", "--format", "module")["selected"]
    mesh = dict(path=glb["glb"], sha256=glb["glb_sha256"].upper())
    script = dict(path=module["module"], sha256=digest(work / module["module"]))
    size = glb["glb_bytes"]
    manifest = work / "approved.json"
    audit = ("handoff", manifest.name)

    def approve(**items):
        manifest.write_text(json.dumps(items), encoding="utf-8")

    # Compare expected identities independently of the current files' verdicts.
    old = work / "old.json"
    old.write_text(json.dumps(dict(
        same=dict(mesh, path="no-longer-present.glb"),
        converted=script, gone=mesh, updated=dict(mesh, sha256="1" * 64),
    )))
    approve(same=mesh, converted=mesh, added=script, updated=mesh)
    diff = run(*audit, "--against", old.name)
    assert diff["manifest_changes"] == dict(
        added=["added"], removed=["gone"], unchanged=["same"], changed=["converted", "updated"],
    )
    approve(same=dict(mesh, path="missing.glb"))
    unavailable = run(*audit, "--against", old.name, code=1)
    assert unavailable["manifest_changes"]["unchanged"] == ["same"]
    assert unavailable["verdicts"]["same"] == "missing"
    old.write_text('{"same":{"path":"../escape.glb","sha256":"' + "0" * 64 + '"}}')
    run(*audit, "--against", old.name, code=2)

    # A trusted digest alone cannot turn the input mesh into a BRC export.
    raw = dict(path="input.glb", sha256=digest(work / "input.glb"))
    approve(
        mesh=mesh,
        script=script,
        raw=raw,
        missing=dict(mesh, path="lost.glb"),
        wrong=dict(mesh, sha256="0" * 64),
    )
    result = run(*audit, "--verdicts-out", "report.json", code=1)
    assert result["verdicts"] == dict(
        mesh="ok", script="ok", raw="corrupt", missing="missing", wrong="swapped"
    )
    assert json.loads((work / "report.json").read_bytes()) == result["verdicts"]
    item = result["items"]["mesh"]
    assert item["sha256"] == item["expected_sha256"] == glb["glb_sha256"]
    assert item["glb_bytes"] == size and item["triangles"] == item["mesh_parts"] == 1
    assert "packet_bytes" not in item and "module_bytes" not in item
    assert result["items"]["script"]["packet_bytes"] == module["actual"]["packet_bytes"]
    assert result["items"]["wrong"]["sha256"] == item["sha256"]

    approve(array=[mesh["path"], mesh["sha256"]])
    run(*audit, code=2)
    for path in ("../escape.glb", "input.gltf", "lost.glb.tmp"):
        approve(bad=dict(mesh, path=path))
        run(*audit, code=2)
    approve(mesh=mesh, MESH=script)
    run(*audit, code=2)

    # A matching digest with the wrong extension cannot satisfy a search
    # or become a successful duplicate of a different format.
    stock = work / "stock"
    stock.mkdir()
    decoy = stock / "renamed.rbxmx"
    decoy.write_bytes((work / mesh["path"]).read_bytes())
    approve(mesh=dict(mesh, path="lost.GLB"), wrong=dict(mesh, path="stock/renamed.rbxmx"))
    search = (*audit, "--search", "stock", "--deduplicate")
    assert run(*search, code=1)["verdicts"] == dict(mesh="missing", wrong="corrupt")
    nested = stock / "nested"
    nested.mkdir()
    saved = nested / "other.GLB"
    saved.write_bytes(decoy.read_bytes())
    assert run(*search, code=1)["verdicts"] == dict(mesh="ok", wrong="corrupt")
    assert run(*search, "--revoke", mesh["sha256"])["verdicts"] == dict(
        mesh="revoked", wrong="revoked"
    )

    (stock / "unapproved.glb").write_bytes((work / "input.glb").read_bytes())
    approve(raw=raw)
    stage = (*search, "--stage", "delivery")
    dest = work / "delivery"
    assert run(*stage, code=1)["verdicts"] == {"raw": "corrupt"}
    assert not list(dest.iterdir())

    approve(mesh=mesh, second=mesh, script=script)
    options = (*stage, "--search", "runs")
    limited = run(*options, "--glb-bytes", str(size - 1), "--exclude", "script", code=1)
    assert limited["verdicts"] == dict(
        mesh="over_budget", second="over_budget", script="excluded"
    )
    assert limited["items"]["mesh"]["excess"] == {"glb_bytes": 1}
    assert not list(dest.iterdir())
    result = run(*options, "--glb-bytes", str(size))
    assert result["verdicts"] == dict(mesh="ok", second="duplicate", script="ok")
    assert result["items"]["mesh"]["stage"] == "copied"
    assert {p.name for p in dest.iterdir()} == {"mesh.glb", "script.rbxmx"}
    assert digest(dest / "script.rbxmx") == script["sha256"]
    delivered = dest / "mesh.glb"
    assert digest(delivered) == glb["glb_sha256"]
    assert run(*options)["items"]["mesh"]["stage"] == "verified_existing"
    # A previous shipment may already contain the second SKU before it becomes an alias.
    for entry, ext, other in ((mesh, "glb", "rbxmx"), (script, "rbxmx", "glb")):
        approve(A=entry, B=entry)
        alias = dest / f"B.{ext}"
        alias.write_bytes(b"stale")
        failed = run(*options, code=1)
        assert failed["verdicts"] == dict(A="ok", B="stage_failed")
        # Excluding B cannot hide a recalled copy from an earlier manifest.
        excluded = (*options, "--exclude", "B")
        recalled = run(*excluded, "--revoke", digest(alias), code=1)
        assert recalled["verdicts"] == dict(A="ok", B="revoked_staged")
        assert recalled["items"]["B"]["sha256"] == digest(alias)
        assert not recalled["gate_passed"]
        assert run(*excluded, "--revoke", "0" * 64)["verdicts"]["B"] == "excluded"
        assert alias.read_bytes() == b"stale"
        alias.write_bytes((work / entry["path"]).read_bytes())
        assert run(*options)["verdicts"]["B"] == "duplicate"
        alias.unlink()
        alias.mkdir()
        assert run(*excluded, "--revoke", "0" * 64, code=1)["verdicts"]["B"] == "stage_failed"
        alias.rmdir()
        assert run(*excluded, "--revoke", "0" * 64)["verdicts"]["B"] == "excluded"
        if os.name != "nt":
            alias.symlink_to(work / entry["path"])
            assert run(*options, code=1)["verdicts"]["B"] == "stage_failed"
            assert run(*excluded, "--revoke", "0" * 64, code=1)["verdicts"]["B"] == "stage_failed"
            assert alias.is_symlink()
            alias.unlink()
        opposite = dest / f"B.{other}"
        opposite.write_bytes(b"old format")
        assert run(*options, code=1)["verdicts"]["B"] == "stage_failed"
        assert not alias.exists() and opposite.read_bytes() == b"old format"
        opposite.unlink()
        (dest / f"A.{ext}").unlink()
    approve(mesh=script)
    assert run(*options, code=1)["verdicts"] == {"mesh": "stage_failed"}
    assert run(*options, "--revoke", script["sha256"], code=1)["verdicts"] == {"mesh": "revoked_staged"}
    assert not (dest / "mesh.rbxmx").exists() and digest(delivered) == glb["glb_sha256"]
    approve(mesh=mesh, second=mesh, script=script)
    recalled = run(*options, "--revoke", mesh["sha256"], "--exclude", "mesh", code=1)
    assert recalled["verdicts"] == dict(mesh="revoked_staged", second="revoked", script="ok")
    assert digest(delivered) == glb["glb_sha256"]
    delivered.write_bytes(b"stale")
    stale = run(*options, "--exclude", "second", code=1)
    assert stale["verdicts"]["mesh"] == "stage_failed" and delivered.read_bytes() == b"stale"

    with mcp_server(exe, work) as rpc:
        tool = next(t for t in rpc("tools/list")["tools"] if t["name"] == "brc_handoff")
        assert "glb_bytes" in tool["inputSchema"]["properties"]
        args = dict(manifest=manifest.name, glb_bytes=size, module_bytes=0, packet_bytes=0)
        reply = rpc("tools/call", {"name": "brc_handoff", "arguments": args})["structuredContent"]
        assert reply["exit"] == 1
        assert reply["result"]["verdicts"] == dict(mesh="ok", second="ok", script="over_budget")

    if os.name != "nt":
        outside = work.parent / "outside.glb"
        outside.write_bytes(saved.read_bytes())
        (work / "link.glb").symlink_to(outside)
        approve(escape=dict(mesh, path="link.glb"))
        assert run(*audit, code=1)["verdicts"] == {"escape": "inaccessible"}
        # A link's target cannot change the manifest's chosen verifier.
        (work / "module.glb").symlink_to(work / script["path"])
        approve(disguised=dict(script, path="module.glb"))
        assert run(*audit, code=1)["verdicts"] == {"disguised": "corrupt"}
        delivered.unlink()
        delivered.symlink_to(saved)
        approve(mesh=mesh)
        assert run(*stage, code=1)["verdicts"] == {"mesh": "stage_failed"}
        assert delivered.is_symlink() and digest(saved) == glb["glb_sha256"]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
        root = Path(folder) / "workspace"
        root.mkdir()
        check(Path(sys.argv[1]).resolve(), root)
    print("mixed handoff checks passed")
