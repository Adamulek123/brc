"""Verify the positional CLI folder report and all-or-nothing delivery offline."""

import base64
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from test_kit import fixture, runner
from test_multi_angle import LIMITS, back_panel
from test_pack import grid


def page(work, result):
    review = result["folder_review"]
    path = work / review["html"]
    assert path.is_relative_to(work / "runs") and path.name == "folder-report.html"
    html = path.read_text(encoding="utf-8")
    assert "default-src 'none'" in html and "img-src data:" in html
    model = json.loads(html.split('id="data">', 1)[1].split("</script>", 1)[0])
    assert model["details"]["summary"]["counts"] == review["counts"]
    assert set(model["images"]) <= {row["evidence"] for row in model["rows"]}
    return model


def pair_size(model, row):
    images = model["images"][row["evidence"]]
    assert len(images) == 2
    sizes = set()
    for data in images:
        raw = base64.b64decode(data, validate=True)
        assert raw.startswith(b"\x89PNG\r\n\x1a\n")
        sizes.add(struct.unpack_from(">II", raw, 16))
    assert len(sizes) == 1
    return sizes.pop()


def check(exe, work):
    run = runner(exe, work)
    props = work / "Props"
    props.mkdir()
    tile = props / "Deck.glb"
    tile.write_bytes(grid(64))
    fixture(props / "Glass.glb", alpha=True)

    def plain(*args, code=0):
        proc = subprocess.run([exe, "optimize", "Props", *args], cwd=work,
                              capture_output=True, timeout=90)
        assert proc.returncode == code, proc.stderr
        result = json.loads(proc.stdout)
        if "folder_review" in result:
            assert result["folder_review"]["message"] in proc.stderr.decode()
        return result

    assert plain("--plan")["status"] == "planned" and not (work / "runs").exists()
    assert "folder_review" not in plain("--fast")
    original = run("optimize", "Props")
    assert "folder_review" not in original and "delivery" not in original
    assert not (work / "Import1").exists()
    assert "folder_review" not in run("-", request=dict(op="optimize", input="Props", out="Wire"))
    (work / "Import1").write_bytes(b"keep")
    result = plain()
    assert result["actual"] == original["actual"]
    assert result["folder_review"]["verified"]
    assert result["delivery"]["directory"] == "Import2"
    assert (work / "Import1").read_bytes() == b"keep"
    assert run("handoff", result["delivery"]["manifest"])["gate_passed"]
    counts = result["folder_review"]["counts"]
    assert counts == dict(ready_for_import=1, review=1, blocked=0), counts
    reduction = result["folder_review"]["triangles"]
    assert reduction["source"] == 8193 > reduction["output"] == result["actual"]["triangles"]
    model = page(work, result)
    for row, asset in zip(model["rows"], result["assets"], strict=True):
        assert pair_size(model, row) == (256, 256)
        assert row["evidence"] == asset["fit"]["selected"]["evidence"]
        assert row["actual"] == asset["fit"]["selected"]["actual"]
        file = work / row["file"]
        assert file.parent == work / "Import2" and row["output_bytes"] == file.stat().st_size
        run("verify", row["file"], "--sha256", hashlib.sha256(file.read_bytes()).hexdigest())
    assert model["rows"][1]["module"] and model["rows"][1]["reason"]
    assert plain()["delivery"]["directory"] == "Import3"
    run("optimize", "Props", "--out", "Import3", code=2)
    run("optimize", "Props", "--out", "Props/Nested", code=2)
    compact = run("optimize", "Props", "--out", "Named", "--brief", "--compact-reply")
    assert compact["compact_reply"] and (work / compact["delivery"]["report"]).is_file()
    assert [r["file"] for r in page(work, compact)["rows"]] == [r["file"] for r in compact["assets"]]
    cached = ("optimize", "Props", "--cache-dir", "Cache", "--out")
    cold = run(*cached, "Cold")
    warm = run(*cached, "Warm")
    assert warm["fit_calls"] == 0 and warm["actual"] == cold["actual"]
    assert page(work, cold)["images"] and not page(work, warm)["images"]
    assert warm["folder_review"]["verified"]

    tile.unlink()
    (props / "Glass.glb").unlink()
    fixture(props / "Plain.glb")
    back_panel(props / "Stripes.glb")
    failure = plain("--multi-angle", code=1)
    model = page(work, failure)
    assert "delivery" not in failure and not failure["folder_review"]["verified"]
    assert failure["folder_review"]["counts"] == dict(ready_for_import=0, review=0, blocked=2)
    assert not (work / "Import4").exists()
    good, bad = model["rows"]
    assert good["fit_status"] == "ready" and all("file" not in r for r in model["rows"])
    diagnosis = failure["assets"][1]["fit"]["diagnosis"]
    assert bad["visual"]["direction"] == diagnosis["visual"]["direction"]
    assert bad["actual"] == diagnosis["actual"] and pair_size(model, bad) == (512, 512)
    assert pair_size(model, good) == (256, 256)
    (props / "Stripes.glb").unlink()
    fixture(props / "Copy.glb")
    (work / "cap.json").write_text(json.dumps(dict(LIMITS, parts=1)))
    shared = run("optimize", "Props", "--combined", "cap.json", "--out", "Over", code=1)
    assert shared["diagnosis"]["scope"] == "combined" and not (work / "Over").exists()
    assert len(page(work, shared)["images"]) == 1
    assert shared["folder_review"]["counts"]["blocked"] == 2
    (work / "cap.json").write_text(json.dumps(dict(LIMITS, packet_bytes=0)))
    retry = run("optimize", "Props", "--combined", "cap.json", "--out", "Retry", code=1)
    assert retry["actual"] is None and not (work / "Retry").exists()
    retry_page = page(work, retry)
    for row, asset in zip(retry_page["rows"], retry["assets"], strict=True):
        assert row["evidence"] != asset["initial"]["evidence"]
        assert row["actual"] == asset["fit"]["diagnosis"]["actual"]
        assert row["limits"]["packet_bytes"] == "0"
    (props / "Review.blend").touch()
    (props / "Broken.glb").write_bytes(b"invalid")
    mixed = plain(code=2)
    rows = {r["path"]: r for r in page(work, mixed)["rows"]}
    assert rows["Broken.glb"]["error"] and rows["Review.blend"]["action"]
    assert "delivery" not in mixed and not (work / "Import4").exists()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check(Path(sys.argv[1]).resolve(), Path(temp))
    print("folder review checks passed")
