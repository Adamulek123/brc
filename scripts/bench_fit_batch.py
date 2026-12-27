"""Compare alternating normal-transfer fits on two release binaries and a local GLB."""

import argparse
import hashlib
import json
import statistics
import tempfile
from pathlib import Path

from bench_mobile import POLICY, invoke_ready
from mobile_suite import require


def trial(exe, jobs):
    with tempfile.TemporaryDirectory(dir=".") as tmp:
        work = Path(tmp)
        code, result, sample = invoke_ready(exe, work, jobs)
        evidence = []
        paths = set()
        for row, job in zip(result["fits"], jobs, strict=True):
            fit = row["result"]
            require(
                fit.get("bake_normals", False) is job["bake_normals"],
                "bake_normals mismatch",
            )
            fit.pop("ms")
            ref = work / fit["control"].pop("reference")
            evidence.append(hashlib.sha256(ref.read_bytes()).hexdigest())
            candidates = fit["candidates"].copy()
            if fit["selected"]:
                candidates.append(fit["selected"])
            for candidate in candidates:
                folder = candidate.pop("evidence", None)
                if folder:
                    require(folder not in paths, "duplicate evidence directory")
                    paths.add(folder)
                    manifest = json.loads((work / folder / "manifest.json").read_bytes())
                    comparison = manifest.get("comparison")
                    if comparison:
                        require(work / comparison["reference"] == ref, "wrong control reference")
                        evidence.append(comparison["rgb_sha256"])
                module = candidate.pop("module", None)
                if module:
                    data = (work / module).read_bytes()
                    evidence.append(hashlib.sha256(data).hexdigest())
        return (code, result["fits"], evidence), sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("glb", type=Path)
    parser.add_argument("--trials", type=int, default=5, choices=range(1, 21))
    args = parser.parse_args()
    binaries = [args.base.resolve(strict=True), args.candidate.resolve(strict=True)]
    source = str(args.glb.resolve(strict=True))
    tight = dict(POLICY, triangles=1500, texture_bytes=98304, packet_bytes=800000)
    for first in (False, True):
        jobs = [
            dict(limits, input=source, adaptive=True, bake_normals=bake)
            for limits in (tight, POLICY)
            for bake in (first, not first)
        ]
        samples = [[], []]
        expected = None
        for i in range(args.trials):
            for k in (i % 2, 1 - i % 2):
                proof, sample = trial(binaries[k], jobs)
                if expected is None:
                    expected = proof
                require(
                    proof == expected,
                    f"different output for bake first={first}, trial {i}, {binaries[k]}",
                )
                samples[k].append(sample)
        for key in ("wall_ms", "peak_bytes"):
            medians = [statistics.median(s[key] for s in rows) for rows in samples]
            print(f"bake first={first} {key} base={medians[0]} candidate={medians[1]}")


if __name__ == "__main__":
    main()
