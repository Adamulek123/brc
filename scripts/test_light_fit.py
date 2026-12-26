"""Check a freshly built angle run before spending the Studio slot."""

import argparse
import base64
import json
import subprocess
import uuid
from pathlib import Path

import numpy as np
from runtime_probe import run
from test_scene import verify
from test_worker import ask


def check(worker, folder):
    views = json.loads((folder / "views.json").read_bytes())
    keys = {}
    for view in views:
        model = view["name"].rsplit("-", 1)[0]
        assert view["lighting"] == "neutral"
        key = keys.setdefault(model, view["key"])
        assert key == view["key"]
    expected = [f"{model}-{i}" for model in keys for i in range(3)]
    assert keys and sorted(v["name"] for v in views) == sorted(expected)
    for model, key in keys.items():
        root = run(folder.name + "-" + model)
        manifest = json.loads((root / "manifest.json").read_bytes())
        assert manifest["studio_key"] == key and manifest["light_probes"] == 32
        assert "studio_light_fit" in manifest["material_blockers"]
        _, packet = verify(manifest)
        fit = packet["lighting"]
        size = packet["maps"]["ColorMap"]["size"]
        table = base64.b64decode(fit["kernels"], validate=True)
        assert len(table) == 19 * 256
        records = np.frombuffer(base64.b64decode(fit["lobes"], validate=True), np.uint8)
        records = records.reshape(-1, 9)
        offsets = records[:, :4].copy().view("<u4").ravel()
        assert (offsets % 4 == 0).all() and (offsets < size * size * 4).all()
        assert (records[:, 5] < 19).all()
        assert (np.bincount(offsets // 4) <= 3).all()
        req = {
            "input": str(root / "stage" / "scene.brcstage"),
            "name": "refit-" + uuid.uuid4().hex[:8],
        }
        ask(
            worker,
            dict(req, native_materials_only=True, name=req["name"] + "-strict"),
            2,
        )
        ask(
            worker, dict(req, fit_studio_lighting=True, name=req["name"] + "-repeat"), 2
        )
        result = ask(worker, req)
        verify(result)
        assert result["studio_key"] == key
        print(model, len(records), "lobes, identical packet on refit")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for light fit checks")
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    args = parser.parse_args()
    with subprocess.Popen(
        [str(Path("target/release/brc").resolve()), "--worker"],
        text=True,
        encoding="utf-8",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as worker:
        try:
            check(worker, run(args.name))
        finally:
            worker.stdin.close()
    assert worker.returncode == 0
