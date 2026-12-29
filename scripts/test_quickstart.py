"""Offline quick-start regression. Run python -B scripts/test_quickstart.py PATH_TO_BRC."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from test_kit import fixture, runner
from test_source import rgb_png, triangle


def check_review(exe, project, name, guide):
    blocks = re.findall(r"```powershell\n(.*?)```", guide, re.S)
    assert len(blocks) == 2 and blocks[0].startswith("$brc = 'brc'")
    command = "\n".join(blocks).replace("$brc = 'brc'", "$brc = $env:BRC_TEST_BIN", 1)
    # Alternating columns put one fixture near the color limit and one beyond it.
    for shade, code in ((103, 0), (1, 1)):
        row = bytes([shade] * 3 + [256 - shade] * 3) * 256
        (project / name).write_bytes(triangle(rgb_png(512, 512, [row] * 512)))
        result = runner(exe, project)("optimize", name, code=code)
        if code:
            assert result["selected"] is None and result["candidates"]
            for candidate in result["candidates"]:
                assert not candidate["violations"] and candidate["visual_passed"] is False
                assert candidate["metrics"]["color"] > result["thresholds"]["color"]
        else:
            decisions = result["selected"]["decisions"]
            assert decisions["review_other_angles"] and not decisions["visual_risks"]
        if sys.platform == "win32":
            check_powershell("powershell.exe", exe, project, command, result, code)
            if shutil.which("pwsh"):
                check_powershell("pwsh", exe, project, command, result, code)


def check_powershell(shell, exe, project, command, result, code):
    ps = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=project, env=dict(os.environ, BRC_TEST_BIN=str(exe)),
        text=True, capture_output=True, timeout=90,
    )
    assert ps.returncode == code, (ps.stdout, ps.stderr)
    lines = ps.stdout.splitlines()
    if code:
        summary = json.loads(lines[-1])["result"]
        assert "Build failed" in ps.stderr and summary["selected"] is None
        assert summary["thresholds"] == result["thresholds"]
        assert summary["candidates"][0]["metrics"] == result["candidates"][0]["metrics"]
    else:
        summary = json.loads(lines[-2])
        assert Path(lines[-1]).is_file() and summary["risks"] == []
        for key in ("review_other_angles", "review_fine_detail", "review_transparency"):
            assert summary[key] is result["selected"]["decisions"][key]
    if result.get("asset_report"):
        assert (project / summary["asset_report"]).is_file()
    else:
        assert not summary.get("asset_report")


def check(exe, project):
    run = runner(exe, project)
    guide = Path(__file__).resolve().parents[1] / "docs" / "quickstart.md"
    guide = guide.read_text(encoding="utf-8")
    example = guide.split("```json\n", 1)[1].split("```", 1)[0]
    request = json.loads(example)
    name = "My prop.glb"
    assert request == {
        "op": "optimize",
        "input": name,
        "target": "roblox-mobile",
        "format": "auto",
    }
    source = project / name
    fixture(source)
    doctor = run("doctor")
    assert doctor["native_glb"] and not doctor["blender_executed"]
    assert run("inspect", name)["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    capabilities = run("--capabilities")
    default = capabilities["optimize"]["format"]["default"]
    assert default in ("module", "auto")
    # Both kits accept explicit auto without a target. Only the source build infers it.
    bare = {"op": "optimize", "input": name, "plan": True}
    automatic = run("-", request={**bare, "format": "auto"})
    assert automatic["format"] == "auto" and automatic["policy"]["source"] == "builtin"
    assert automatic["limits"]["triangles"] == 6000 and not automatic.get("selected")
    if default == "auto":
        assert run("-", request=bare)["format"] == "auto"
    else:
        assert "brc.json" in run("-", request=bare, code=2)["error"]
    assert not (project / "runs").exists()
    targeted = run("optimize", name, "--target", "roblox-mobile")
    expected = "glb" if default == "auto" else "module"
    assert targeted["gate_passed"] and targeted["selected"][expected]

    def verify_glb(build):
        assert build["resource_passed"] and build["gate_passed"]
        selected = build["selected"]
        path, digest = selected["glb"], selected["glb_sha256"]
        assert hashlib.sha256((project / path).read_bytes()).hexdigest() == digest
        verified = run("verify", path, "--sha256", digest)
        assert verified["gate_passed"] and verified["glb_sha256"] == digest
        return path, digest

    first, digest = verify_glb(run("optimize", name))
    second, again = verify_glb(run("optimize", name))
    assert first != second and digest == again
    assert verify_glb(run("-", request=request))[1] == digest
    mismatch = run("verify", first, "--sha256", "0" * 64, code=1)
    assert mismatch["gate_passed"] is False

    # A previous success remains on disk after a refusal. Only use the current reply.
    rejected = run(
        "fit", name, "--format", "glb", "--triangles", "6000",
        "--texture-bytes", "1310720", "--packet-bytes", "1", "--parts", "24",
        code=1,
    )
    assert rejected["selected"] is None and (project / first).is_file()
    assert any("packet_bytes" in c["violations"] for c in rejected["candidates"])
    assert run("optimize", "missing.glb", code=2)["error"]

    # An alpha material needs the module branch even with the JSON example's auto preference.
    fixture(source, alpha=True)
    fallback = run("-", request=request)
    assert fallback["gate_passed"] and fallback["format_reason"]
    module = fallback["selected"]["module"]
    assert run("verify", module)["gate_passed"]
    preview = run("preview", module)
    assert preview["studio_opened"] is False and (project / preview["output"]).is_file()
    check_review(exe, project, name, guide)
    assert not (project / "brc.json").exists()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for quick-start checks")
    with tempfile.TemporaryDirectory(prefix="brc first use ") as folder:
        check(Path(sys.argv[1]).resolve(strict=True), Path(folder))
    print("Quick start passed (generated opaque and alpha GLB fixtures).")
