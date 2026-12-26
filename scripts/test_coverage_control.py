"""Compare both automatic control policies on identical GLB source bytes."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from production_polyhaven import PINS, verify

ROOT = Path(__file__).resolve().parents[1]


def call(exe, work, job, code):
    p = subprocess.run(
        [exe, "--json", "-"],
        cwd=work,
        check=False,
        input=json.dumps(job),
        capture_output=True,
        text=True,
        timeout=180,
    )
    reply = json.loads(p.stdout)
    assert reply["exit"] == p.returncode == code, reply
    return reply


def main(exe):
    pins = json.loads(PINS.read_bytes())["models"]
    model, = (m for m in pins if m["asset"] == "drill_press_01")
    verify(model, fetch=False)
    standard = {
        "input": str(ROOT / model["path"]),
        "triangles": 6000,
        "parts": 24,
        "texture_bytes": 1310720,
        "packet_bytes": 3200000,
    }
    with tempfile.TemporaryDirectory(dir=ROOT / ".local") as tmp:
        path = Path(tmp)
        coverage = dict(standard, coverage_control=True)
        for conflict in (
            {"budget_only": True},
            {"reference": "other.png"},
            {"coverage_control": None},
        ):
            reply = call(exe, path, {"fit": {**coverage, **conflict}}, 2)
            if "coverage_control" not in conflict:
                assert "coverage_control requires an automatic control" in reply["error"], reply
        plan = call(exe, path, {"fit": dict(coverage, plan=True)}, 0)
        assert plan["result"]["visual"] == "coverage_control"
        assert not list(path.iterdir())
        control = None
        for batch in ([standard, coverage, standard], [coverage, standard, coverage]):
            rows = call(exe, path, batch, 1)["result"]["fits"]
            for spec, reply in zip(batch, rows, strict=True):
                result = reply["result"]
                if spec == coverage:
                    row = result["selected"]
                    assert (
                        reply["exit"] == 0
                        and result["gate_passed"]
                        and row["visual_passed"]
                    )
                    assert (
                        row["coverage"]["iou"] >= 0.95 and row["coverage"]["color"] <= 0.06
                    )
                    metrics = row["coverage"], row["brightness"]["metrics"]
                    assert not row["brightness"]["passed"]
                    assert row["brightness"]["metrics"]["iou"] < 0.95
                    manifest = json.loads(
                        (path / row["module"]).with_name("manifest.json").read_bytes()
                    )
                    assert manifest["comparison"]["brightness"] == row["brightness"]
                    assert (
                        manifest["comparison"]["method"]
                        == result["visual"]
                        == "coverage_control"
                    )
                else:
                    assert (
                        reply["exit"] == 1
                        and not result["selected"]
                        and not result["gate_passed"]
                    )
                    assert result["visual"] == "compiler_control"
                    assert not any(c["module"] for c in result["candidates"])
                    failed = result["candidates"][0]
                    metrics = failed["coverage"], failed["metrics"]
                if control is None:
                    control = metrics
                assert metrics == control
        assert len(list(path.rglob("Scene.rbxmx"))) == 3
    print("Coverage control, strict defaults, and mixed-batch isolation passed.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for coverage control checks")
    main(Path(sys.argv[1]).resolve(strict=True))
