"""Compare matched first-use batches, retaining every task including refusals."""
import argparse
import json
import math
from pathlib import Path

from first_grade import read


def collect(roots):
    rows = {}
    settings = None
    for root in roots:
        rev = read(root / "revision.json")
        config = {k: rev.get(k) for k in ("binary", "client", "blender")}
        config.update(kit=read(root / "kit.json")["sha256"], note=rev["note"])
        if settings is not None and config != settings:
            raise ValueError(f"Different installations or environments within one group at {root}")
        settings = config
        grades = read(root / "graded.json")
        tasks = read(root / "briefs.json")
        if grades.keys() != tasks.keys():
            raise ValueError(f"Incomplete grades at {root}")
        for name, row in grades.items():
            if name in rows:
                raise ValueError(f"Compare repeats separately: {name}")
            case = root / name
            inputs = {k: v for k, v in read(case / "before.json").items() if not k.startswith("BRC/")}
            session = row["session"]
            rows[name] = dict(
                identity=[tasks[name], (case / "prompt.txt").read_text(encoding="utf-8"),
                          inputs, read(case / "client.json")], passed=row["task_pass"],
                seconds=session["seconds"], commands=session["commands"],
                image_calls=row.get("image_calls"),
                nonzero=len(session["nonzero"]), candidates=row.get("measured_candidates"),
                method=row.get("method"), review=row.get("worker_review"),
                independent=row.get("checks", {}).get("independent"))
    return settings, rows


def paired(before, after, key):
    """Two-sided exact McNemar test, conditioning on the discordant pairs."""
    wins = [k for k in before if not before[k][key] and after[k][key]]
    losses = [k for k in before if before[k][key] and not after[k][key]]
    n = len(wins) + len(losses)
    tail = sum(math.comb(n, i) for i in range(min(len(wins), len(losses)) + 1))
    return dict(gained=wins, lost=losses, unchanged=len(before) - n,
                exact_p=min(1.0, 2 * tail / (2 ** n)))


def compare(before, after):
    old, a = collect(before)
    new, b = collect(after)
    if a.keys() != b.keys() or any(old[k] != new[k] for k in ("binary", "client", "blender")):
        raise ValueError("Mismatched tasks, executable, client or Blender")
    for name in a:
        if a[name].pop("identity") != b[name].pop("identity"):
            raise ValueError(f"Task, prompt, inputs or agent flags changed for {name}")
    result = {"paired": {key: paired(a, b, key) for key in ("passed", "review")}}
    for label, config, rows in (("before", old, a), ("after", new, b)):
        result[label] = dict(config=config, tasks=len(rows),
                             passed=sum(row["passed"] for row in rows.values()),
                             seconds=round(sum(row["seconds"] for row in rows.values()), 2),
                             commands=sum(row["commands"] for row in rows.values()),
                             measured_candidates=sum(row["candidates"] or 0 for row in rows.values()),
                             verified_reviews=sum(bool(row["review"]) for row in rows.values()),
                             cases=rows)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, nargs="+", required=True)
    parser.add_argument("--after", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    print(json.dumps(compare(args.before, args.after), indent=2))
