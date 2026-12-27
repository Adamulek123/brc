"""Offline evidence checks for the showcase, README and portable review."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import readme_chart
import readme_grid
import showcase_page as page


class Pages(unittest.TestCase):
    def test_archived_chart_is_current(self):
        rows = self.chart_rows()
        svg = readme_chart.render(list(readme_chart.summarize(rows)))
        expected = (page.FOLDER / "workflows.svg").read_text(encoding="utf-8")
        self.assertEqual(svg, expected)

    def test_archived_figures_match_their_manifests(self):
        docs = page.ROOT / "docs"
        details = json.loads((docs / "measurements/edge-detail.json").read_bytes())
        page.check_figures(docs, details)
        real_hash = page.sha
        for name in ("edge/optics-below-source.png", "showcase/mobile.png"):
            def changed(path):
                return "0" * 64 if path == docs / name else real_hash(path)

            with (
                self.subTest(name=name),
                patch.object(page, "sha", changed),
                self.assertRaisesRegex(ValueError, name),
            ):
                page.check_figures(docs, details)

    def test_showcase_rejects_drift(self):
        data = json.loads((page.FOLDER / "data.json").read_bytes())
        rows = json.loads((page.ROOT / page.EDGE).read_bytes())["rows"]
        details = page.ROOT / "docs/measurements/edge-detail.json"
        showcase = json.loads(details.read_bytes())["showcase"]
        lamp = next(c for c in data["cases"] if c["id"] == "lamp")
        for obj, key, value in (
            (data, "reports", ["other.json"]),
            (data["render"], "samples", 1),
            (data, "cases", [lamp]),
            (data, "cases", [*data["cases"], lamp]),
            (lamp, "model_id", "khronos-flighthelmet"),
            (lamp, "pitch", 90),
            (lamp, "yaw", 90),
            (lamp, "trials_ms", []),
            (lamp, "trials_ms", [0, lamp["median_ms"], 1000]),
            (lamp, "trials_ms", [1, lamp["median_ms"], float("inf")]),
            (lamp, "median_ms", 0),
            (lamp["module"], "image", "images/lamp-source.png"),
            (lamp["module"], "png_sha256", "0" * 64),
            (lamp["module"], "packet_bytes", 0),
            (lamp["source"], "texture_rgba_bytes", -1),
            (lamp["module"], "mesh_parts", 0),
            (lamp["review"], "status", "typo"),
            (lamp["review"], "min_iou", 1),
            (lamp["review"], "max_color_mae", 0),
            (lamp["review"], "max_lit_mae", 0),
            (lamp["review"], "directions", []),
            (lamp["review"], "issues", -1),
            (rows[lamp["model_id"]], "independent_only", "failed"),
        ):
            with self.subTest(field=key), patch.dict(obj, {key: value}):
                with self.assertRaises(ValueError):
                    page.validate(data, rows, showcase)

        for value in (-1, 0, True, 1.0, 1310721):
            with (
                self.subTest(cost=value),
                patch.dict(lamp["module"], texture_rgba_bytes=value),
                patch.dict(rows[lamp["model_id"]]["actual"], texture_rgba_bytes=value),
                self.assertRaises(ValueError),
            ):
                page.validate(data, rows, showcase)

    def chart_rows(self):
        path = readme_chart.DOCS / "measurements/readme-windows.json"
        return json.loads(path.read_bytes())["rows"]

    def test_chart_checks_every_trial(self):
        rows = self.chart_rows()
        row = next(iter(rows.values()))
        for field in ("ms", "peak_bytes"):
            for value in (0, -1, float("inf"), float("nan"), True):
                trials = [value, *row[field][1:]]
                with patch.dict(row, {field: trials}), self.assertRaises(ValueError):
                    list(readme_chart.summarize(rows))
        with patch.dict(row, source_sha256="changed"), self.assertRaises(ValueError):
            list(readme_chart.summarize(rows))

    def test_chart_checks_models_against_source_manifest(self):
        rows = self.chart_rows()
        for digest in ("bogus", "0" * 64):
            for row in rows.values():
                row["source_sha256"] = digest
            with self.subTest(digest=digest), self.assertRaises(ValueError):
                list(readme_chart.summarize(rows))

    def test_grid_requires_default_mobile_run(self):
        with tempfile.TemporaryDirectory() as work, patch.object(
            readme_grid, "load", return_value=({}, [])
        ):
            root = Path(work)
            for args in (["--target", "other"], ["--target", "roblox-mobile", "--fast"]):
                report = {"options": [*args, "--brief", "--json"]}
                (root / "report.json").write_text(json.dumps(report))
                with self.assertRaisesRegex(ValueError, "automatic"):
                    readme_grid.build(root, root / "grid", "blender")

    def test_portable_review_starts_at_failure_or_regression(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            cases = []
            frames = {}
            for name, first in (("relative", None), ("absolute", 0)):
                cases.append({
                    "case": name,
                    "first_failure": first,
                    "regressions": [7],
                    "status": "REGRESSION",
                    "worst": {},
                })
                (root / name).mkdir()
                for frame in (0, 7):
                    frames[f"{name}/{frame}"] = {}
                    (root / name / f"{frame}-compare.png").touch()
            report = {"backend": "cpu", "cases": cases}
            (root / "report.json").write_text(json.dumps(report))
            (root / "scores.json").write_text(json.dumps({"frames": frames}))
            script = page.ROOT / "scripts/review.py"
            subprocess.run([sys.executable, script, root], check=True)
            html = (root / "review.html").read_text(encoding="utf-8")
            items, _ = json.JSONDecoder().raw_decode(html.split("const data=", 1)[1])
            self.assertEqual([item["first"] for item in items], [7, 0])


if __name__ == "__main__":
    unittest.main()
