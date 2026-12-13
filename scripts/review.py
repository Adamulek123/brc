"""Create a standalone interactive summary for local sharing, without a web server."""
from pathlib import Path
import base64
import json
import sys

root = Path(sys.argv[1])
report = json.loads((root / "report.json").read_text())
frames = json.loads((root / "scores.json").read_text())["frames"]
items = []
for case in report["cases"]:
    name = case["case"]
    keys = sorted((k for k in frames if k.startswith(name+"/")), key=lambda k:int(k.split("/")[1]))
    data = [base64.b64encode((root / (k+"-compare.png")).read_bytes()).decode() for k in keys]
    items.append(dict(name=name, ok=case["status"]=="PASS", worst=case["worst"], images=data,
                      frames=[int(k.split("/")[1]) for k in keys], first=case["first_failure"]))
page = (Path(__file__).parent / "review.html").read_text(encoding="utf-8")
(root / "review.html").write_text(page.replace("/*DATA*/",json.dumps(items))
    .replace("/*BACKEND*/","Roblox Studio" if report["backend"]=="studio" else "CPU preview"), encoding="utf-8")
