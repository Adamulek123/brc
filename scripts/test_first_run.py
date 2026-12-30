"""Install from source and run the managed launcher in a separate working directory."""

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
    first_conversion(folder, launcher)
    print("Source install, doctor, plan, first GLB, module and verification passed")


def first_conversion(folder, launcher, env=None):
    folder = folder / "first asset"
    folder.mkdir()
    fixture(folder / "test prop.glb")

    def run(*args):
        reply = json.loads(
            subprocess.check_output([launcher, *args, "--json"], cwd=folder, env=env)
        )
        assert reply["exit"] == 0
        return reply["result"]

    assert run("doctor")["blender_bridge"]
    args = ("optimize", "test prop.glb", "--target", "roblox-mobile")
    run(*args, "--plan")
    assert run("optimize", "test prop.glb", "--plan")["format"] == "auto"
    assert not (folder / "runs").exists()
    native = run("optimize", "test prop.glb")["selected"]
    run("verify", native["glb"], "--sha256", native["glb_sha256"])
    selected = run(*args, "--format", "module")["selected"]
    assert native["actual"] == selected["actual"]
    module = Path(selected["module"])
    assert (folder / module).is_file()
    run("verify", module)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for kit checks")
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        check(Path(temp).resolve())
