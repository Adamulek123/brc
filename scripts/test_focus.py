"""Run from the repository root with python scripts/test_focus.py PATH_TO_BRC."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


def read(path):
    return json.loads(path.read_bytes())


def verify(out, baseline, keys, *, scores_only=False, stopped=False):
    report = read(out / "report.json")
    cases = {key.split("/")[0] for key in keys}
    assert report["frames"] == len(keys), report
    assert report["completed"] == len(cases)
    assert report["selected"] == (2 if stopped else len(cases))
    assert {row["case"] for row in report["cases"]} == cases
    assert report["gate_passed"] == (not stopped)
    frames = read(out / "scores.json")["frames"]
    assert frames.keys() == keys, (out, frames.keys(), keys)
    for key, row in frames.items():
        for field in ("fixture", "packet", "metrics"):
            assert row[field] == baseline[key][field], (out, key, field, row, baseline[key])

    if scores_only:
        assert report["scores_only"]
        assert {p.name for p in out.iterdir()} == {"scores.json", "report.json"}
        return

    packets = {p.relative_to(out).with_suffix("").as_posix(): p for p in out.glob("*/*.json")}
    assert packets.keys() == keys, packets.keys()
    for key, path in packets.items():
        assert hashlib.sha256(path.read_bytes()).hexdigest() == frames[key]["packet"], key
    # Each packet is a direct child of the module. Further chunks nest under it.
    place = ET.parse(out / "Benchmark.rbxlx")
    names = place.findall(".//Item[@class='ModuleScript']/Item[@class='StringValue']"
                          "/Properties/string[@name='Name']")
    assert sorted(node.text for node in names) == sorted(f"{k}-{frames[k]['packet']}" for k in keys)


def check(worker, root, baseline):
    def ask(code=0, **request):
        print(json.dumps(request), file=worker.stdin, flush=True)
        reply = json.loads(worker.stdout.readline())
        assert reply["exit"] == code, (request, reply)
        return reply.get("result")

    for bad in (None, "burst", [], [""], ["particles"], ["unknown"], ["burst/"], ["/2"], ["burst/3"],
                ["burst/02"], ["burst/+2"], ["../2"],
                ["burst/2/6"], ["burst", "burst"], ["burst/6", "burst/6"],
                ["burst", "burst/6"], ["burst/6", "burst"], ["burst/6", "unknown"]):
        ask(2, focus=bad)
    job = dict(input="fixtures/shape/1.json", name="standalone")
    for other in ({"all": True}, {"only": "burst"}, {"list": True}, job, {"batch": [job]}):
        ask(2, focus=["burst/6"], **other)
    ask(2, batch=[dict(job, focus=["burst/6"])])

    # Motion for burst/6 and burst/18 must use omitted frames 2 and 12 respectively.
    focus = ["rig_run/15", "burst/18", "drape", "burst/6", "rig_run/0"]
    keys = {"burst/6", "burst/18", "rig_run/0", "rig_run/15"}
    keys.update(k for k in baseline if k.startswith("drape/"))
    runs = root / "runs"
    full = ask(name="full", focus=focus, jobs=2)
    assert full["frames"] == len(keys) and not full["baseline_gate"]
    verify(runs / "full", baseline, keys)
    brief = ask(name="light", focus=focus, jobs=2, brief=True, scores_only=True,
                against="runs/base/scores.json")
    assert brief["baseline_gate"] and brief["scores_only"] and brief["cases"] == []
    assert brief["frames"] == len(keys)
    assert brief["focused"] and brief["context_frames"] == 3
    verify(runs / "light", baseline, keys, scores_only=True)
    assert (runs / "light/scores.json").read_bytes() == (runs / "full/scores.json").read_bytes()
    sparse = read(runs / "light/scores.json")
    assert set(sparse["context"]) == {"burst/2", "burst/12", "rig_run/10"}
    for key, dependency in sparse["context"].items():
        assert dependency == {field: baseline[key][field] for field in ("fixture", "packet")}

    # A previous sparse run is usable as a baseline for its own scored frames.
    opts = dict(focus=["burst/18", "burst/6"], scores_only=True)
    ask(name="replay", against="runs/light/scores.json", **opts)
    verify(runs / "replay", baseline, {"burst/6", "burst/18"}, scores_only=True)
    ask(2, name="unscored", against="runs/light/scores.json", focus=["burst/12"])
    assert not (runs / "unscored").exists()
    del sparse["context"]["burst/12"]
    (root / "missing.json").write_text(json.dumps(sparse))
    ask(2, name="missing", against="missing.json", **opts)
    assert not (runs / "missing").exists()
    catalog = root / "cases.json"
    original_catalog = catalog.read_bytes()
    burst = next(c for c in read(catalog) if c["id"] == "burst")
    burst["frames"] = [6]
    catalog.write_text(json.dumps([burst]))
    for mode in (dict(only="burst"), dict(focus=["burst/6"]), dict(all=True)):
        ask(2, name="changed", against="runs/light/scores.json", **mode)
        assert not (runs / "changed").exists()
    catalog.write_bytes(original_catalog)
    prior = root / "fixtures/burst/12.json"
    original = prior.read_bytes()
    prior.write_bytes(original + b" ")
    ask(2, name="stale", against="runs/light/scores.json", **opts)
    assert not (runs / "stale/report.json").exists()
    prior.write_bytes(original)

    # Shard after selection and before evaluation. Adjacent requests share
    # the middle sample rather than treating it as another dependency.
    subset = ["rig_run/15", "burst/12", "burst/6", "rig_run/20"]
    for i, selected in enumerate(({"burst/6", "burst/12"}, {"rig_run/15", "rig_run/20"}), 1):
        run = f"shard-{i}"
        row = ask(name=run, focus=subset, shard=f"{i}/2", scores_only=True)
        assert row["context_frames"] == 1
        verify(runs / run, baseline, selected, scores_only=True)

    # Force a motion regression in the first case. Finish that case, skip the next.
    strict = read(runs / "base/scores.json")
    strict["frames"]["burst/6"]["metrics"]["motion"] = 0
    (root / "strict.json").write_text(json.dumps(strict))
    stopped = ask(1, name="stop", focus=["burst/6", "burst/18", "rig_run/0"],
                  against="strict.json", fail_fast=True, jobs=2)
    assert stopped["cases"][0]["regressions"] == [6], stopped
    mismatch = stopped["cases"][0]["first_mismatch"]
    assert mismatch["target"] == "burst/6" and mismatch["baseline"]["motion"] == 0
    assert mismatch["actual"] == baseline["burst/6"]["metrics"]
    verify(runs / "stop", baseline, {"burst/6", "burst/18"}, stopped=True)
    brief_fail = ask(1, name="explain", focus=["burst/6", "rig_run/0"], brief=True,
                     scores_only=True, against="strict.json")
    assert brief_fail["completed"] == 2 and len(brief_fail["cases"]) == 1
    assert brief_fail["cases"][0]["first_mismatch"] == mismatch
    # A missing motion screenshot must fail even when the target path exists.
    # Use a throwaway file for this negative test, never Studio evidence.
    captures = root / "caps/burst"
    captures.mkdir(parents=True)
    shutil.copyfile(root / "fixtures/burst/6.png", captures / f"6-{baseline['burst/6']['packet']}.png")
    ask(2, name="no-prev", focus=["burst/6"], scores_only=True, captures="caps")
    assert not (runs / "no-prev/report.json").exists()
    ask(name="again", focus=["burst/18"], against="strict.json", scores_only=True)
    verify(runs / "again", baseline, {"burst/18"}, scores_only=True)
    assert not (root / ".local/preview").exists()
    ask(name="review", focus=["burst/6", "rig_run/0"])
    out = runs / "review"
    subprocess.run([sys.executable, "scripts/review.py", out], check=True)
    html = (out / "review.html").read_text(encoding="utf-8")
    items, _ = json.JSONDecoder().raw_decode(html.split("const data=", 1)[1])
    assert {d["name"]: d["measured_motion"] for d in items} == {"burst": True, "rig_run": False}


def main(exe, root):
    ids = {"shape", "drape", "burst", "rig_run"}
    cases = [c for c in read(Path("cases.json")) if c["id"] in ids]
    assert {c["id"] for c in cases} == ids
    (root / "cases.json").write_text(json.dumps(cases))
    for case in cases:
        src = Path("fixtures") / case["id"]
        (root / src).mkdir(parents=True)
        for frame in case["frames"]:
            for ext in ("json", "png"):
                shutil.copyfile(src / f"{frame}.{ext}", root / src / f"{frame}.{ext}")
    shutil.copyfile("fixtures/rig_run/albedo.png", root / "fixtures/rig_run/albedo.png")
    subprocess.run([exe, "--all", "--scores-only", "--jobs", "1", "--name", "base"],
                   cwd=root, check=True)
    baseline = read(root / "runs/base/scores.json")["frames"]
    assert baseline.keys() == {f"{c['id']}/{f}" for c in cases for f in c["frames"]}
    assert all(baseline[k]["metrics"]["motion"] > 0 for k in ("burst/6", "burst/18", "rig_run/15"))
    subprocess.run([exe, "--focus", "burst/18", "--focus", "burst/6", "--name", "cli",
                    "--against", "runs/base/scores.json"], cwd=root, check=True)
    verify(root / "runs/cli", baseline, {"burst/6", "burst/18"})
    for extra in (["--all"], ["--only", "burst"], ["--focus", "burst/6"]):
        invalid = subprocess.run([exe, "--focus", "burst/6", *extra], cwd=root, capture_output=True)
        assert invalid.returncode == 2, (extra, invalid)
    with subprocess.Popen([exe, "--worker"], cwd=root, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
        try:
            check(worker, root, baseline)
        finally:
            worker.stdin.close()
    assert worker.returncode == 0


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for focus checks")
    Path(".local").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=Path(".local").resolve()) as temp:
        main(Path(sys.argv[1]).resolve(), Path(temp))
    print("Focused CLI and worker evidence, motion, validation and recovery passed")
