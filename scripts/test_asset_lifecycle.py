"""Install a local kit, exercise two delivery routes and build a disposable Studio test."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

from kit import activate, digest
from lifecycle_door import decode_delivery, source
from test_worker import mcp_server

ROOT = Path(__file__).resolve().parents[1]
SYNC = ROOT / "studio/Sync"


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def revision(exe, work, rev):
    work.mkdir()
    prop = work / "Door.glb"
    prop.write_bytes(source(rev))

    def cli(label, *args, expect=0):
        run = subprocess.run([exe, *args, "--json"], cwd=work, capture_output=True, timeout=120)
        (work / f"{label}.json").write_bytes(run.stdout)
        if run.stderr:
            (work / f"{label}.log").write_bytes(run.stderr)
        reply = json.loads(run.stdout)
        assert run.returncode == reply["exit"] == expect, (label, reply)
        return reply["result"]

    def measured(result):
        assert result["gate_passed"] and result["resource_passed"]
        selected = result["selected"]
        assert selected["visual_passed"] and not selected["violations"]
        for cost, limit in result["limits"].items():
            assert selected["actual"][cost] <= limit
        return selected

    def agent(rpc, label, name, **args):
        call = dict(name="brc_" + name, arguments=args)
        response = rpc("tools/call", call)
        reply = response["structuredContent"]
        save(work / f"{label}.json", dict(request=call, reply=reply))
        assert not response["isError"] and reply["exit"] == 0, reply
        return reply["result"]

    doctor = cli("doctor", "doctor")
    assert doctor["gate_passed"] and doctor["native_glb"]
    caps = cli("capabilities", "--capabilities")
    flags = ("optimize", prop.name, "--target", "roblox-mobile", "--format", "glb",
             "--preserve-structure", "--multi-angle", "--out", "Import")
    plan = cli("plan", *flags, "--plan")
    assert plan["preserve_structure"] and not (work / "Import").exists()
    with mcp_server(exe, work) as rpc:
        if rev == 1:
            result = cli("build", *flags)
        else:
            result = agent(rpc, "build", "optimize", input=prop.name, target="roblox-mobile",
                           format="glb", preserve_structure=True, multi_angle=True, out="Import")
        selected = measured(result)
        angles = selected["multi_angle"]
        assert angles["passed"] and len(angles["views"]) == 5
        manifest = "Import/handoff.json"
        rows = json.loads((work / manifest).read_bytes())
        (sku, row), = rows.items()
        assert rows == result["delivery"]["items"]
        assert cli("handoff", "handoff", manifest)["verdicts"] == {sku: "ok"}
        remote = agent(rpc, "agent-handoff", "handoff", manifest=manifest)
        assert remote["verdicts"] == {sku: "ok"}
        path, pin = row["path"], row["sha256"]
        assert digest(work / path) == pin == selected["glb_sha256"] == digest(work / selected["glb"])
        verified = cli("verify", "verify", path, "--sha256", pin)
        assert verified["glb_sha256"] == pin and verified["structure"] == selected["structure"]
        assert agent(rpc, "agent-verify", "verify", input=path, sha256=pin) == verified
        bad = cli("wrong-pin", "verify", path, "--sha256", "0" * 64, expect=1)
        assert not bad["gate_passed"]
        data = decode_delivery(rev, (work / path).read_bytes(), verified)

        # A plain build may flatten nodes. Keep its evidence separate from the structured fit.
        ordinary = measured(cli("default", "optimize", prop.name))
        default_pin = ordinary["glb_sha256"]
        assert cli("default-verify", "verify", ordinary["glb"], "--sha256", default_pin)["gate_passed"]
        agent_default = caps["optimize"]["format"]["default"]
        other = measured(agent(rpc, "agent-default", "optimize", input=prop.name))
        if agent_default == "auto":
            assert other["glb_sha256"] == default_pin == digest(work / other["glb"])
        else:
            assert agent_default == "module"
            module = other["module"]
            assert cli("agent-default-verify", "verify", module, "--sha256", digest(work / module))["gate_passed"]

    subprocess.run([sys.executable, "-B", SYNC / "prepare.py", manifest, "Ready", "--brc", exe],
                   cwd=work, check=True)
    index = work / "Ready/sync.json"
    data["index"] = json.loads(index.read_bytes())
    assert data["index"][1][:3] == [sku, pin, verified["mesh_parts"]]
    if rev == 2:
        module = measured(cli("module", "optimize", prop.name, "--format", "module"))["module"]
        checked = cli("module-verify", "verify", module, "--sha256", digest(work / module))
        assert checked["gate_passed"]
        preview = cli("preview", "preview", module, "--output", "Preview.rbxlx")
        assert not preview["studio_opened"] and preview["module_sha256"] == checked["module_sha256"]
        embedded = (work / module).read_bytes().split(b">", 1)[1].removesuffix(b"</roblox>")
        assert embedded and embedded in (work / "Preview.rbxlx").read_bytes()
    save(work / "receipt.json", dict(source=digest(prop), glb=pin, index=digest(index),
                                     default_glb=default_pin, agent_format_default=agent_default,
                                     actual=selected["actual"], limits=result["limits"],
                                     issues=selected["issues"] if rev == 1 else selected["issue_counts"],
                                     decisions=selected["decisions"]))
    return data


def prepare(args):
    out = args.out.resolve()
    out.mkdir()
    kit = activate(out / "install", args.sha256, args.archive.resolve())
    save(out / "install.json", kit)
    revisions = [revision(kit["executable"], out / f"v{i}", i) for i in (1, 2)]
    a, b = [rev["index"][1] for rev in revisions]
    assert a[0] == b[0] and a[1] != b[1]
    package = out / "Sync.rbxmx"
    subprocess.run([args.rojo, "build", SYNC, "-o", package], check=True)
    subprocess.run([args.lune, "run", "studio/Sync/tests/sync.luau", package], cwd=ROOT, check=True)

    # Only the packaged controller goes into the place. No plugin install or runtime script.
    root = ET.Element("roblox", version="4")
    storage = ET.SubElement(root, "Item", {"class": "ReplicatedStorage", "referent": "Storage"})
    test = ET.SubElement(storage, "Item", {"class": "ModuleScript", "referent": "Lifecycle"})
    props = ET.SubElement(test, "Properties")
    ET.SubElement(props, "string", name="Name").text = "Lifecycle"
    script = ROOT / "tests/asset_lifecycle.luau"
    ET.SubElement(props, "ProtectedString", name="Source").text = script.read_text(encoding="utf-8")
    controller, = ET.parse(package).findall("./Item/Item[@class='ModuleScript']")
    test.append(controller)
    gameplay = ET.SubElement(test, "Item", {"class": "ModuleScript", "referent": "Gameplay"})
    fields = ET.SubElement(gameplay, "Properties")
    ET.SubElement(fields, "string", name="Name").text = "Gameplay"
    ET.SubElement(fields, "ProtectedString", name="Source").text = (
        'return function() return script.Parent:GetAttribute("DoorNumber") end'
    )
    entry = ET.SubElement(test, "Item", {"class": "StringValue", "referent": "Doors"})
    fields = ET.SubElement(entry, "Properties")
    ET.SubElement(fields, "string", name="Name").text = "Doors"
    ET.SubElement(fields, "string", name="Value").text = json.dumps(revisions, allow_nan=False)
    place = out / "Benchmark.rbxlx"
    ET.ElementTree(root).write(place, encoding="utf-8")
    subprocess.run([args.lune, "run", "tests/check_lifecycle.luau", place], cwd=ROOT, check=True)
    save(out / "packet.json", dict(kit=args.sha256, plugin=digest(package), place=digest(place),
                                   controller=digest(SYNC / "Sync.luau"), test=digest(script),
                                   revisions=[a[1], b[1]], studio="unrun"))
    print(place, digest(place))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O so assertions are enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--rojo", default="rojo")
    parser.add_argument("--lune", default="lune")
    prepare(parser.parse_args())
