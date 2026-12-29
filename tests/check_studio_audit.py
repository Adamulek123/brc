"""Run offline Luau fixtures and verify the reports against the published schema."""

import json
import subprocess
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]


def main():
    schema = json.loads(
        (ROOT / "studio/Audit/report.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    output = subprocess.run(
        ["lune", "run", "tests/test_studio_audit.luau"],
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    )
    reports = [json.loads(line) for line in output.stdout.splitlines()]
    assert [r["root"] for r in reports] == [
        "Empty",
        "Props",
        "Bound",
        "Large",
        "Offline",
    ]
    for report in reports:
        validator.validate(report)
        for key in ["mesh", "texture"]:
            items = report[key]
            assert (
                len(items["groups"]) + items["omitted"]
                == items["ids"] + items["objects"]
            )
            assert items["references"] >= items["placements"] >= items["repeated"] * 2
            for group in items["groups"]:
                assert len(group["paths"]) == min(2, group["placements"])
                assert group["references"] >= group["placements"]
                assert ("width" if key == "mesh" else "faces") not in group

    empty, props, bound, large, offline = reports
    empty["viewport"] = {"status": "unavailable", "triangles": 0}
    props["texture"]["groups"][0]["id"] = 42
    del bound["texture"]["groups"][0]["height"]
    large["mesh"]["groups"][0]["faces"] = 123
    offline["texture"]["groups"][0]["collisionCandidates"] = 1
    for report in reports:
        assert not validator.is_valid(report), report["root"]
    print("Studio audit fixtures passed (5 reports, 5 invalid variants rejected)")


if __name__ == "__main__":
    main()
