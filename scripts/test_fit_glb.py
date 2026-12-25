"""Exercise the quick-start recipe with the pinned Khronos library GLBs."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main(exe):
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(dir=root) as work:
        def fit(*args, expected=0):
            cmd = [sys.executable, root / "scripts/fit_glb.py", model, "--brc", exe,
                   "--triangles", "3000", "--texture-bytes", "1310720",
                   "--packet-bytes", "2400000", "--parts", "12", *args]
            p = subprocess.run(cmd, cwd=work, capture_output=True)
            assert p.returncode == expected, (p.stderr, p.stdout)
            return json.loads(p.stdout)

        model = root / ".local/library/glb/WaterBottle.glb"
        plan = fit("--plan")
        assert [j["decode_job"] for j in plan["plan"]["jobs"]] == [0] * 4
        missing = fit("--reference", "missing.png", expected=2)
        assert "error" in missing
        assert not (Path(work) / "runs").exists()
        rejected = fit("--packet-bytes", "1", expected=1)
        assert rejected["selected"] is None
        assert all(not c["module"] and c["violations"] for c in rejected["candidates"])
        for name in ("WaterBottle", "BoomBox"):
            model = root / ".local/library/glb" / (name + ".glb")
            full = json.loads(subprocess.check_output([
                exe, "--input", model, "--direct-glb", "--relightable", "--lods", "1",
                "--budget", "2000000", "--name", name,
            ], cwd=work))
            reference = Path(full["evidence"]) / "model/1.png"
            response = fit("--reference", reference, expected=int(name == "BoomBox"))
            chosen = response["selected"]
            if name == "WaterBottle":
                assert chosen == response["candidates"][0] and chosen["visual_passed"]
                assert (Path(work) / chosen["module"]).is_file()
                assert chosen["actual"]["texture_rgba_bytes"] * 4 == full["texture_rgba_bytes"]
                assert chosen["actual"]["triangles"] <= 3000 and not chosen["violations"]
            else:
                assert chosen is None and response["candidates"][0]["module"]
                assert response["candidates"][0]["metrics"]["iou"] < 0.95


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for fit_glb checks")
    main(Path(sys.argv[1]).resolve(strict=True))
