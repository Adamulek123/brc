"""Measure round trips, response sizes and parsing on public GLBs or evaluated poses."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
import timeit

from test_direct import jobs


def check_result(folder, job, row):
    root = folder / "runs" / job["name"]
    manifest = json.loads((root / "manifest.json").read_bytes())
    snapshot = "direct_glb" not in job
    fields = ("scored",) if snapshot else ("game_module", "gate_passed")
    for key in ("evidence", "studio_key", "triangles", *fields):
        if row[key] != manifest[key]:
            raise RuntimeError(f"reply differs from manifest at {key}")
    stable = {k: v for k, v in manifest.items() if not k.endswith("_ms")}
    files = {str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest()
             for f in root.rglob("*") if f.is_file() and f.name != "manifest.json"}
    required = {"Benchmark.rbxlx", "model/1.png", "model/1.json"} if snapshot else {"Scene.rbxmx"}
    if not required.issubset(Path(name).as_posix() for name in files):
        raise RuntimeError("incomplete evidence")
    return stable, files


def check_resources(folder, pairs, mode, result, *, ordinary_keys=None):
    """Keep package decoding outside the timed request."""
    import xml.etree.ElementTree as ET

    accepted = mode != "oversize"
    if mode != "ordinary" and result.get("resource_passed") is not accepted:
        raise RuntimeError("incorrect batch resource decision")
    checks = []
    for job, row in pairs:
        root = folder / "runs" / job["name"]
        record = json.loads((root / "manifest.json").read_bytes())
        if row["evidence"] != record["evidence"] or row["gate_passed"] is not None:
            raise RuntimeError("incorrect brief report")
        module = root / "Scene.rbxmx"
        if accepted:
            data = "".join(el.text for el in ET.parse(module).iter("string") if el.get("name") == "Value").encode()
            digest = hashlib.sha256(data).hexdigest()
            if len(data) != record["packet_bytes"] or row["studio_key"] != "model/1-" + digest:
                raise RuntimeError("invalid module packet")
            if ordinary_keys is not None and row["studio_key"] != ordinary_keys[job["name"]]:
                raise RuntimeError("resource packet drift")
        elif module.exists() or "game_module" in row or "game_module" in record:
            raise RuntimeError("oversized module published")
        if mode == "ordinary":
            size = record["packet_bytes"]
        else:
            gate = row["resources"]
            if gate != record["resources"] or gate["passed"] is not accepted:
                raise RuntimeError("incorrect module decision")
            size = gate["actual"]["packet_bytes"]
            if accepted and size != len(data):
                raise RuntimeError("incorrect packet size in resource gate")
        checks.append((row["evidence"], record["source_sha256"], row["triangles"], size))
    return checks


def consume(replies):
    results = [json.loads(raw)["result"] for raw in replies]
    batch = results[0] if "jobs" in results[0] else None
    rows = batch["jobs"] if batch else results
    if "views" in rows[0]:
        return [(j["name"], j["gate_passed"], j["views"]["unlit"]["metrics"]) for j in rows]
    if batch and "resource_passed" in batch:
        return batch["resource_passed"], [row["resources"] for row in rows]
    if rows[0].get("verdict_only") or rows[0].get("preview_only"):
        return (batch["gate_passed"], [
            (j["snapshot_samples"], j["gate_passed"], j["scored"], j["comparison"]) for j in rows
        ])
    return (batch["gate_passed"] if batch else None,
            [(j["evidence"], j["studio_key"], j.get("gate_passed"), j.get("scored")) for j in rows])


def snapshots(scored=False):
    cases = {case["id"]: case for case in json.loads(Path("cases.json").read_bytes())}
    batch = []
    for case in ("dropped", "wingbeat", "sneaker", "roadster", "comet", "rig_run"):
        root = Path("fixtures", case).resolve(strict=True)
        for frame in cases[case]['frames'][:2]:
            job = dict(name=f"{case}-{frame}", input=str(root / f"{frame}.json"))
            if (root / "albedo.png").is_file():
                job["albedo"] = str(root / "albedo.png")
            if scored:
                job.update(snapshot_samples=cases[case].get("samples", 4), reference=str(root / f"{frame}.png"))
            batch.append(job)
    return batch


def inventory(work):
    """Include the worker's entire temporary tree, including frozen references."""
    return {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in Path(work).rglob("*")}


