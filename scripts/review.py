"""Create a standalone interactive summary for local sharing, without a web server."""
from pathlib import Path
import base64
import json
import sys

root = Path(sys.argv[1])
include = set(sys.argv[2:])
report = json.loads((root / "report.json").read_text())
frames = json.loads((root / "scores.json").read_text())["frames"]
items = []
for case in report["cases"]:
    name = case["case"]
    if include and name not in include:
        continue
    keys = sorted((k for k in frames if k.startswith(name+"/")), key=lambda k:int(k.split("/")[1]))
    data = [base64.b64encode((root / (k+"-compare.png")).read_bytes()).decode() for k in keys]
    items.append(dict(name=name, ok=case["status"]=="PASS", worst=case["worst"], images=data,
                      frames=[int(k.split("/")[1]) for k in keys], first=case["first_failure"]))
if not items or include - {item["name"] for item in items}:
    raise SystemExit("Unknown or empty review selection")
page = (Path(__file__).parent / "review.html").read_text(encoding="utf-8")
output = "selection.html" if include else "review.html"
(root / output).write_text(page.replace("/*DATA*/",json.dumps(items))
    .replace("/*BACKEND*/","Roblox Studio" if report["backend"]=="studio" else "CPU preview"), encoding="utf-8")
