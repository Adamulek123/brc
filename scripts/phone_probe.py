"""Create a dedicated client test or score its manually exported JSON offline."""

import argparse
import json
import math
import secrets
from pathlib import Path

from edge_client import assemble, require, run, sha, suite


def prepare(work, dest, place, samples):
    require(0 <= place < 2**53 and 120 <= samples <= 1800, "invalid place or samples")
    config = {
        "run": secrets.token_hex(16),
        "place": place,
        "samples": samples,
        "count": len(suite(work)),
    }
    return assemble(work, dest, True, phone=json.dumps(config))


def number(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def score(work, dest, report, environment, device):
    rows = suite(work)
    manifest = json.loads((dest / "probe.json").read_bytes())
    config = manifest["phone"]
    studio = environment == "studio"
    require(
        environment in {"studio", "emulator", "phone"}
        and 0 < len(device.strip()) <= 96,
        "declare the test environment and device",
    )
    require(
        manifest["place_sha256"] == sha(dest / "ClientProbe.rbxlx")
        and manifest["modules"] == {k: v["module_sha256"] for k, v in rows.items()}
        and manifest["freezeStatic"] is True,
        "place or module mismatch",
    )
    require(
        report["studio"] is studio
        and type(report["place"]) is int
        and report["place"] == (0 if studio else config["place"])
        and (studio or config["place"] > 0)
        and report["run"] == config["run"],
        "wrong place, build or Studio declaration",
    )
    trials = report["trials"]
    require(
        len(trials) == config["count"] and [t["scene"] for t in trials] == sorted(rows),
        "missing, duplicate or reordered trial",
    )
    failures, metrics = [], {}
    for trial in trials:
        name, result = trial["scene"], trial["result"]
        if trial["ok"] is False:
            require(isinstance(result, str) and result.strip(), "missing mount error")
            failures.append([name, result])
            continue
        require(
            trial["ok"] is True
            and result["studio"] is studio
            and all(result[k] is True for k in ("running", "touch", "freezeStatic"))
            and result["samples"] == config["samples"]
            and len(result["viewport"]) == 2
            and all(type(v) is int and v >= 128 for v in result["viewport"]),
            "invalid client or sample settings",
        )
        frame = result["frameMs"]
        require(
            all(number(frame[k]) for k in ("p50", "p95", "max"))
            and 0 < frame["p50"] <= frame["p95"] <= frame["max"]
            and result["frameBudget30"] is (frame["p95"] <= 1000 / 30),
            "invalid frame timings",
        )
        fields = (
            "loadMs",
            "repeatLoadMs",
            "totalBeforeMB",
            "totalTwoMB",
            "totalMountedMB",
            "totalAfterMB",
        )
        require(all(number(result[k]) for k in fields), "missing timing or memory")
        require(
            all(
                type(result[k]) is int and result[k] >= 0
                for k in ("meshes", "opaqueMeshes")
            ),
            "invalid mesh counts",
        )
        if (
            result["meshes"] != rows[name]["actual"]["mesh_parts"]
            or result["opaqueMeshes"] != result["meshes"]
        ):
            failures.append([name, "unexpected mesh count or storage"])
        if not result["frameBudget30"]:
            failures.append([name, "frame budget exceeded"])
        metrics[name] = {
            "p95_ms": frame["p95"],
            "first_ms": result["loadMs"],
            "repeat_ms": result["repeatLoadMs"],
            "viewport": result["viewport"],
            "client_delta_mb": result["totalMountedMB"] - result["totalBeforeMB"],
        }
    return {
        "runtime_passed": not failures,
        "failures": failures,
        "metrics": metrics,
        "environment": environment,
        "device": device,
        "hardware_verified": False,
        "visual_misses": [k for k, v in rows.items() if v["status"] != "passed"],
        "run": config["run"],
        "place_sha256": manifest["place_sha256"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("dest", type=run)
    parser.add_argument("--place-id", type=int)
    parser.add_argument("--samples", type=int)
    parser.add_argument("--score", type=Path)
    parser.add_argument("--environment", choices=("studio", "phone", "emulator"))
    parser.add_argument("--device")
    a = parser.parse_args()
    try:
        if a.score:
            require(
                a.place_id is None and a.samples is None,
                "build flags given for scoring",
            )
            result = score(
                a.work,
                a.dest,
                json.loads(a.score.read_bytes()),
                a.environment,
                a.device or "",
            )
            status = 0 if result["runtime_passed"] else 1
        else:
            require(
                not (a.environment or a.device), "client information requires --score"
            )
            result = prepare(
                a.work, a.dest, a.place_id or 0, 120 if a.samples is None else a.samples
            )
            status = 0
    except (
        ValueError,
        KeyError,
        OSError,
        TypeError,
        RuntimeError,
        OverflowError,
    ) as exc:
        result, status = {"error": str(exc)}, 2
    print(json.dumps(result, allow_nan=False))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
