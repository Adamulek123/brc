"""Install from a checkout, then use only the managed launcher outside it."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from test_kit import fixture

ROOT = Path(__file__).resolve().parents[1]


def check(folder):
    home = folder / "test home"
    kit = json.loads(
        subprocess.check_output(
            [sys.executable, ROOT / "scripts/kit.py", "--build", "--home", home],
            cwd=ROOT,
        )
    )
    launcher = Path(kit["launcher"])
    assert launcher.is_file() and launcher.parent == home / "bin"
    folder = folder / "first asset"
    folder.mkdir()
    fixture(folder / "test prop.glb")

    def run(*args):
        reply = json.loads(
            subprocess.check_output([launcher, *args, "--json"], cwd=folder)
        )
        assert reply["exit"] == 0
        return reply["result"]

    run("doctor")
    args = ("optimize", "test prop.glb", "--target", "roblox-mobile")
    run(*args, "--plan")
    assert not (folder / "runs").exists()
    selected = run(*args)["selected"]
    module = Path(selected["module"])
    assert (folder / module).is_file()
    run("verify", module)
    print("Source install, doctor, plan, first mobile module and verification passed")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for kit checks")
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        check(Path(temp).resolve())
