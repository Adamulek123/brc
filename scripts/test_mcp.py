"""Offline directory delivery through an installed CLI, JSON Lines worker and MCP."""

import hashlib
import json
import sys
import tempfile
from pathlib import Path

from test_kit import fixture, runner
from test_source import encode_glb
from test_worker import ask, check_reply, mcp_server, text_worker


def with_degenerate(path):
    fixture(path)
    blob = path.read_bytes()
    size = int.from_bytes(blob[12:16], "little")
    scene = json.loads(blob[20 : 20 + size])
    binary = blob[28 + size :]
    scene["nodes"][0]["name"] = "Broken"
    scene["meshes"][0]["primitives"][0]["indices"] = 2
    scene["bufferViews"].append(dict(buffer=0, byteOffset=len(binary), byteLength=6))
    scene["accessors"].append(dict(bufferView=2, componentType=5121, count=6, type="SCALAR"))
    binary += bytes([0, 1, 2, 0, 0, 1])
    scene["buffers"][0]["byteLength"] = len(binary)
    path.write_bytes(encode_glb(scene, binary))


def check(exe, work):
    run = runner(exe, work)
    assets = work / "prop set"
    solid = assets / "solid"
    solid.mkdir(parents=True)
    fixture(solid / "Block.GLB")
    fixture(assets / "glass.glb", alpha=True)
    limits = dict(triangles=3000, parts=12, texture_bytes=1310720, packet_bytes=3200000)
    policy = dict(version=1, profiles=dict(standard=limits))
    (work / "brc.json").write_text(json.dumps(policy))
    cap = work / "one part.json"
    cap.write_text(json.dumps(dict(limits, parts=1)))

    with mcp_server(exe, work) as rpc, text_worker(exe, work) as worker:
        tools = {t["name"]: t["inputSchema"] for t in rpc("tools/list")["tools"]}
        props = tools["brc_optimize"]["properties"]
        assert {"auto", "glb", "module"} == set(props["format"]["enum"])
        assert props["combined"]["type"] == "string"

        def call(op, code=0, **args):
            response = rpc("tools/call", {"name": "brc_" + op, "arguments": args})
            reply = response["structuredContent"]
            check_reply(reply)
            assert reply["exit"] == code and response["isError"] == (code != 0), reply
            assert json.loads(response["content"][0]["text"]) == reply
            return reply

        # All paths exist. MCP must reject absolute paths and traversal even back into its root.
        before = set(work.rglob("*"))
        mixed = dict(input=assets.name, format="auto")
        for invalid in (
            dict(input=str(assets)),
            dict(input=f"../{work.name}/{assets.name}"),
            dict(combined=str(cap)),
            dict(combined=f"../{work.name}/{cap.name}"),
        ):
            assert call("optimize", 2, plan=True, **dict(mixed, **invalid))["error"]

        for name in ("", "..", str(work / "absolute"), "prop set/nested", "../outside", "runs", "one part.json"):
            assert call("optimize", 2, plan=True, out=name, **mixed)["error"]
        assert call("optimize", 2, fast=True, out="draft", **mixed)["error"]
        assert call("optimize", 2, plan=True, full_plan=True, **mixed)["error"]
        assert "delivery" not in call("optimize", plan=True, out="preview", **mixed)["result"]
        strict = dict(input=solid.relative_to(work).as_posix(), format="glb")
        cases = (
            (strict, {"Block.GLB": "glb"}),
            (mixed, {"glass.glb": "module", "solid/Block.GLB": "glb"}),
        )
        for opts, expected in cases:
            cli = ("optimize", opts["input"], "--format", opts["format"])
            plan = run(*cli, "--plan")
            assert plan == ask(worker, dict(op="optimize", plan=True, **opts))
            remote = call("optimize", plan=True, **opts)["result"]
            assert remote["decision"]["status"] == "planned"
            for report in (plan, remote):
                assert report["limits"] == limits and report["actual"] is None
                assert report["status"] == "planned" and report["gate_passed"] is None
                assert [r["path"] for r in report["assets"]] == list(expected)
                for row in report["assets"]:
                    assert row["fit"]["format"] == opts["format"]
                    assert row["fit"].get("selected") is None
        assert set(work.rglob("*")) == before

        def verify(report, expected):
            assert report["status"] == "ready" and report["project_exit"] == 0
            assert report["gate_passed"] and report["resource_passed"]
            assert [r["path"] for r in report["assets"]] == list(expected)
            digests = {}
            for row in report["assets"]:
                fit = row["fit"]
                kind = expected[row["path"]]
                selected = fit["selected"]
                assert row["decision"]["status"] == "passed" and fit["format"] == kind
                assert selected.keys() & {"glb", "module"} == {kind}
                path = selected[kind]
                digest = hashlib.sha256((work / path).read_bytes()).hexdigest()
                if kind == "glb":
                    assert digest == selected["glb_sha256"]
                else:
                    assert fit["format_reason"]
                    assert "review_transparency" in row["decision"]["advisories"]
                checked = run("verify", path, "--sha256", digest)
                assert checked["gate_passed"] and checked["visual_passed"] is None
                assert checked[f"{kind}_sha256"] == digest
                args = dict(input=path, sha256=digest)
                assert ask(worker, dict(op="verify", **args)) == checked
                assert call("verify", **args)["result"] == checked
                digests[row["path"]] = digest
            return report["actual"], digests

        for opts, expected in cases:
            built = run("optimize", opts["input"], "--format", opts["format"])
            baseline = verify(built, expected)
            assert verify(ask(worker, dict(op="optimize", **opts)), expected) == baseline
            remote = call("optimize", **opts)["result"]
            assert remote["decision"]["status"] == "passed"
            assert verify(remote, expected) == baseline

            if opts["format"] == "glb":
                path = remote["assets"][0]["fit"]["selected"]["glb"]
                mismatch = call("verify", 1, input=path, sha256="0" * 64)
                assert mismatch["result"]["gate_passed"] is False

        # Agents can request one small receipt. Preserve every advisory and
        # keep the normal per-asset evidence available without another build.
        assert props["compact_reply"]["type"] == "boolean"
        assert "compact_reply" in run("--capabilities")["optimize"]
        assert call("optimize", 2, compact_reply="yes", out="Invalid", **mixed)["error"]
        assert call("optimize", 2, compact_reply=True, **mixed)["error"]
        one = dict(input="prop set/glass.glb", out="Invalid", compact_reply=True)
        assert call("optimize", 2, **one)["error"] and not (work / "Invalid").exists()
        brief = dict(input=assets.name, compact_reply=True)
        plan = call("optimize", plan=True, out="Plan", **brief)["result"]
        assert plan["status"] == "planned" and not (work / "Plan").exists()
        assert "delivery" not in plan
        copy = assets / "twin.glb"
        copy.write_bytes((assets / "glass.glb").read_bytes())
        cli = run("optimize", assets.name, "--out", "Short", "--compact-reply")
        remote = call("optimize", out="ShortMcp", **brief)["result"]
        assert remote["decision"]["status"] == "passed"
        for short in (cli, remote, ask(worker, dict(op="optimize", out="ShortWorker", **brief))):
            assert [r["format"] for r in short["assets"]] == ["module", "glb", "module"]
            assert short["assets"][0]["format_reason"] == cli["assets"][0]["format_reason"]
            assert short["compact_reply"] and short["gate_passed"] and short["fit_calls"] == 2
            info = short["delivery"]
            assert info["files"] == 2 and "items" not in info and "sources" not in info
            assert len(short["assets"]) == 3 and short["assets"][0]["file"] == short["assets"][2]["file"]
            saved = json.loads((work / info["report"]).read_bytes())
            assert saved["actual"] == short["actual"] and "compact_reply" not in saved
            assert len(json.dumps(short)) < len(json.dumps(saved)) / 2
            assert run("explain", info["report"])["reported_gate"] is True
            assert run("handoff", info["manifest"])["gate_passed"]
            for row, full in zip(short["assets"], saved["assets"], strict=True):
                assert row["path"] == full["path"]
                assert saved["delivery"]["items"][row["id"]]["path"] == row["file"]
                assert row["advisories"] == full["decision"]["advisories"]
                assert row.get("visual_risks", []) == [r["code"] for r in full["decision"].get("visual_risks", [])]
                assert row["format"] == full["fit"]["format"]
                assert row.get("format_reason") == full["fit"].get("format_reason")
        (work / "short.json").write_text(json.dumps(cli))
        assert "delivery.report" in run("explain", "short.json", code=2)["error"]
        copy.unlink()
        # Receipts name each actual artifact for both auto and pinned formats.
        for receipt in (
            run("optimize", assets.name, "--out", "Default", "--compact-reply"),
            call("optimize", out="DefaultMcp", **brief)["result"],
        ):
            glass, block = receipt["assets"]
            assert glass["format"] == "module" and glass["file"].endswith(".rbxmx")
            assert glass["format_reason"] == cli["assets"][0]["format_reason"]
            assert block["format"] == "glb" and block["file"].endswith(".glb")
            assert "format_reason" not in block
        for receipt in (
            run("optimize", assets.name, "--out", "Explicit", "--format", "module", "--compact-reply"),
            call("optimize", format="module", out="Modules", **brief)["result"],
            ask(worker, dict(op="optimize", out="FixedWorker", format="module", **brief)),
        ):
            assert len(receipt["assets"]) == 2
            assert all(row["format"] == "module" and row["file"].endswith(".rbxmx") for row in receipt["assets"])
            assert all("format_reason" not in row for row in receipt["assets"])

        export = call("optimize", out="Import", **mixed)["result"]["delivery"]
        manifest = export["manifest"]
        assert json.loads((work / manifest).read_text()) == export["items"]
        assert export["files"] == 2
        for key, kind in cases[-1][1].items():
            item = export["items"][export["sources"][key]]
            extension = ".glb" if kind == "glb" else ".rbxmx"
            assert item["path"].endswith(extension)
            assert hashlib.sha256((work / item["path"]).read_bytes()).hexdigest() == item["sha256"]
        call("optimize", 2, out="Import", **mixed)
        call("handoff", 2, manifest=manifest, against=str(work / manifest))
        later = ask(worker, dict(op="optimize", out="Later", **mixed))["delivery"]
        diff = call("handoff", manifest=later["manifest"], against=manifest)["result"]
        assert diff["manifest_changes"]["unchanged"] == sorted(export["items"])
        assert diff["gate_passed"]
        assert ask(worker, dict(op="handoff", manifest=later["manifest"], against=manifest)) == diff
        ask(worker, dict(op="handoff", manifest=later["manifest"], against=None), 2)
        rejected = ask(worker, dict(op="handoff", manifest=manifest, glb_bytes=0), 1)
        assert sorted(rejected["verdicts"].values()) == ["ok", "over_budget"]
        assert ask(worker, dict(op="handoff", manifest=manifest))["gate_passed"]
        one = run("optimize", "prop set/glass.glb", "--out", "One", "--brief")["delivery"]
        assert one["files"] == 1 and run("handoff", one["manifest"])["gate_passed"]
        source = assets / "glass.glb"
        same = run("optimize", str(source), "--out", "Same", "--brief")["delivery"]
        assert same["sources"] == one["sources"]
        (work / "glass.glb").write_bytes(source.read_bytes())
        moved = call("optimize", input="./glass.glb", format="auto", out="Moved")["result"]["delivery"]
        changes = run("handoff", moved["manifest"], "--against", one["manifest"])["manifest_changes"]
        assert changes == dict(
            added=[moved["sources"]["glass.glb"]], removed=list(one["items"]), changed=[], unchanged=[]
        )
        assert list(one["sources"]) == ["prop set/glass.glb"]

        # Re-export the same relative path after a material change. The ID survives
        # switching from module to GLB, and the unchanged source needs no reimport.
        fixture(assets / "glass.glb")
        revised = call("optimize", out="Revised", **mixed)["result"]["delivery"]
        assert revised["sources"] == export["sources"]
        updated = call("handoff", manifest=revised["manifest"], against=manifest)["result"]
        assert updated["manifest_changes"] == dict(
            added=[], removed=[], changed=[export["sources"]["glass.glb"]],
            unchanged=[export["sources"]["solid/Block.GLB"]],
        )
        fixture(assets / "glass.glb", alpha=True)

        # A failed project can still contain verified individual selections.
        capped = dict(mixed, combined=cap.name, out="Blocked")
        miss = call("optimize", 1, compact_reply=True, **capped)["result"]
        assert "compact_reply" not in miss and "delivery" not in miss
        assert miss["assets"][0]["fit"]["selected"] and not (work / "Blocked").exists()
        blocked = call("optimize", 1, **capped)
        report = blocked["result"]
        assert report["decision"]["status"] == "blocked" and report["resource_passed"] is False
        assert report["summary"]["ready"] == 2 and report["rounds"][-1]["violations"] == ["parts"]
        assert ask(worker, dict(op="optimize", **capped), 1)["rounds"] == report["rounds"]
        assert not (work / "Blocked").exists() and "delivery" not in report
        # A compact success receipt must not make a refusal harder to debug.
        with_degenerate(solid / "Block.GLB")
        default = dict(brief, combined=cap.name, out="Blocked")
        remote = call("optimize", 1, **default)["result"]
        assert "compact_reply" not in remote and "delivery" not in remote
        selected = remote["assets"][1]["fit"]["selected"]
        assert selected["issue_counts"]["degenerate"] == 1 and "issues" not in selected
        diagnosis = remote["diagnosis"]
        assert diagnosis["scope"] == "combined" and diagnosis["violations"] == ["parts"]
        assert diagnosis["action"] and not (work / "Blocked").exists()
        for rejected in (
            run("optimize", assets.name, "--out", "Blocked",
                "--combined", cap.name, "--compact-reply", code=1),
            run("-", request=dict(op="optimize", **default), code=1),
            ask(worker, dict(op="optimize", compact_reply=True, **capped), 1),
        ):
            assert "compact_reply" not in rejected and "delivery" not in rejected
            assert rejected["diagnosis"] == diagnosis
            issues = rejected["assets"][1]["fit"]["selected"]["issues"]
            assert any(i["code"] == "degenerate" and i["object"] == "Broken"
                       and i["source_triangle"] == 1 for i in issues)
        assert not (work / "Blocked").exists()
        fixture(solid / "Block.GLB")
        incompatible = dict(input=assets.name, format="glb")
        refused = call("optimize", 2, **incompatible)["result"]
        assert refused["decision"]["status"] == "blocked"
        glass, block = refused["assets"]
        assert glass["status"] == "failed" and glass["error"] and block["status"] == "ready"
        assert not (glass.get("fit") or {}).get("selected")
        failure = ask(worker, dict(op="optimize", **incompatible), 2)
        assert failure["summary"] == refused["summary"]

        # Save an actual MCP envelope and an unwrapped result. Neither diagnosis rebuilds.
        for name, receipt in (("combined.json", blocked), ("strict.json", failure)):
            (work / name).write_text(json.dumps(receipt))
            before = set(work.rglob("*"))
            notes = run("explain", name)
            assert notes["op"] == "explain" and notes["actions"], notes
            assert all(a["code"] and a["action"] for a in notes["actions"]), notes
            assert ask(worker, dict(op="explain", input=name)) == notes
            assert call("explain", input=name)["result"] == notes
            assert set(work.rglob("*")) == before


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        sys.exit("Run with assertions enabled: python scripts/test_mcp.py BRC")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check(Path(sys.argv[1]).resolve(), Path(temp))
    print("directory plans, format selection, verification and saved diagnostics passed")
