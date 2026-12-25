"""Compare both automatic control policies on identical GLB source bytes."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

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
    return reply.get("result")


def main(exe):
    MODEL = ROOT / ".local/production/polyhaven/drill_press_01.glb"
    SPEC = {
        "input": str(MODEL.resolve(strict=True)),
        "triangles": 6000,
        "parts": 24,
        "texture_bytes": 1310720,
        "packet_bytes": 3200000,
    }
    with tempfile.TemporaryDirectory(dir=ROOT / ".local") as tmp:
        path = Path(tmp)
        coverage = dict(SPEC, coverage_control=True)
        for conflict in (
            {"budget_only": True},
            {"reference": "other.png"},
            {"coverage_control": None},
        ):
            call(exe, path, {"fit": {**coverage, **conflict}}, 2)
        plan = call(exe, path, {"fit": dict(coverage, plan=True)}, 0)
        assert plan["visual"] == "coverage_control"
        assert not list(path.iterdir())
        for batch in ([SPEC, coverage, SPEC], [coverage, SPEC, coverage]):
            rows = call(exe, path, batch, 1)["fits"]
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
            scored = next(r["result"]["selected"] for r in rows if r["exit"] == 0)
            failed = next(r["result"]["candidates"][0] for r in rows if r["exit"] == 1)
            assert failed["coverage"] == scored["coverage"]
            assert failed["metrics"] == scored["brightness"]["metrics"]
        assert len(list(path.rglob("Scene.rbxmx"))) == 3
    print("Coverage control, strict defaults, and mixed-batch isolation passed.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for coverage control checks")
    main(Path(sys.argv[1]).resolve(strict=True))
