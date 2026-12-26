"""Build the extended Studio fixtures and compare equivalent PBR packets."""

import argparse
import base64
from pathlib import Path

from runtime_probe import assemble, run
from test_contacts import generate_probe
from test_scene import verify
from test_worker import ask, text_worker


def build(name, base):
    output = run(name)
    run(base)
    folder = (Path(".local") / "contacts" / name).resolve()
    generate_probe("blender/advanced_probe.py", folder)
    extras = []
    with text_worker("target/release/brc") as w:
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
            if model == "different":
                ask(w, job, 2, error="Enamel MIX_SHADER")
                assert not (run(job["name"]) / "Scene.rbxmx").exists()
                continue
            result = ask(w, job)
            assert result, model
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
            elif model == "endpoint":
                # Shader A is constant linear RGB (0.1, 0.2, 0.3), encoded as sRGB.
                color = packet["maps"]["ColorMap"]
                expected = bytes((89, 124, 149, 255)) * color["size"] ** 2
                assert base64.b64decode(color["rgba"]) == expected
                shader_a = result["studio_key"]
                assert shader_a != digest
            elif model == "identical":
                assert result["studio_key"] == shader_a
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
