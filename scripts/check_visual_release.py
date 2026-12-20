"""Check release coverage. Known unsupported cases remain explicit failures."""

import json
import sys
from pathlib import Path

from mobile_suite import ROOT, require, sha
from quality_fit import score

PIN = ROOT / "docs/measurements/automatic-production-windows.json"


def validate(row):
    base = row["base_color"]
    require(
        len(row["views"]) == len(base["ious"]) == len(base["colors"]) == 5,
        "incomplete independent views",
    )
    status = "passed"
    if min(row["views"]) < 0.95:
        status = "silhouette"
    elif min(base["ious"]) < 0.95:
        status = "color_coverage"
    elif max(base["colors"]) > 0.06:
        status = "color"
    checked = dict(row, status=status)
    score(checked, row["cycles"])
    require(checked["status"] == row["status"], "inconsistent visual result")


def check(report):
    sources = {
        "edge": ROOT / "assets/edge/sources.json",
        **{k: ROOT / f"assets/production/{k}.json" for k in ("polyhaven", "khronos")},
    }
    require(
        report["manifests"] == {k: sha(p) for k, p in sources.items()},
        "changed source list",
    )
    expected = {
        m["id"]: m["sha256"]
        for p in sources.values()
        for m in json.loads(p.read_bytes())["models"]
    }
    rows = report["rows"]
    require(
        len(expected) == 30
        and rows.keys() == expected.keys() == report["verified"].keys(),
        "missing production model",
    )
    pin = json.loads(PIN.read_bytes())
    require(
        pin["manifests"] == report["manifests"] and pin["options"] == report["options"],
        "unreviewed corpus or policy",
    )
    failures = {}
    require(
        report["standard_retry"].keys()
        == {key for key, row in rows.items() if row["status"] != "passed"},
        "retry coverage mismatch",
    )
    for key, row in rows.items():
        method = "automatic"
        validate(row)
        require(row["source_sha256"] == expected[key] and "decisions" in row, key)
        if row["status"] != "passed":
            require(
                row["status"] in {"lighting", "color", "silhouette", "color_coverage"}
                and row["status"] == pin["rows"][key]["status"],
                f"new automatic miss on {key}",
            )
            method = "standard"
            row = report["standard_retry"][key]
            validate(row)
            require(row["source_sha256"] == expected[key], key)
        if row["status"] != "passed":
            method = None
            failures[key] = row["status"]
            print(f"::warning::{key} failed {row['status']}. No verified module.")
        require(report["verified"][key] == method, f"inconsistent selection for {key}")
    print(f"{len(rows) - len(failures)}/{len(rows)} independently verified")
    unexpected = {
        k: v
        for k, v in failures.items()
        if pin["verified"][k] is not None or pin["standard_retry"][k]["status"] != v
    }
    require(not unexpected, f"production regressions: {unexpected}")


if __name__ == "__main__":
    check(json.loads(Path(sys.argv[1]).read_bytes()))
