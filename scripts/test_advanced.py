"""Build the extended Studio fixtures and compare equivalent PBR packets."""

import argparse
import os
import subprocess
from pathlib import Path

from runtime_probe import assemble, run
from test_scene import verify
from test_worker import ask


def build(name, base):
    output = run(name)
    run(base)
    folder = (Path(".local") / "contacts" / name).resolve()
    folder.mkdir(parents=True)
    subprocess.run(
        [
            os.environ.get("BLENDER", "blender"),
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            "blender/advanced_probe.py",
            "--",
            str(folder),
        ],
        check=True,
    )
    extras = []
    with subprocess.Popen(
        [str(Path("target/release/brc").resolve()), "--worker"],
        text=True,
        encoding="utf-8",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as w:
        try:
            for model in [
                "cross",
                "sail",
                "trough",
                "enamel",
                "equivalent",
                "endpoint",
                "identical",
                "different",
            ]:
                job = {
                    "input": str(folder / (model + ".blend")),
                    "name": name + "-" + model,
                    "native_materials_only": True,
                    "atlas_size": 64,
                }
                if model in ("trough", "sail"):
                    job["frames"] = "1:37:3"
                result = ask(w, job, 2 if model == "different" else 0)
                if not result:
                    assert not (run(job["name"]) / "Scene.rbxmx").exists()
                    continue
                out, packet = verify(result)
                if model in ("cross", "sail", "trough"):
                    extras.append((out, model.title() + "Probe"))
                    assert result["cloth_parts"] > 0
                if model == "trough":
                    assert result["moving_colliders"] == 1
                    assert result["mesh_colliders"] == 1 and any(
                        p.get("mesh_collider") for p in packet["parts"]
                    )
                if model == "sail":
                    assert len(packet["bones"]["Carrier/Support"]["poses"]) == 13
                if model in ("enamel", "endpoint", "identical"):
                    assert any(
                        issue["code"] == "simplified_pbr" for issue in result["issues"]
                    )
                if model == "enamel":
                    digest = result["studio_key"]
                elif model == "equivalent":
                    assert result["studio_key"] == digest
        finally:
            w.stdin.close()
    if w.returncode:
        raise subprocess.CalledProcessError(w.returncode, w.args)
    assemble(
        *(run(base + "-" + s) for s in ["fold_contact", "lift_sphere", "turn_box"]),
        output,
        contacts=True,
        extras=extras,
    )
    print("Validated PBR and live probe inputs", name)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for advanced checks")
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    p.add_argument("--base", required=True)
    build(**vars(p.parse_args()))
