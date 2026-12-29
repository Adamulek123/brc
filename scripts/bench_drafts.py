"""Compare fresh draft builds with byte equality and OS peak memory."""

import argparse
import json
import statistics
import tempfile
from pathlib import Path

from bench_mobile import invoke, invoke_ready
from mobile_suite import POLICIES, ROOT, packet_cost, require, sha
from production_polyhaven import verify
from production_suite import resource_limits


def measure(exe, model, identity, request):
    path = ROOT / model["path"]
    with tempfile.TemporaryDirectory(dir=ROOT / ".local") as temp:
        folder = Path(temp)
        code, result, sample = request(
            exe,
            folder,
            {
                "op": "optimize",
                "format": "module",
                "input": str(path),
                "target": "roblox-mobile",
                "fast": True,
                "brief": True,
            },
        )
        require(
            code == 0 and result["resource_passed"] and result["gate_passed"] is None,
            "expected unscored draft",
        )
        selection = result["selected"]
        module = folder / selection["module"]
        manifest = json.loads(module.with_name("manifest.json").read_bytes())
        cost, packet = packet_cost(module)
        for field, limit in resource_limits(POLICIES["standard"]).items():
            require(0 < cost[field] <= limit, f"draft over {field} limit")
        require(
            manifest["source_sha256"] == model["sha256"]
            and selection["actual"] == cost,
            "invalid module",
        )
        key = {"module_sha256": sha(module), "packet_sha256": packet, "cost": cost}
        require(identity.setdefault(model["id"], key) == key, "draft changed")
        sample["extract_ms"] = manifest["extract_ms"]
        sample["compile_ms"] = manifest["elapsed_ms"]
        return sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument(
        "--ready",
        action="store_true",
        help="measure after the worker capabilities handshake",
    )
    parser.add_argument("--pairs", type=int, default=5)
    args = parser.parse_args()
    require(args.pairs >= 2, "need alternating pairs")
    inputs = json.loads((ROOT / "assets/production/unseen.json").read_bytes())["models"]
    names = [
        "ph-hand-plane-no4",
        "ph-caged-hanging-light",
        "ph-exterior-aircon-unit",
        "ph-digital-wrist-watch",
        "ph-industrial-microscope",
        "ph-gamepad",
    ]
    selected = [next(m for m in inputs if m["id"] == name) for name in names]
    for m in selected:
        verify(m)
    builds = [args.before.resolve(strict=True), args.after.resolve(strict=True)]
    digests = list(map(sha, builds))
    request = invoke_ready if args.ready else invoke
    identity = {}
    trials = [[], []]
    for i in range(-1, args.pairs):
        for j in [1, 0] if i % 2 else [0, 1]:
            items = {
                m["id"]: measure(builds[j], m, identity, request) for m in selected
            }
            if i >= 0:
                trials[j].append(items)
    require(digests == list(map(sha, builds)), "compiler changed")
    for m in selected:
        verify(m)
    summaries = []
    for group in trials:

        def aggregate(key, op=sum, group=group):
            return statistics.median(
                op(item[key] for item in row.values()) for row in group
            )

        summaries.append(
            {
                "wall_ms": aggregate("wall_ms"),
                "extract_ms": aggregate("extract_ms"),
                "compile_ms": aggregate("compile_ms"),
                "peak_bytes": aggregate("peak_bytes", max),
            }
        )
    print(
        json.dumps(
            {
                "mode": "ready" if args.ready else "cold",
                "builds": digests,
                "outputs": identity,
                "medians": summaries,
                "trials": trials,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
