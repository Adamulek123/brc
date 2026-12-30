"""Check a generated showcase directory offline. Run with assertions enabled."""

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import build


def rejected(function, *args):
    try:
        function(*args)
    except (ValueError, FileExistsError):
        return
    raise AssertionError(f"{function.__name__} accepted invalid input")


def check(out):
    result = json.loads((out / "result.json").read_bytes())
    xml = (out / result["place"]).read_bytes()
    assert build.digest(xml) == result["sha256"]
    rejected(build.build, "unused", "unused", out, "lagoon")
    root = ET.fromstring(xml)
    refs = [node.attrib["referent"] for node in root.iter("Item")]
    assert len(set(refs)) == len(refs)
    assert root.findtext("./Item[@class='Players']/Properties/bool[@name='CharacterAutoLoads']") == "false"
    client, = root.findall(".//Item[@class='LocalScript']")
    name = "Properties/string[@name='Name']"
    value = "Properties/string[@name='Value']"
    code = "Properties/ProtectedString[@name='Source']"
    assert client.findtext(code) == (build.HERE / "Showcase.client.luau").read_text(encoding="utf-8")
    assert not root.findall(".//Item[@class='Script']")
    storage = root.find("./Item[@class='ReplicatedStorage']")
    modules = {item.findtext(name): item for item in storage.findall("./Item[@class='ModuleScript']")}
    assert modules.pop("Audit").findtext(code) == (build.ROOT / "studio/Audit/Audit.luau").read_text(encoding="utf-8")
    assert set(modules) == {"Dense", "Mobile", "Revised", "Signal", "Flock"}
    multi_chunk = False
    decoded = {}
    for key, module in modules.items():
        stats = result["scenes"][key]
        if "report" in stats:
            assert (out / stats["report"]).is_file()
            project = out / ("update" if key == "Revised" else "original")
            original, = (project / key).glob("*.rbxmx")
        else:
            original = out / "runs" / key / "Scene.rbxmx"
        assert build.digest(original.read_bytes()) == stats["module_sha256"]
        assert module.findtext(code) == ET.parse(original).findtext("Item/" + code)
        block, = module.findall("Item")
        rest = block.findall("Item")
        multi_chunk |= bool(rest)
        assert [node.findtext(name) for node in rest] == [str(i + 1) for i in range(len(rest))]
        data = "".join(node.findtext(value) for node in [block, *rest]).encode()
        assert build.digest(data) == stats["packet_sha256"]
        assert block.findtext(name) == "model/1-" + stats["packet_sha256"]
        maps = json.loads(data)["maps"]
        decoded[key] = sum(4 * image["size"] ** 2 for image in maps.values())
        assert decoded[key] == stats["costs"]["texture_rgba_bytes"]
    assert multi_chunk
    # Guard the simultaneous footprint, independently of any policy edits.
    for tower in ("Dense", "Mobile", "Revised"):
        assert decoded[tower] + decoded["Signal"] + decoded["Flock"] <= 20520
    # The unmodified Audit module recognizes URI strings. Check for fetches and asset bindings.
    assert not any(node.tag in {"Content", "ContentId", "url"} for node in root.iter())
    assert not re.search(r"require\s*\(\s*\d|\b(?:InsertService|LoadAsset\w*|CreateAsset\w*|"
                         r"PublishAsset\w*|GetAsync|PostAsync|RequestAsync)\b", "\n".join(root.itertext()))

    def read(label):
        return json.loads((out / (label + ".json")).read_bytes())["result"]

    mobile = read("original/Mobile")
    build.check_fit(mobile)
    for invalid in [False, None]:
        rejected(build.check_fit, dict(mobile, gate_passed=invalid))
    mobile["selected"]["multi_angle"]["views"].pop()
    rejected(build.check_fit, mobile)
    assert read("update/Revised-handoff")["manifest_changes"]["changed"]
    for key in ("Signal", "Flock"):
        check, manifest = read(key + "-verify"), read(key)
        data = (out / manifest["game_module"]).read_bytes()
        source = out / (key + ".blend")
        _, packet, costs = build.verified_module(data, check, manifest, source, build.MOTION_LIMITS)
        rejected(build.verified_module, data[:-1], check, manifest, source, build.MOTION_LIMITS)
        rejected(build.verified_module, data, check, dict(manifest, studio_key="other"),
                 source, build.MOTION_LIMITS)
        for field in costs:
            limits = dict(build.MOTION_LIMITS)
            limits[field] = costs[field] - 1
            rejected(build.verified_module, data, check, manifest, source, limits)
        if key == "Signal":
            for part in packet["parts"]:
                part.pop("cloth", None)
        else:
            check["sampled_poses"]["changed_intervals"] = 0
        rejected(build.check_motion, key, packet, check)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    check(Path(sys.argv[1]))
    print("Showcase packet and refusal checks passed")
