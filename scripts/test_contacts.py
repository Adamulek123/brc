"""Build and validate live cloth fixtures before the managed Luau check."""

import argparse
import json
import os
import subprocess
from pathlib import Path

from runtime_probe import assemble, run
from test_scene import verify
from test_worker import ask, text_worker


def generate_probe(script, sources):
    sources.mkdir(parents=True)
    subprocess.run(
        [
            os.environ.get("BLENDER", "blender"),
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            script,
            "--",
            str(sources),
        ],
        check=True,
    )


def build(name, binary):
    output = run(name)
    sources = (Path(".local") / "contacts" / name).resolve()
    generate_probe("blender/contact_probe.py", sources)
    cases = []
    with text_worker(binary) as w:
        for model, shape in [
            ("fold_contact", None),
            ("lift_sphere", "sphere"),
            ("turn_box", "box"),
        ]:
            job = {
                "input": str(sources / (model + ".blend")),
                "atlas_size": 64,
                "name": name + "-" + model,
                "native_materials_only": True,
            }
            if shape:
                job["frames"] = "1:37:3"
            result = ask(w, job)
            folder, packet = verify(result)
            cases.append(folder)
            assert result["cloth_parts"] == 2
            if not shape:
                assert (
                    result["self_collision_parts"] == 2
                    and len(packet["times"]) == 1
                )
                continue
            assert result["moving_colliders"] == 1
            (collider,) = packet["obstacles"]
            assert collider["shape"] == shape and len(collider["keys"]) == 13
            first, last = collider["keys"][0], collider["keys"][-1]
            assert last[1] - first[1] > 1
            if shape == "box":
                assert first[3:7] != last[3:7]
            stage = folder / "stage/scene.brcstage"
            data = json.loads(stage.read_text())
            data["obstacles"][0]["keys"].pop()
            invalid = stage.with_name("incomplete.brcstage")
            invalid.write_text(json.dumps(data))
            replay = {"input": str(invalid), "name": job["name"] + "-invalid"}
            ask(w, replay, 2, error="invalid collider")
    assemble(*cases, output, contacts=True)
    print("Validated stages and built", output / "Benchmark.rbxlx")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for contacts checks")
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", default="target/release/brc.exe")
    parser.add_argument("--name", required=True)
    build(**vars(parser.parse_args()))
