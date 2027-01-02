"""Replay the agent's next operation across transports without changing policy."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from test_kit import fixture, runner
from test_pack import grid
from test_worker import ask, mcp_server, text_worker


def check(exe, root):
    source = "input file.glb"
    fixture(root / source)
    run = runner(exe, root)
    with mcp_server(exe, root) as rpc, text_worker(exe, root) as worker:
        def call(op, code=0, **options):
            wire = rpc("tools/call", dict(name="brc_" + op, arguments=options))
            assert wire["isError"] == bool(code)
            reply = wire["structuredContent"]
            assert reply["exit"] == code
            return reply["result"]["decision"]

        assert run("--capabilities")["start_here"]["mcp"] == "brc_optimize"
        request = dict(op="optimize", input=source, plan=True)
        planned = run("optimize", source, "--plan")["decision"]
        assert planned["status"] == "planned" and not any(planned["checks"].values())
        assert planned == call(**request) == ask(worker, request)["decision"]
        assert not (root / "runs").exists()
        draft = run("optimize", source, "--fast")["decision"]
        assert draft["status"] == "unscored" and draft["checks"]["visual"] is None
        assert draft["next"] == {"action": "score_before_delivery"}
        approved = call("optimize", input=source, format="glb")
        verify = approved["next"]["request"]
        assert approved["checks"] == dict(resources=True, visual=True, delivery_files=None,
                                           studio_import=None, device_performance=None)
        assert len(verify["sha256"]) == 64
        checked = ask(worker, verify)["decision"]
        assert checked == call(**verify) and checked["scope"] == "verify"
        assert checked["checks"]["files"] and checked["checks"]["visual"] is None
        mismatch = call(**dict(verify, sha256="0" * 64), code=1)
        assert mismatch["status"] == "blocked" and mismatch["next"]["action"] == "withhold"
        (root / "other.glb").write_bytes(grid(4))
        other = run("optimize", "other.glb", "--format", "module")["selected"]
        substitute = (root / other["module"]).read_bytes()
        for build in (dict(op="optimize", input=source, format="module"),
                      dict(op="pack", assets=[dict(input=source)], triangles=6000, parts=24,
                           texture_bytes=1310720, packet_bytes=3200000)):
            reply = ask(worker, build)
            selected = reply["selected"]
            path = root / selected["module"]
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            pinned = dict(op="verify", input=selected["module"], sha256=digest)
            assert selected["module_sha256"] == digest
            assert reply["decision"]["next"] == dict(action="verify_selection", request=pinned)
            assert call(**pinned)["checks"]["files"]
            path.write_bytes(substitute)
            blocked = ask(worker, pinned, 1)["decision"]
            assert blocked["status"] == "blocked" and blocked["checks"]["files"] is False
            assert blocked["next"]["action"] == "withhold"
            assert call("verify", input=selected["module"])["checks"]["files"]
        folder = root / "assets"
        folder.mkdir()
        fixture(folder / source)
        complete = run("optimize", "assets", "--out", "export", "--compact-reply")["decision"]
        assert complete["checks"]["delivery_files"] is True
        follow = complete["next"]["request"]
        assert call(**follow)["next"]["action"] == "review_item_verdicts"
        next((root / "export").glob("*.glb")).write_bytes(b"damaged")
        assert call(**follow, code=1)["checks"]["files"] is False
        low = dict(parts=1, texture_bytes=1000000, triangles=256, packet_bytes=1)
        (root / "brc.json").write_text(json.dumps(dict(version=1, profiles=dict(standard=low))))
        command = ["optimize", source]
        refused = run(*command, code=1)["decision"]
        plain = subprocess.run([exe, *command], cwd=root, capture_output=True, timeout=30)
        assert plain.returncode == 1 and json.loads(plain.stdout)["decision"] == refused
        assert refused == call("optimize", code=1, input=source)
        assert refused == ask(worker, dict(op="optimize", input=source), 1)["decision"]
        action = refused["next"]
        assert action["action"] == "withhold" and action["keep_limits"] and action["keep_scoring"]
        assert action["reason"]["actual"]["packet_bytes"] > action["reason"]["requested"]["packet_bytes"] == 1
        assert "request" not in action


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=".") as name:
        check(Path(sys.argv[1]).resolve(), Path(name).resolve())
