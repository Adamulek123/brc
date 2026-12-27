"""Generate the README graphic from the Windows four-workflow measurements."""

import json
import math
import statistics
from pathlib import Path

from production_suite import SOURCES
from readme_grid import VIEWS

DOCS = Path(__file__).resolve().parents[1] / "docs"
METHODS = {
    "direct": "BRC",
    "fast": "BRC --fast",
    "gltfpack": "gltfpack + BRC",
    "blender": "Blender Decimate + BRC",
}


def summarize(rows):
    groups = {}
    for key, row in rows.items():
        name, method = key.rsplit("-", 1)
        if method not in METHODS:
            raise ValueError(f"Unknown workflow for {key}")
        for field in ("ms", "peak_bytes"):
            trials = row[field]
            if not isinstance(trials, list) or len(trials) != 4 or not all(
                type(t) in (int, float) and math.isfinite(t) and t > 0 for t in trials
            ):
                raise ValueError(f"Invalid {field} trials for {key}")
        groups.setdefault(method, {})[name] = row
    names = {name for name, _, _ in VIEWS}
    sources = {}
    for collection in SOURCES:
        path = DOCS.parent / "assets/production" / f"{collection}.json"
        for model in json.loads(path.read_bytes())["models"]:
            if model["id"] in names:
                sources[model["id"]] = model["sha256"]
    if len(sources) != 4:
        raise ValueError("Expected four pinned models")
    for method, label in METHODS.items():
        samples = groups.get(method, {})
        if {k: r["source_sha256"] for k, r in samples.items()} != sources:
            raise ValueError(f"Unexpected source models for {method}")
        seconds = sum(statistics.median(r["ms"]) for r in samples.values()) / 1000
        mib = max(max(r["peak_bytes"]) for r in samples.values()) / (1024**2)
        triangles = sum(r["actual"]["triangles"] for r in samples.values())
        yield label, seconds, mib, triangles


def render(results):
    longest = max(row[1] for row in results)
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="250" viewBox="0 0 900 250" role="img" aria-labelledby="title description">',
        '<title id="title">Four models to Roblox modules on Windows</title>',
        '<desc id="description">Sum of median build times, largest process working set and total triangles. Fast skips visual checks.</desc>',
        '<rect width="900" height="250" rx="14" fill="#10151d"/>',
        '<g font-family="system-ui, sans-serif" font-size="17" fill="#f3f6fa">',
        '<g fill="#b0bed0" font-weight="600" font-size="15">',
        '<text x="26" y="34">Workflow</text><text x="290" y="34">Build time</text>',
        '<text x="718" y="34" text-anchor="end">Peak RAM</text>',
        '<text x="874" y="34" text-anchor="end">Triangles</text></g>',
        '<path d="M26 50H874" stroke="#394454"/>',
    ]
    for i, (label, seconds, mib, count) in enumerate(results):
        y = 84 + 46 * i
        color = ["#6adfc4", "#87b9ff", "#98a6bb", "#98a6bb"][i]
        lines.extend(
            [
                f'<text x="26" y="{y}">{label}</text>',
                f'<rect x="290" y="{y - 13}" width="{205 * seconds / longest:.1f}" height="13" rx="3" fill="{color}"/>',
                f'<g text-anchor="end" style="font-variant-numeric:tabular-nums"><text x="578" y="{y}">{seconds:.2f} s</text>',
                f'<text x="718" y="{y}">{mib:.1f} MiB</text>',
                f'<text x="874" y="{y}">{count:,}</text></g>',
            ]
        )
    return "\n".join([*lines, "</g></svg>", ""])


if __name__ == "__main__":
    data = json.loads((DOCS / "measurements/readme-windows.json").read_bytes())
    svg = render(list(summarize(data["rows"])))
    (DOCS / "showcase/workflows.svg").write_text(svg, encoding="utf-8")
