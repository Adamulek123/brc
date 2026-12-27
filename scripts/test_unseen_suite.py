"""Check the frozen prop report and reject stale or broken submissions offline."""

import contextlib
import io
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import unseen_suite as unseen

from unseen_suite import PINS, ROOT, check_regressions


class PropReport(unittest.TestCase):
    def setUp(self):
        self.inputs = json.loads(PINS.read_bytes())["models"]
        self.pin = json.loads(
            (ROOT / "docs/measurements/unseen-windows.json").read_bytes()
        )
        self.rows = deepcopy(self.pin["rows"])
        self.key = next(k for k, r in self.rows.items() if r["status"] == "passed")

    def check(self):
        with contextlib.redirect_stdout(io.StringIO()):
            check_regressions(self.rows, self.inputs, self.pin)

    def test_pinned_report_including_failures(self):
        self.assertEqual(len(self.rows), 30)
        self.check()

    def test_incomplete(self):
        del self.rows[self.key]
        self.assertRaises(ValueError, self.check)

    def test_changed_input(self):
        self.rows[self.key]["source_sha256"] = "0" * 64
        self.assertRaises(ValueError, self.check)

    def test_missing_refusal_evidence(self):
        self.rows[self.key]["status"] = "refused"
        with self.assertRaisesRegex(ValueError, "missing refusal evidence"):
            self.check()

    def test_new_refusal(self):
        refusal = next(r for r in self.rows.values() if r["status"] == "refused")
        self.rows[self.key] = dict(refusal, source_sha256=self.rows[self.key]["source_sha256"])
        with self.assertRaisesRegex(ValueError, f"new failure on {self.key}"):
            self.check()

    def test_bad_resources(self):
        self.rows[self.key]["actual"]["triangles"] = 6001
        self.assertRaises(ValueError, self.check)

    def test_bad_metric(self):
        self.rows[self.key]["cycles"]["views"][0]["color"] = 0.9
        self.assertRaises(ValueError, self.check)

    def test_unexplained_refusal(self):
        row = self.rows["ph-gothic-statue"]
        first = row["misses"][0]
        row["misses"].insert(1, deepcopy(first))
        row["attempts"] += 1
        self.check()
        first["metrics"]["color"] = first["coverage"]["color"] = 0.06
        with self.assertRaisesRegex(ValueError, "visual refusal"):
            self.check()
        first.update(metrics=None, coverage=None, violations=["mesh_parts"])
        with self.assertRaisesRegex(ValueError, "violations"):
            self.check()
        first["actual"].update(mesh_parts=25, texture_rgba_bytes=None, packet_bytes=None)
        self.check()
        row.update(attempts=1, misses=[{}])
        with self.assertRaisesRegex(ValueError, "incomplete refusal"):
            self.check()

    def test_one_packet_refit_preserves_the_full_search(self):
        row = self.rows["ph-gothic-statue"]
        misses = row["misses"]
        first = misses[0]
        retry = deepcopy(first)
        retry.update(budget=5556)
        retry["actual"]["triangles"] = 5555
        first.update(metrics=None, coverage=None, violations=["packet_bytes"])
        first["actual"].update(triangles=6000, texture_rgba_bytes=750000, packet_bytes=3304121)
        misses.insert(1, retry)
        row["attempts"] += 1
        self.check()
        for change in ({"budget": 5557}, {"atlas_size": 128}):
            with patch.dict(retry, change), self.assertRaises(ValueError):
                self.check()
        with patch.dict(retry["coverage"], union_samples=0), self.assertRaises(ValueError):
            self.check()
        with patch.dict(row, misses=misses[:-1], attempts=len(misses) - 1), self.assertRaises(ValueError):
            self.check()
        misses.insert(1, deepcopy(retry))
        row["attempts"] += 1
        with self.assertRaises(ValueError):
            self.check()
        # A compact UV retry can follow a normal-transfer fallback at the same budget.
        misses[1] = deepcopy(first)
        retry["budget"] = first["budget"]
        self.check()
        # A packet miss on the first attempt cannot justify a third after a visual miss.
        with patch.dict(row, misses=[first, retry, deepcopy(retry), *misses[3:]]):
            with self.assertRaisesRegex(ValueError, "unexpected fit retry"):
                self.check()
        # Neither the fallback nor the refit can be deferred past other grid cells.
        for split in (1, 2):
            detached = misses[:split] + misses[3:] + misses[split:3]
            with self.subTest(split=split), patch.dict(row, misses=detached):
                with self.assertRaisesRegex(ValueError, "unexpected fit retry"):
                    self.check()

    def test_new_view_misses_on_existing_failures(self):
        for key in ("ph-digital-wrist-watch", "ph-exterior-aircon-unit"):
            row = self.rows[key]
            view = next(v for v in row["cycles"]["views"] if v["passed"])
            before = view.copy()
            view.update(color=0.061, passed=False)
            with self.assertRaisesRegex(ValueError, "lost lighting color"):
                self.check()
            view.update(before)
        colors = self.rows["ph-exterior-aircon-unit"]["base_color"]["colors"]
        colors[next(i for i, c in enumerate(colors) if c <= 0.06)] = 0.061
        with self.assertRaisesRegex(ValueError, "lost color"):
            self.check()

    def test_preflight_overlap_before_any_download(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            path = Path(tmp) / "manifest.json"
            for asset in ("brass_diya_lantern", "bananas"):
                self.inputs[-1].update(asset=asset, id="ph-" + asset.replace("_", "-"))
                path.write_text(json.dumps({"models": self.inputs}))
                with (
                    patch.object(unseen, "PINS", path),
                    patch.object(unseen, "verify") as verify,
                ):
                    with self.assertRaisesRegex(ValueError, "overlap"):
                        unseen.models(True)
                    verify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
