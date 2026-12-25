"""Fresh native PBR relighting of a single mounted scene in Studio."""

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

import numpy as np
from angles import capture, check_sources, reference_image
from runtime_probe import assemble_modules, run
from test_scene import verify
from test_worker import ask

SUN = {
    "soft": [12, 72, 0.5],
    "day": [12, 72, 1.5],
    "bright": [12, 72, 3],
    "east": [8, 58, 2],
    "west": [16, 58, 2],
    "high": [12, 36, 2],
    "oblique": [12, 72, 1.5],
    "cross": [16, 58, 2],
}
LOCAL = [
    "warm",
    "cool",
    "dim",
    "moved",
    "spot",
    "area",
    "mixed",
    "occluded",
    "environment",
    "exposure",
    "return",
]
TIERS = ("desktop", "mobile")
DIRECT = [*SUN, "warm", "moved", "spot", "area", "cool", "dim"]


def steps_for(rig):
    if rig:
        return ["dark", "light", "tiltdark", "tiltlight", *SUN, *LOCAL]
    return ["dark", "light", "day", "east", "west", "environment", "return"]


def matte(shots, label, prefix=""):
    diff = (shots[prefix + "light"] - shots[prefix + "dark"]).mean(axis=2)
    contrast = np.median(diff[:8])
    mask = diff < contrast * 0.5
    if (
        contrast < 0.4
        or mask.sum() < 100
        or mask[[0, -1]].any()
        or mask[:, [0, -1]].any()
    ):
        raise ValueError("bad matte " + label)
    return mask


# Explicitly select modern shadow maps in the disposable place only.
LIGHTING = (
    b'<Item class="Lighting" referent="Relight"><Properties>'
    b'<token name="LightingStyle">0</token>'
    b'<bool name="PrioritizeLightingQuality">true</bool></Properties></Item>'
)


def build(name, models, direct=False, direct_blend=False):
    out = run(name)
    src = run(name + "-source")
    if out.exists() or len(set(models)) != len(models):
        raise ValueError("use a fresh name and distinct assets")
    src.mkdir(parents=True)
    with (src / "cycles.log").open("wb") as log:
        subprocess.run(
            [
                os.environ.get("BLENDER", "blender"),
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                "blender/relight_probe.py",
                "--",
                str(src.resolve()),
                json.dumps(SUN),
            ],
            check=True,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    sources = [src / "rig.blend"]
    pins = json.loads(Path("assets/surfaces.json").read_bytes())["models"]
    for model in models:
        path = Path(".local/surfaces") / (model + ".glb")
        if hashlib.sha256(path.read_bytes()).hexdigest() != pins[model]:
            raise ValueError(f"Changed input {model}")
        sources.append(path)
    modules = []
    jobs = []
    with subprocess.Popen(
        [str(Path("target/release/brc").resolve()), "--worker"],
        text=True,
        encoding="utf-8",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as w:
        try:
            requests = []
            for i, path in enumerate(sources):
                for tier in TIERS:
                    label = f"R{i}{tier}"
                    req = {
                        "input": str(path),
                        "name": name + "-" + label,
                        "relightable": True,
                        "mobile": tier == "mobile",
                    }
                    if i == 0:
                        req["frames"] = "1:25:24"
                        if direct_blend:
                            req["direct_blend"] = True
                    elif direct:
                        req["direct_glb"] = True
                    requests.append(req)
            if direct:
                compiled = []
                for start in range(0, len(requests), 64):
                    group = requests[start : start + 64]
                    batch = src / f"R{start // 2}-batch.json"
                    payload = (
                        {"profiles": group[:2], "direct_glbs": group[2:]}
                        if start == 0
                        else group
                    )
                    batch.write_text(json.dumps(payload))
                    response = ask(w, {"batch": str(batch)})
                    assert response["shared_evaluation"] == (start == 0)
                    assert len(response["jobs"]) == len(group)
                    compiled.extend(response["jobs"])
            for i, path in enumerate(sources):
                pair = slice(2 * i, 2 * i + 2)
                results = (
                    compiled[pair]
                    if direct
                    else [ask(w, req) for req in requests[pair]]
                )
                for tier, result in zip(TIERS, results, strict=True):
                    label = f"R{i}{tier}"
                    folder, packet = verify(result)
                    assert (
                        "lighting" not in packet
                        and result["light_probes"] == 0
                        and result["lamps"] == (4 if i == 0 else 0)
                    )
                    assert result["profile"] == (
                        "mobile" if tier == "mobile" else "relightable"
                    )
                    stage = json.loads((folder / "stage/scene.brcstage").read_bytes())
                    pivot = (
                        np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]])
                        @ np.array(stage["basis"])[:3, :3].T
                    )
                    modules.append((folder, label))
                    jobs.append(
                        {
                            "module": label,
                            "key": result["studio_key"],
                            "pivot": pivot.flatten().tolist(),
                            "tier": tier,
                            "model": path.stem,
                            "rig": i == 0,
                            "scale": stage["scale"] if i == 0 else 1,
                            "steps": steps_for(i == 0),
                        }
                    )
        finally:
            w.stdin.close()
    if w.returncode:
        raise RuntimeError(f"worker exited with {w.returncode}")
    assemble_modules(modules[0][0], out, modules)
    place = out / "Benchmark.rbxlx"
    place.write_bytes(
        place.read_bytes().replace(b"</roblox>", LIGHTING + b"</roblox>", 1)
    )
    (out / "relight.json").write_text(json.dumps({"jobs": jobs, "sun": SUN}, indent=2))
    if models:
        with (out / "cycles.log").open("wb") as stream:
            subprocess.run(
                [
                    os.environ.get("BLENDER", "blender"),
                    "-b",
                    "--factory-startup",
                    "--disable-autoexec",
                    "--python-exit-code",
                    "1",
                    "--python",
                    "blender/relight_probe.py",
                    "--",
                    "models",
                    str(out.resolve()),
                    json.dumps(SUN),
                ],
                check=True,
                stdout=stream,
                stderr=subprocess.STDOUT,
            )


