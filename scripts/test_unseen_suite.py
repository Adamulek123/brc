"""Check the frozen prop report and reject stale or broken submissions offline."""

import contextlib
import io
import json
import unittest
from copy import deepcopy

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

    def test_new_refusal(self):
        self.rows[self.key]["status"] = "refused"
        self.assertRaises(ValueError, self.check)

    def test_bad_resources(self):
        self.rows[self.key]["actual"]["triangles"] = 6001
        self.assertRaises(ValueError, self.check)

    def test_bad_metric(self):
        self.rows[self.key]["cycles"]["views"][0]["color"] = 0.9
        self.assertRaises(ValueError, self.check)


if __name__ == "__main__":
    unittest.main()
