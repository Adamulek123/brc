"""Verify six independent scene packs against all 200 pinned mobile GLBs."""

import argparse
import base64
import collections
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from mobile_assets import MANIFEST, ROOT, verify_family
from test_pack import payload
from test_worker import ask

BUDGET = {
    "triangles": 150_000,
    "texture_bytes": 4 * 1024 * 1024,
    "packet_bytes": 16 * 1024 * 1024,
    "parts": 512,
}


def check_family(exe, work, models):
    assets = [
        {
            "input": str(ROOT / row["path"]),
            "placements": [[5 * i, 0, 5 * j, 90 * j] for j in range(3)],
        }
        for i, row in enumerate(models)
    ]
    spec = {"op": "pack", "assets": assets, "lod_distance": 30, **BUDGET}
    with subprocess.Popen(
        [exe, "--worker"],
        cwd=work,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as worker:
        try:
            result = ask(worker, spec)
            selected = result["selected"]
            assert result["gate_passed"] and result["resource_passed"]
            checked = ask(worker, {"op": "verify", "input": selected["module"]})
        finally:
            worker.stdin.close()
    assert worker.returncode == 0
    packet, n = payload(work / selected["module"])
    assert [g["placements"] for g in packet["groups"]] == [
        a["placements"] for a in assets
    ]
    assert [g["asset"] for g in packet["groups"]] == list(range(1, len(models) + 1))
    seen = set()
    for image in packet["maps"]:
        data = base64.b64decode(image["rgba"], validate=True)
        assert image["size"] ** 2 * 4 == len(data)
        key = hashlib.sha256(data).digest()
        assert key not in seen
        seen.add(key)
    parts = near = far = unshared = per_source = 0
    for a, record, row in zip(packet["assets"], result["assets"], models, strict=True):
        assert record["gate_passed"] and record["resource_passed"]
        fit = record["selected"]
        manifest = json.loads((work / fit["evidence"] / "manifest.json").read_bytes())
        assert manifest["source_sha256"] == row["sha256"]
        assert manifest["gate_passed"] and "game_module" not in manifest
        per_source += fit["actual"]["texture_rgba_bytes"]
        unshared += 3 * sum(
            packet["maps"][i - 1]["size"] ** 2 * 4 for i in a["maps"].values()
        )
        meshes = [packet["meshes"][p["mesh"] - 1] for p in a["parts"]]
        parts += 3 * len(meshes)
        faces = sum(len(m["indices"]) for m in meshes)
        assert faces == 3 * fit["actual"]["triangles"]
        near += faces
        far += sum(len(m.get("far", m["indices"])) for m in meshes)
    rgba = sum(m["size"] ** 2 * 4 for m in packet["maps"])
    assert rgba <= per_source and unshared == 3 * per_source and far <= near
    assert selected["actual"] == {
        "triangles": near,
        "parts": parts,
        "packet_bytes": n,
        "texture_bytes": rgba,
    }
    assert all(selected["actual"][k] <= cap for k, cap in BUDGET.items())
    stats = selected["statistics"]
    assert stats["triangles"] == [near, far]
    assert stats["unshared_texture_rgba_bytes"] == unshared
    assert all(checked[k] == value for k, value in stats.items())
    assert len(list(work.rglob("Scene.rbxmx"))) == 1
    return {
        "sources": len(models),
        "placements": 3 * len(models),
        "near": near,
        "far": far,
        "parts": parts,
        "packet_bytes": n,
        "distinct_input_rgba": per_source,
        "shared_rgba": rgba,
        "packet_sha256": checked["packet_sha256"],
    }


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions for scene pack tests")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    exe = args.executable.resolve(strict=True)
    catalog = json.loads(MANIFEST.read_bytes())
    scratch = ROOT / ".local" / "pack28"
    scratch.mkdir(parents=True, exist_ok=True)
    results = {}
    for family, source in catalog["sources"].items():
        models = [row for row in catalog["models"] if row["family"] == family]
        verify_family(family, source, models, False)
        with tempfile.TemporaryDirectory(dir=scratch) as work:
            results[family] = check_family(exe, Path(work), models)
        print(family, json.dumps(results[family]), flush=True)
    assert sum(r["sources"] for r in results.values()) == 200
    totals = collections.Counter()
    for row in results.values():
        totals.update({k: v for k, v in row.items() if isinstance(v, int)})
    print("Totals", json.dumps(totals))
    if args.out:
        with args.out.open("x", encoding="utf-8") as f:
            json.dump(
                {"budget": BUDGET, "families": results, "total": totals}, f, indent=2
            )


if __name__ == "__main__":
    main()