def score(name):
    folder = run(name)
    plan = json.loads((folder / "relight.json").read_bytes())
    jobs = plan["jobs"]
    if plan["sun"] != SUN or not jobs or len(jobs) % 2:
        raise ValueError("incomplete plan")
    check_sources(folder, (job["module"] for job in jobs))
    report = {
        "backend": "Studio Edit",
        "limits": {"min_iou": 0.95, "max_mae": 0.06},
        "comparisons": {},
        "costs": {},
        "response": {},
        "failures": [],
    }

    def check(label, ok):
        if not ok:
            report["failures"].append(label)

    def compare(label, a, b, ma, mb):
        overlap = ma & mb
        if overlap.sum() < 100:
            raise ValueError("no shared foreground")
        iou = float(overlap.sum() / (ma | mb).sum())
        mae = float(np.abs(a - b)[overlap].mean())
        report["comparisons"][label] = {"iou": iou, "mae": mae}
        check(label, iou >= 0.95 and mae <= 0.06)

    viewport = None
    front_alpha = None
    for i, job in enumerate(jobs):
        label = job["module"]
        rig = i < 2
        steps = steps_for(rig)
        if (
            job["steps"] != steps
            or label != f"R{i // 2}{TIERS[i % 2]}"
            or job["rig"] != rig
        ):
            raise ValueError("changed plan")
        root = run(name + "-" + label)
        result = json.loads((root / "manifest.json").read_bytes())
        key = (
            "model/1-"
            + hashlib.sha256((root / "model/1.json").read_bytes()).hexdigest()
        )
        if key != job["key"] or key != result["studio_key"]:
            raise ValueError("changed packet")
        report["costs"][label] = {
            k: result[k]
            for k in (
                "packet_bytes",
                "texture_rgba_bytes",
                "triangles",
                "profile",
                "studio_key",
            )
        }
        shots = {}
        for step in steps:
            path = folder / f"{label}-{step}.jpg"
            shots[step], size = capture(path, extract=True)
            viewport = viewport or size
            if size != viewport:
                raise ValueError("mixed viewports")
        mask = matte(shots, label)
        masks = {k: mask for k in steps}
        if rig:
            masks["oblique"] = masks["cross"] = matte(shots, label, "tilt")
        for step in DIRECT if rig else ("day", "east", "west"):
            reference = (
                run(name + "-source") / (step + ".png")
                if rig
                else folder / (job["model"] + "-" + step + ".png")
            )
            ref = reference_image(reference)
            if rig and step not in ("oblique", "cross"):
                if front_alpha is None:
                    front_alpha = ref[:, :, 3]
                elif not np.array_equal(front_alpha, ref[:, :, 3]):
                    raise ValueError(
                        f"source framing changed during relighting: {step}"
                    )
            compare(
                "cycles/" + label + "/" + step,
                shots[step],
                ref[:, :, :3],
                masks[step],
                ref[:, :, 3] >= 0.5,
            )
        if i % 2 == 0:
            previous = shots, masks, result
        else:
            base, common, full = previous
            check(
                label + "/mobile_budget",
                result["profile"] == "mobile"
                and len(result["triangles"]) == 1
                and result["texture_rgba_bytes"] <= 5 * 256**2 * 4
                and result["packet_bytes"] <= full["packet_bytes"],
            )
            check(
                label + "/same_source", full["source_sha256"] == result["source_sha256"]
            )
            for step in steps[4 if rig else 2 :]:
                compare(
                    "mobile/" + label + "/" + step,
                    shots[step],
                    base[step],
                    masks[step],
                    common[step],
                )

        def delta(a, b, shots=shots, mask=mask):
            return float(np.abs(shots[a] - shots[b])[mask].mean())

        response = {
            "direction": delta("east", "west"),
            "environment": delta("day", "environment"),
            "restore": delta("day", "return"),
        }
        check(label + "/restore", response["restore"] < 0.01)
        check(label + "/direction", response["direction"] > 0.02)
        check(label + "/environment", response["environment"] > 0.01)
        if rig:
            response["brightness"] = [
                float(shots[x][mask].mean()) for x in ("soft", "day", "bright")
            ]
            check(label + "/brightness", min(np.diff(response["brightness"])) > 0.02)
            for step in ("warm", "cool", "dim", "spot", "area"):
                check(label + "/illuminated/" + step, shots[step][mask].mean() > 0.005)
            red, _, blue = shots["warm"][mask].mean(axis=0)
            check(label + "/warm_tint", red > blue + 0.02)
            red, _, blue = shots["cool"][mask].mean(axis=0)
            check(label + "/cool_tint", blue > red + 0.02)
            check(
                label + "/dimmer",
                shots["cool"][mask].mean() > shots["dim"][mask].mean() + 0.01,
            )
            for x, y in [
                ("warm", "cool"),
                ("cool", "dim"),
                ("warm", "moved"),
                ("spot", "area"),
                ("mixed", "occluded"),
                ("day", "exposure"),
            ]:
                response[x + "-" + y] = delta(x, y)
                check(label + "/" + x + "-" + y, response[x + "-" + y] > 0.01)
        report["response"][label] = response
    report["viewport"] = viewport
    report["gate_passed"] = not report["failures"]
    (folder / "relight-scores.json").write_text(json.dumps(report, indent=2))
    print(len(report["comparisons"]), "comparisons", report["failures"])
    return report["gate_passed"]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to enable verification assertions")
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["build", "score"])
    p.add_argument("name")
    p.add_argument("models", nargs="*")
    p.add_argument("--direct-glb", action="store_true")
    p.add_argument(
        "--direct-blend",
        action="store_true",
        help="import compatible lighting rigs in Rust",
    )
    a = p.parse_args()
    if a.mode == "build":
        build(
            a.name,
            a.models or ["CompareMetallic", "CompareClearcoat", "CompareSheen"],
            a.direct_glb,
            a.direct_blend,
        )
    elif not score(a.name):
        raise SystemExit(1)
