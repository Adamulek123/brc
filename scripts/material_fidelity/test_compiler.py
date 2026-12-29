"""Exercise the real CLI and read the encoded module without Blender."""

import base64
import json
import math
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from cases import CASES, fixture
from run import optimize


def check(exe, name, options, expected_alpha, hollow):
    shape, tint, material = CASES["tumbler"]
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        work = Path(temp)
        source = work / "scene.glb"
        with patch.dict(CASES, {name: (shape, tint, {**material, **options})}):
            source.write_bytes(fixture(name))
        record = optimize(exe, source, work, "module")
        assert record["status"] == "module", record
        assert record["decisions"]["review_transparency"]
        assert record["decisions"]["hollow_glass"] == hollow
        assert record["actual"]["mesh_parts"] == 1
        assert record["actual"]["triangles"] == 672
        xml = ET.parse(record["path"])
        packet = json.loads("".join(v.text for v in xml.iter("string") if v.get("name") == "Value"))
        rgba = base64.b64decode(packet["maps"]["ColorMap"]["rgba"], validate=True)
        assert set(rgba[3::4]) == {expected_alpha}, set(rgba[3::4])


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve(strict=True)
    # At glTF's default IOR the normal-incidence slab throughput is 12/13.
    # Red is the weakest channel in this fixture.
    wall = (12 / 13) * 0.87 * (0.13 ** (0.12 / 0.5))
    check(binary, "blue glass", {}, round(255 * (1 - math.sqrt(wall))), True)
    check(binary, "two sided", {"doubleSided": True}, round(255 * (1 - wall)), False)
