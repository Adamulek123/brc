"""Create a standalone interactive summary for local sharing, without a web server."""
from pathlib import Path
import base64
import json
import sys

root = Path(sys.argv[1])
include = set(sys.argv[2:])
report = json.loads((root / "report.json").read_text())
scores = json.loads((root / "scores.json").read_text())
frames = scores["frames"]
with_context = {key.split("/")[0] for key in scores.get("context", {})}
items = []
for case in report["cases"]:
    name = case["case"]
    if include and name not in include:
        continue
    keys = sorted((k for k in frames if k.startswith(name+"/")), key=lambda k:int(k.split("/")[1]))
    if not keys:
        raise SystemExit(f"No scored frames for {name}")
    frame_ids = [int(k.split("/")[1]) for k in keys]
    misses = [case["first_failure"], *case.get("regressions", [])]
    failures = [frame for frame in misses if frame is not None]
    # Current reports record every scored frame, including null motion.
    # Older reports still identify each known failure or regression.
    if (any(frame not in frame_ids for frame in failures)
            or ("relative_motion" in case
                and set(case["relative_motion"]) != set(map(str, frame_ids)))):
        raise SystemExit(f"Incomplete scores for {name}")
    data = [base64.b64encode((root / (k+"-compare.png")).read_bytes()).decode() for k in keys]
    if not all(data):
        raise SystemExit(f"Empty comparison image for {name}")
    first = min(failures, default=None)
    items.append(dict(name=name, ok=case["status"]=="PASS", worst=case["worst"], images=data,
                      measured_motion=len(keys) > 1 or name in with_context,
                      frames=frame_ids, first=first))
if not items or include - {item["name"] for item in items}:
    raise SystemExit("Unknown or empty review selection")
page = (Path(__file__).parent / "review.html").read_text(encoding="utf-8")
output = "selection.html" if include else "review.html"
(root / output).write_text(page.replace("/*DATA*/",json.dumps(items))
    .replace("/*BACKEND*/","Roblox Studio" if report["backend"]=="studio" else "CPU preview"), encoding="utf-8")