def check_file_free(work, before):
    if Path(work, "runs").exists() or inventory(work) != before:
        raise RuntimeError("verdict changed the worker directory")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--repeat", type=int, default=7)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--resources", action="store_true", help="compare ordinary, passing and rejected modules")
    group.add_argument("--scene-views", action="store_true", help="score unlit GLB previews with and without full exports")
    group.add_argument("--verdicts", action="store_true", help="compare scored previews and file-free verdicts")
    group.add_argument("--snapshots", action="store_true", help="use 12 tracked mesh poses")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    modes = ("file", "inline", "brief")
    if args.scene_views:
        from PIL import Image

        batch = jobs("view")
        for job in batch:
            job["input"] = str(Path(job["input"]).resolve(strict=True))
        modes = ("export", "views", "views-brief")
    elif args.resources:
        batch = jobs("profile", lean=True)
        for job in batch:
            job["input"] = str(Path(job["input"]).resolve(strict=True))
        modes = ("ordinary", "accepted", "oversize")
    elif args.verdicts:
        from PIL import Image

        batch = snapshots(scored=True)
        modes = ("preview", "verdict", "verdict-brief")
    elif args.snapshots:
        batch = snapshots()
        modes = ("individual", *modes)
    else:
        batch = jobs("profile", lean=True)
        for job in batch:
            job.update(input=str(Path(job["input"]).resolve(strict=True)), atlas_size=64)
        batch.extend(dict(j, name=j["name"] + "-again") for j in batch[:2])
    samples = {mode: [] for mode in modes}
    oracle = None
    resource_keys = None
    verdict_digests = None
    with tempfile.TemporaryDirectory(dir=Path.cwd().resolve()) as temp, subprocess.Popen(
        [binary, "--worker"], cwd=temp, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as worker:
        def send(req, expected=0):
            worker.stdin.write(json.dumps(req, separators=(",", ":")).encode() + b"\n")
            worker.stdin.flush()
            raw = worker.stdout.readline()
            reply = json.loads(raw)
            if reply["exit"] != expected:
                raise RuntimeError(reply)
            return raw, reply["result"]

        try:
            send({"capabilities": True})
            if args.scene_views:
                # Freeze per-profile references before timing. A mismatch fails
                # this performance control. Cross-import quality has its own test.
                send({"batch": {"direct_glbs": batch}})
                expected = {}
                refs = Path(temp, "references")
                refs.mkdir()
                for job in batch:
                    name = job["name"]
                    ref = refs / (name + ".png")
                    Path(temp, "runs", name, "model", "unlit.png").rename(ref)
                    with Image.open(ref) as image:
                        expected[name] = hashlib.sha256(image.convert("RGB").tobytes()).hexdigest()
                with tempfile.TemporaryDirectory(dir=temp) as setup:
                    Path(temp, "runs").rename(Path(setup, "runs"))
            for i in range(args.repeat):
                for mode in modes[::1 if i % 2 == 0 else -1]:
                    # Separate roots allow identical names, paths and hashes in every trial.
                    with tempfile.TemporaryDirectory(dir=temp) as trial:
                        folder = Path(trial)
                        root = Path(temp, "runs")
                        file_free = mode in ("views", "views-brief", "verdict", "verdict-brief")
                        if file_free:
                            before = inventory(temp)
                        start = time.perf_counter_ns()
                        req = {"batch": batch}
                        if args.scene_views:
                            if mode == "export":
                                req = {"batch": {"direct_glbs": [
                                    dict(j, reference=str(refs / (j["name"] + ".png"))) for j in batch]}}
                            else:
                                req = {"batch": [dict(j, scene_views={"unlit": str(refs / (j["name"] + ".png"))})
                                                 for j in batch], "verdict_only": True, "brief": mode == "views-brief"}
                        elif args.resources:
                            req["brief"] = True
                            if mode != "ordinary":
                                limit = 1024 if mode == "oversize" else 64 * 1024 * 1024
                                req["batch"] = [dict(j, resource_limits={"packet_bytes": limit}) for j in batch]
                        elif args.verdicts:
                            req["preview_only" if mode == "preview" else "verdict_only"] = True
                            if mode == "verdict-brief":
                                req["brief"] = True
                        elif mode == "file":
                            path = folder / "jobs.json"
                            path.write_bytes(json.dumps(batch, separators=(",", ":")).encode())
                            req = {"batch": str(path)}
                        elif mode == "brief":
                            req["brief"] = True
                        if mode == "individual":
                            replies, rows = zip(*(send(job) for job in batch))
                        else:
                            raw, result = send(req, int(mode == "oversize"))
                            replies, rows = [raw], result["jobs"]
                        wall = (time.perf_counter_ns() - start) / 1e6
                        if root.resolve() != root or folder.resolve().parent != Path(temp):
                            raise RuntimeError("unexpected scratch path")
                        if file_free:
                            check_file_free(temp, before)
                        pairs = list(zip(batch, rows, strict=True))
                        if args.scene_views:
                            checks = []
                            if mode == "export":
                                root.rename(folder / "runs")
                            elif result["gate_passed"] is not True:
                                raise RuntimeError("unexpected scene batch gate")
                            for job, row in pairs:
                                name = job["name"]
                                if mode == "export":
                                    path = folder / row["evidence"]
                                    if path.name != name or json.loads((path / "manifest.json").read_bytes()) != row:
                                        raise RuntimeError("export order or report differs")
                                    with Image.open(path / "model/unlit.png") as image:
                                        digest = hashlib.sha256(image.convert("RGB").tobytes()).hexdigest()
                                    view = row["comparison"]
                                else:
                                    if row["name"] != name or set(row["views"]) != {"unlit"}:
                                        raise RuntimeError("unexpected scene selection")
                                    view = row["views"]["unlit"]
                                    digest = view["rgb_sha256"]
                                if digest != expected[name] or not (row["gate_passed"] and view["passed"]):
                                    raise RuntimeError("scene verdict differs from reference")
                                checks.append((name, view["metrics"], digest))
                        elif args.resources:
                            root.rename(folder / "runs")
                            checks = check_resources(folder, pairs, mode, result, ordinary_keys=resource_keys)
                            if resource_keys is None:
                                resource_keys = {j["name"]: r["studio_key"] for j, r in pairs}
                        elif not args.verdicts:
                            root.rename(folder / "runs")
                            checks = [check_result(folder, job, row) for job, row in pairs]
                        elif mode == "preview":
                            root.rename(folder / "runs")
                            checks = []
                            digests = []
                            for job, row in pairs:
                                path = folder / "runs" / job["name"]
                                if json.loads((path / "manifest.json").read_bytes()) != row:
                                    raise RuntimeError("preview manifest differs from reply")
                                if hashlib.sha256((path / "model/1.png").read_bytes()).hexdigest() != row["preview_sha256"]:
                                    raise RuntimeError("preview digest mismatch")
                                with Image.open(path / "model/1.png") as image:
                                    digests.append(hashlib.sha256(image.convert("RGB").tobytes()).hexdigest())
                        else:
                            if any(j["name"] != r["name"] for j, r in pairs):
                                raise RuntimeError("verdict changed job order")
                            digests = [row["rgb_sha256"] for row in rows]
                            checks = []
                        if args.verdicts:
                            if verdict_digests is not None and verdict_digests != digests:
                                raise RuntimeError("verdict RGB drift")
                            verdict_digests = digests
                        current = checks if args.resources or args.scene_views else (consume(replies), checks)
                        if oracle is None:
                            oracle = current
                        elif current != oracle:
                            raise RuntimeError(f"output drift on {mode} trial {i}")
                        decode = timeit.timeit(lambda: consume(replies), number=500) * 2000
                        size = sum(len(raw.rstrip(b"\r\n")) for raw in replies)
                        sample = dict(wall_ms=wall, reply_bytes=size, decode_us=decode, requests=len(replies))
                        if args.verdicts or args.resources or args.scene_views:
                            sample["file_bytes"] = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
                        samples[mode].append(sample)
        finally:
            worker.stdin.close()
    if worker.returncode:
        raise RuntimeError(f"worker exited with {worker.returncode}")
    medians = {mode: {key: statistics.median(row[key] for row in rows) for key in rows[0]}
               for mode, rows in samples.items()}
    print(json.dumps(dict(jobs=len(batch), medians=medians, samples=samples), indent=2))


if __name__ == "__main__":
    main()
