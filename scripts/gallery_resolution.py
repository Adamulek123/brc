"""Hold decoded geometry fixed and sweep four atlas sizes on the gallery GLBs."""

import argparse
import base64
import hashlib
import json
import os
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from bench_mobile import ROOT, source
from mobile_suite import require, sha, verify_views


def build(exe, work, glb, side, digest):
    key = f"{glb.stem}_{side}"
    profile = "mobile" if side <= 256 else "relightable"
    cmd = [
        exe,
        "--input",
        glb,
        "--direct-glb",
        "--module-only",
        "--" + profile,
        "--budget",
        "3000",
        "--lods",
        "1",
        "--atlas-size",
        str(side),
        "--name",
        key,
        "--json",
    ]
    reply = json.loads(subprocess.check_output(cmd, cwd=work, timeout=120))["result"]
    module = work / "runs" / key / "Scene.rbxmx"
    raw = "".join(
        v.text for v in ET.parse(module).iter("string") if v.get("name") == "Value"
    ).encode()
    packet = json.loads(raw)
    hash_id = hashlib.sha256(raw).hexdigest()
    data = [(p["poses"], p["levels"]) for p in packet["parts"]]
    triangles = sum(len(level) // 3 for _, (level,) in data)
    maps = 0
    for m in packet["maps"].values():
        size = len(base64.b64decode(m["rgba"], validate=True))
        require(
            m["size"] in (1, side) and size == 4 * m["size"] ** 2,
            "invalid map dimensions",
        )
        maps += size
    require(
        reply["profile"] == profile
        and reply["source_sha256"] == digest
        and reply["studio_key"] == "model/1-" + hash_id
        and reply["triangles"] == [triangles]
        and 0 < triangles <= 3000
        and reply["texture_rgba_bytes"] == maps
        and reply["packet_bytes"] == len(raw)
        and packet["maps"]["ColorMap"]["size"] == side,
        f"invalid cost or identity for {key}",
    )
    job = {
        "id": key,
        "source": str(glb),
        "source_sha256": digest,
        "module": str(module),
        "module_sha256": sha(module),
        "packet_sha256": hash_id,
    }
    geometry = hashlib.sha256(
        json.dumps(data, separators=(",", ":")).encode()
    ).hexdigest()
    row = {
        "side": side,
        "profile": profile,
        "packet_sha256": hash_id,
        "texture_rgba_bytes": maps,
        "packet_bytes": len(raw),
        "module_bytes": module.stat().st_size,
    }
    return job, geometry, triangles, row


def controls(exe, blender, work, glb, model):
    """Unscored what-ifs against the original reference. Never write to the source."""
    data = glb.read_bytes()
    length = struct.unpack_from("<I", data, 12)[0]
    jobs, rows = [], []
    for mode in ("original", "no_ao", "no_emission", "no_ao_no_emission"):
        variant = glb
        if mode != "original":
            doc = json.loads(data[20 : 20 + length])
            for mat in doc["materials"]:
                if "no_ao" in mode:
                    mat.pop("occlusionTexture", None)
                if "no_emission" in mode:
                    mat.pop("emissiveTexture", None)
                    mat.pop("emissiveFactor", None)
            body = json.dumps(doc, separators=(",", ":")).encode()
            body += b" " * (-len(body) % 4)
            header = struct.pack("<II", len(data) + len(body) - length, len(body))
            variant = work / f"{glb.stem}_{mode}.glb"
            variant.write_bytes(
                data[:8] + header + b"JSON" + body + data[20 + length :]
            )
        for side in (1024,) if mode == "original" else (256, 512):
            job, geometry, _, row = build(exe, work, variant, side, sha(variant))
            require(geometry == model["geometry_sha256"], "control changed geometry")
            job.update(source=str(glb), source_sha256=model["source_sha256"])
            jobs.append(job)
            rows.append({"variant": mode, **row})
    for row, score in zip(
        rows,
        verify_views(blender, work, jobs, script="production_colors.py"),
        strict=True,
    ):
        require(
            "error" not in score and len(score["colors"]) == 5, "invalid diagnostic"
        )
        row["colors"] = score["colors"]
    return rows


def sweep(exe, blender, work, fetch):
    pins = json.loads((ROOT / "assets/library/sources.json").read_bytes())
    summary = {
        "binary_sha256": sha(exe),
        "blender_sha256": sha(blender),
        "revision": pins["revision"],
        "target": 3000,
        "models": {},
    }
    jobs, rows = [], []
    for spec in pins["models"].values():
        glb = source(spec, pins["revision"], fetch)
        model = {"source_sha256": spec["sha256"], "profiles": []}
        summary["models"][glb.stem] = model
        for side in (64, 128, 256, 512):
            job, geometry, count, row = build(exe, work, glb, side, spec["sha256"])
            require(
                model.setdefault("geometry_sha256", geometry) == geometry,
                f"geometry changed across profiles for {glb.stem}",
            )
            model["triangles"] = count
            model["profiles"].append(row)
            jobs.append(job)
            rows.append(row)
    shape = verify_views(blender, work, jobs, script="production_views.py")
    (work / "colors").mkdir()
    colors = verify_views(blender, work / "colors", jobs, script="production_colors.py")
    for row, mask, color in zip(rows, shape, colors, strict=True):
        require(
            "error" not in mask
            and "error" not in color
            and len(mask["ious"]) == len(color["colors"]) == len(color["ious"]) == 5
            and color["directions"] == mask["directions"],
            f"incomplete comparisons for {mask['id']}",
        )
        require(
            summary.setdefault("directions", mask["directions"]) == mask["directions"],
            "inconsistent comparison views",
        )
        row.update(
            ious=mask["ious"],
            color_ious=color["ious"],
            colors=color["colors"],
            passed=mask["passed"] and color["passed"],
        )
    for name, model in summary["models"].items():
        profiles = model["profiles"]
        model["minimum_passing_px"] = min(
            (p["side"] for p in profiles if p["passed"]), default=None
        )
        if model["minimum_passing_px"] is None:
            tmp = work / name
            tmp.mkdir()
            model["diagnostics_only"] = controls(
                exe, blender, tmp, ROOT / ".local/library/glb" / f"{name}.glb", model
            )
        print(
            name,
            [(p["side"], round(max(p["colors"]), 5), p["passed"]) for p in profiles],
        )
    require(
        sha(exe) == summary["binary_sha256"]
        and sha(blender) == summary["blender_sha256"],
        "tools changed",
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--blender",
        type=Path,
        default=os.environ.get("BLENDER")
        or Path(os.environ.get("LOCALAPPDATA", ""))
        / "Programs/Blender Foundation/blender-4.5.17-windows-x64/blender.exe",
    )
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    require(not args.output.exists(), "choose a fresh JSON destination")
    scratch = ROOT / ".local/gallery"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as root:
        os.environ.update(
            BRC_ROOT=str(ROOT),
            TEMP=root,
            TMP=root,
            TMPDIR=root,
            BLENDER_USER_RESOURCES=str(Path(root) / "user"),
        )
        report = sweep(
            args.exe.resolve(), args.blender.resolve(), Path(root), args.fetch
        )
    with args.output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    main()
