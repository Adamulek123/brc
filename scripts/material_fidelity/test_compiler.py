"""Exercise the real CLI and read the encoded module without Blender."""

import base64
import json
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from cases import CASES, HOLDOUTS, fixture
from run import optimize


def compile_packet(exe, name):
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        work = Path(temp)
        source = work / "scene.glb"
        source.write_bytes(fixture(name))
        record = optimize(exe, source, work, "module")
        assert record["status"] == "module", record
        assert record["actual"]["mesh_parts"] == 1
        xml = ET.parse(record["path"])
        packet = json.loads("".join(v.text for v in xml.iter("string") if v.get("name") == "Value"))
        maps = {k: base64.b64decode(v["rgba"], validate=True) for k, v in packet["maps"].items()}
        assert all(len(data) == 4 for data in maps.values())
        return record, packet["parts"][0], maps


def check_glass(exe, name, options, expected_alpha, hollow):
    shape, tint, material = CASES["tumbler"]
    with patch.dict(CASES, {name: (shape, tint, {**material, **options})}):
        record, part, maps = compile_packet(exe, name)
    assert record["decisions"]["review_transparency"]
    assert record["decisions"]["hollow_glass"] == hollow
    assert record["actual"]["triangles"] == 672
    assert record["actual"]["texture_rgba_bytes"] == 16
    assert maps["ColorMap"][3] == expected_alpha
    metal = maps["MetalnessMap"][0]
    if hollow:
        assert not part["double_sided"]
        reflected = expected_alpha / 255 * (0.04 + 0.96 * metal / 255)
        assert abs(reflected - 0.04) < 0.001
        issue = next(i for i in record["issues"] if i["code"] == "hollow_glass_proxy")
        assert (issue["interface_alpha"], issue["interface_metalness"]) == (expected_alpha, metal)
    else:
        assert metal == 255


def check_emission(exe, name, max_error=0.04):
    record, _, maps = compile_packet(exe, name)
    decisions = record["decisions"]
    assert decisions["review_emission"] and not decisions["review_fine_detail"]
    assert [r["code"] for r in decisions["visual_risks"]] == ["shared_emission_tint"]
    assert record["actual"]["triangles"] == 2
    assert record["actual"]["texture_rgba_bytes"] == 20
    assert maps["ColorMap"][3] == 255
    mask = maps["EmissiveMask"]
    assert mask == bytes([mask[0]] * 3 + [255])
    target = (CASES | HOLDOUTS)[name][2]["emissiveFactor"]
    color = [b / 255 for b in maps["ColorMap"][:3]]
    linear = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in color]
    error = sum(abs(c * mask[0] / 255 - g) for c, g in zip(linear, target)) / 3
    assert error <= max_error, (name, error)


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve(strict=True)
    # At glTF's default IOR the normal-incidence slab throughput is 12/13.
    # Average energy after two walls. Ordinary solids retain the weakest channel.
    channels = [(12 / 13) * c * a ** (0.12 / 0.5) for c, a in zip([0.87, 0.98, 1], [0.13, 0.68, 0.78])]
    weakest = min(channels)
    mean = sum(t * t for t in channels) / 3
    check_glass(binary, "blue glass", {}, round(255 * (1 - mean**0.25)), True)
    check_glass(binary, "two sided", {"doubleSided": True}, round(255 * (1 - weakest)), False)
    check_emission(binary, "glow")
    check_emission(binary, "cyan")
    check_emission(binary, "violet")
    # Near saturation the original tint already reproduces the glow closely.
    for name, strength, limit in [("red100", 1.0, 0.0), ("red98", 0.98, 0.01)]:
        card = ("card", [0, 0.25, 0.25, 1], {"emissiveFactor": [strength, 0, 0]})
        with patch.dict(CASES, {name: card}):
            check_emission(binary, name, limit)
    # Red wins the peak, but the cyan surface contributes more across RGB.
    card = ("card", [0, 0.29, 0.29, 1], {"emissiveFactor": [0.3, 0, 0]})
    with patch.dict(CASES, {"contrast": card}):
        _, _, maps = compile_packet(binary, "contrast")
        assert maps["ColorMap"] == bytes([149, 124, 124, 255])
        assert maps["EmissiveMask"] == bytes([77, 77, 77, 255])
