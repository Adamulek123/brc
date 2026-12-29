"""Static GLB to local place. Inspect generated files without running Studio or Luau."""

import base64
import hashlib
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from test_kit import runner
from test_pack import payload
from test_source import rgb_png, triangle


def check_place(xml, module, verified):
    """Regression checks for BRC's scene template, not a sandbox for arbitrary places."""
    root = ET.fromstring(xml)
    assert root.tag == "roblox"
    assert {item.get("class") for item in root.iter("Item")} == {
        "Players", "Lighting", "ReplicatedStorage", "ReplicatedFirst",
        "ModuleScript", "LocalScript", "StringValue",
    }
    assert len(root.findall(".//Item[@class='ModuleScript']")) == 1
    assert len(root.findall(".//Item[@class='LocalScript']")) == 1
    storage = root.find("./Item[@class='ReplicatedStorage']/Item[@class='ModuleScript']")
    assert storage.findtext("Properties/string[@name='Name']") == "CompiledScene"
    client = root.find("./Item[@class='ReplicatedFirst']/Item[@class='LocalScript']")
    assert client.findtext("Properties/string[@name='Name']") == "BRCPreview"
    source = client.findtext("Properties/ProtectedString[@name='Source']")
    assert "local freezeStatic = false" in source and "require(module)" in source
    assert all(guard in source for guard in ("IsStudio()", "IsClient()", "game.PlaceId ~= 0"))

    # Check decoded XML too, including escaped characters in script and string values.
    assert not any(node.tag in {"Content", "ContentId", "url"} for node in root.iter())
    assert not any(
        prop.get("name") in {"MeshId", "TextureID", "TextureId", "SourceAssetId"}
        for prop in root.findall(".//Properties/*")
    )
    text = "\n".join(root.itertext())
    assert not re.search(r"(?i)(?:rbx\w*|https?|file)://", text)
    assert not re.search(r"\brequire\s*\(\s*\d|\bInsertService\b", text)
    assert not re.search(
        r"\b(?:LoadAsset\w*|CreateAsset\w*|PublishAsset\w*|GetAsync|PostAsync|RequestAsync)\s*\(",
        text,
    )
    assert set(re.findall(r"Content\.(\w+)", text)) == {"fromObject"}
    assert set(re.findall(r"Http:(\w+)", text)) == {"JSONDecode"}
    assert set(re.findall(r"Assets:(\w+)", text)) == {
        "CreateEditableMesh", "CreateEditableImage", "CreateSurfaceAppearanceAsync",
        "CreateMeshPartAsync", "CreateDataModelContentAsync",
    }

    data = module.read_bytes()
    assert hashlib.sha256(data).hexdigest() == verified["module_sha256"]
    assert data.removeprefix(b'<roblox version="4">').removesuffix(b"</roblox>") in xml
    scene, size = payload(module)
    assert size == verified["packet_bytes"]
    assert scene["maps"]
    for image in scene["maps"].values():
        assert len(base64.b64decode(image["rgba"], validate=True)) == 4 * image["size"] ** 2


def check_local_preview(exe, work):
    run = runner(exe, work)
    name = "local prop.glb"
    pixels = rgb_png(2, 1, [bytes([85, 145, 210, 170, 140, 50])])
    (work / name).write_bytes(triangle(embedded=pixels))
    # The direct CPU view is useful without a Studio session. It has no fit gate.
    direct = run("--input", name, "--direct-glb", "--mobile", "--name", "prop-view")
    assert direct["direct_glb"] and direct["gate_passed"] is None
    for image in ("1.png", "unlit.png"):
        assert (work / "runs/prop-view/model" / image).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert run("verify", direct["game_module"])["packet_valid"]

    built = run("optimize", name, "--format", "module")
    assert built["gate_passed"] and "glb" not in built["selected"]
    module = work / built["selected"]["module"]
    verified = run("verify", module)
    assert verified["packet_valid"] and verified["frames"] == 1
    place = work / "local preview.rbxlx"
    result = run("preview", module, "--output", place)
    assert result["gate_passed"] and result["studio_opened"] is False
    assert result["module_sha256"] == verified["module_sha256"]
    assert result["output"] == str(place)
    xml = place.read_bytes()
    check_place(xml, module, verified)

    # Inject into the preview client, leaving the verified module untouched.
    for reference in (b"rbxassetid://123", b"https://example.invalid", b"require(123)"):
        changed = xml.replace(b"local frames = ", b"-- " + reference + b"\nlocal frames = ", 1)
        assert changed != xml
        try:
            check_place(changed, module, verified)
        except AssertionError:
            continue
        raise AssertionError(f"Missed external reference {reference!r}")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        check_local_preview(Path(sys.argv[1]).resolve(strict=True), Path(temp))
    print("Local module preview fixture passed")
