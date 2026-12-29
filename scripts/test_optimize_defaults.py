"""Compare optimize decisions through positional, JSON, worker and MCP calls."""

import hashlib
import json
import sys
import tempfile
from pathlib import Path

from test_kit import fixture, runner
from test_multi_angle import back_panel
from test_source import encode_glb
from test_worker import ask, check_reply, mcp_server, text_worker


def check(exe, work):
    run = runner(exe, work)
    fixture(work / "solid.glb")
    fixture(work / "glass.glb", alpha=True)
    back_panel(work / "lines.glb")
    (work / "saved.blend").touch()  # Plan only.
    raw = (work / "solid.glb").read_bytes()
    size = int.from_bytes(raw[12:16], "little")
    doc = json.loads(raw[20:20 + size])
    doc["skins"] = [{"joints": [0]}]
    (work / "rig.glb").write_bytes(encode_glb(doc, raw[28 + size:]))

    with text_worker(exe, work) as worker, mcp_server(exe, work) as rpc:
        schemas = {t["name"]: t["inputSchema"]["properties"] for t in rpc("tools/list")["tools"]}
        assert schemas["brc_optimize"]["format"]["default"] == "auto"
        assert schemas["brc_fit"]["format"]["default"] == "module"

        def all_routes(source, code=0, error=None, **options):
            args = dict(input=source, **options)
            job = dict(op="optimize", **args)
            flags = []
            for name, value in options.items():
                flags.append("--" + name.replace("_", "-"))
                if value is not True:
                    flags.append(value)
            cli = run("optimize", source, *flags, code=code)
            wire = run("-", request=job, code=code)
            line = ask(worker, job, code, error=error)
            call = rpc("tools/call", dict(name="brc_optimize", arguments=args))
            reply = call["structuredContent"]
            check_reply(reply)
            assert reply["exit"] == code and call["isError"] == (code != 0), reply
            if code == 2:
                assert cli["error"] and wire["error"] and reply["error"] and line is None
                if error:
                    assert all(error in r["error"] for r in (cli, wire, reply))
                return
            reports = (cli, wire, line, reply["result"])
            for report in reports:
                for key in ("policy", "limits", "format", "format_reason", "requested_format",
                            "visual", "gate_passed", "resource_passed"):
                    assert report.get(key) == cli.get(key), (key, report)
                if code == 1 or options.get("plan"):
                    assert report.get("selected") is None
                    continue
                selected = report["selected"]
                kind = report["format"]
                assert selected.keys() & {"module", "glb"} == {kind}
                assert selected["actual"] == cli["selected"]["actual"]
                data = (work / selected[kind]).read_bytes()
                assert data == (work / cli["selected"][kind]).read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                if kind == "glb":
                    assert selected["glb_sha256"] == digest
                assert run("verify", selected[kind], "--sha256", digest)["gate_passed"]
            return cli

        for fmt in ({}, {"format": "module"}, {"format": "glb"}):
            plan = all_routes("saved.blend", plan=True, **fmt)
            assert plan["format"] == fmt.get("format", "auto") and "format_reason" not in plan
        all_routes("solid.glb", 2, profile="missing")
        all_routes("solid.glb", 2, target="unknown")
        assert not (work / "runs").exists()
        all_routes("rig.glb", 2, error="animated GLB requires Blender")
        all_routes("glass.glb", 2, format="glb", error="transparency")
        assert not list(work.rglob("Scene.*"))

        native = all_routes("solid.glb")
        assert native["format"] == "glb" and native["policy"]["source"] == "builtin"
        assert all_routes("glass.glb")["format"] == "module"
        assert all_routes("solid.glb", format="module")["format"] == "module"
        assert all_routes("solid.glb", format="glb")["format"] == "glb"
        fallback = all_routes("glass.glb", format="auto")
        assert fallback["format"] == "module" and "transparency" in fallback["format_reason"]

        policy = run("init")["policy"]
        path = work / "brc.json"
        for budget in (dict(target="roblox-mobile"), dict(profile="tight")):
            assert all_routes("solid.glb", **budget)["format"] == "glb"
            assert all_routes("glass.glb", **budget)["format_reason"] == fallback["format_reason"]

        before = set(work.rglob("Scene.*"))
        miss = all_routes("lines.glb", 1, multi_angle=True)
        assert miss["gate_passed"] is False and "format_reason" not in miss
        standard = policy["profiles"]["standard"]
        standard["triangles"] = 8500
        path.write_text(json.dumps(policy))
        assert all_routes("solid.glb", plan=True)["limits"]["triangles"] == 8500
        all_routes("solid.glb", 2, target="roblox-mobile")
        standard["packet_bytes"] = 1
        path.write_text(json.dumps(policy))
        denied = all_routes("solid.glb", 1)
        assert denied["resource_passed"] is False and "format_reason" not in denied
        path.write_text("invalid policy")
        all_routes("solid.glb", 2)
        assert set(work.rglob("Scene.*")) == before


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run with assertions enabled")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check(Path(sys.argv[1]).resolve(), Path(temp))
