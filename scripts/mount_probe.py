"""Instrument verified module copies in a disposable Windows Studio place."""

import argparse
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

from edge_client import assemble, checked_probe, require, run, sha, suite


def replace(text, old, new):
    require(text.count(old) == 1, "unexpected runtime code: " + old)
    return text.replace(old, new)


def instrument(text):
    # This runs inside a private module copy. Accumulate only during first mount.
    for name, line in (
        ("packet", "local scene = load(key)"),
        ("image", "local image = own(Assets:CreateEditableImage({Size=size}),name)"),
        ("surface", "local surface = own(Assets:CreateSurfaceAppearanceAsync(maps))"),
        (
            "freeze",
            "local status,content=Assets:CreateDataModelContentAsync(Content.fromObject(resource))",
        ),
        (
            "mesh",
            'local mesh = own(Assets:CreateEditableMesh(),"EditableMesh "..source.name)',
        ),
        (
            "part",
            "local part = Assets:CreateMeshPartAsync(content,{CollisionFidelity=Enum.CollisionFidelity.Box})",
        ),
    ):
        text = replace(
            text,
            line,
            f'local tick_{name}=os.clock()\n{line}\nrecord("{name}",tick_{name})',
        )
    return (
        """local function record(k,t)
    if script:GetAttribute("Complete") then return end
    script:SetAttribute(k,(script:GetAttribute(k) or 0)+(os.clock()-t)*1000)
end
"""
        + text
    )


def prepare(work, dest, first, settle):
    require(0 <= settle <= 10, "settle must be 0..10 seconds")
    require(first in suite(work), "unknown first model")
    info = assemble(work, dest, True)
    names = sorted(info["modules"])
    i = names.index(first)
    order = names[i:] + names[:i]
    place = dest / "ClientProbe.rbxlx"
    tree = ET.parse(place)
    for script in tree.findall(".//Item[@class='ModuleScript']"):
        name = script.findtext("Properties/string[@name='Name']")
        node = script.find("Properties/ProtectedString")
        if name == "Profile":
            node.text = replace(
                node.text,
                "local load=clock()-start",
                'local load=clock()-start\nmodule:SetAttribute("Complete",true)',
            )
        else:
            require(name in names, "unknown module")
            node.text = instrument(node.text)
    runner = tree.find(".//Item[@class='LocalScript']/Properties/ProtectedString")
    runner.text = replace(
        runner.text,
        "for _,module in scenes do",
        f"for _=1,{i} do table.insert(scenes,table.remove(scenes,1)) end\n"
        + (f"task.wait({settle})\n" if settle else "")
        + "for index,module in scenes do",
    )
    line = "local result=game.HttpService:JSONEncode"
    runner.text = replace(
        runner.text,
        line,
        """if ok then
        report.order=index
        report.mountMs=module:GetAttributes()
    end
    """
        + line,
    )
    tree.write(place, encoding="utf-8")
    info.update(order=order, settle=settle, place_sha256=sha(place))
    (dest / "probe.json").write_text(json.dumps(info, indent=2) + "\n")
    return info


def score(work, dest):
    rows, probe = checked_probe(
        work, dest, require_frozen=True, message="invalid mount evidence"
    )
    order = probe["order"]
    capture = json.loads((dest / "default.json").read_bytes())
    require(
        isinstance(capture, dict)
        and capture.get("preset") == "default"
        and capture.get("place_sha256") == probe["place_sha256"]
        and isinstance(capture.get("trials"), list),
        "wrong preset or probe, recapture with the current recorder",
    )
    trials = capture["trials"]
    require(
        len(trials) == len(order) == len(rows)
        and set(order) == rows.keys() == {t["scene"] for t in trials},
        "invalid mount evidence",
    )
    results = {}
    for trial in trials:
        key, r = trial["scene"], trial["result"]
        require(trial["ok"] is True, f"failed mount for {key}")
        spans = r["mountMs"]
        require(
            r["order"] == order.index(key) + 1
            and r["studio"] is True
            and r["running"] is True
            and r["touch"] is False
            and r["freezeStatic"] is True
            and spans["Complete"] is True
            and r["meshes"] == r["opaqueMeshes"] == rows[key]["actual"]["mesh_parts"],
            "unexpected desktop run",
        )
        times = {
            k: spans[k]
            for k in ("packet", "image", "surface", "mesh", "freeze", "part")
        }
        times.update(total=r["loadMs"], repeat=r["repeatLoadMs"])
        require(
            all(
                type(v) in (float, int) and math.isfinite(v) and 0 <= v
                for v in times.values()
            )
            and times["total"] > 0,
            "invalid timing",
        )
        results[key] = {k: round(v, 3) for k, v in times.items()}
    return {"settle_seconds": probe["settle"], "ms": {k: results[k] for k in order}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("dest", type=run)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--first")
    mode.add_argument("--score", action="store_true")
    parser.add_argument("--settle", type=int)
    args = parser.parse_args()
    if args.score and args.settle is not None:
        parser.error("--settle applies only to builds")
    try:
        print(
            json.dumps(
                score(args.work, args.dest)
                if args.score
                else prepare(args.work, args.dest, args.first, args.settle or 0)
            )
        )
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, OverflowError) as exc:
        parser.error(str(exc))
