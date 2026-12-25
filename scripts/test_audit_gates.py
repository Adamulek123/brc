"""Offline mutations of approved reports and fresh close-up evidence."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import check_visual_release as release
import edge_suite
import unseen_suite as unseen


class ReleaseEvidence(unittest.TestCase):
    def setUp(self):
        path = release.PIN.with_name("visual-fittings-windows.json")
        self.report = json.loads(path.read_bytes())

    def test_require_camera_scope_output_hashes_and_derived_scores(self):
        key = "khronos-carconcept"
        for branch in ("rows", "standard_retry"):
            for change in (
                lambda r: r["directions"].reverse(),
                lambda r: r.update(directions=[[1, 0, 0]] * 5),
                lambda r: r["base_color"].update(scope="other"),
                lambda r: r.pop("module_sha256"),
                lambda r: r.update(packet_sha256="g" * 64),
                lambda r: r.update(worst_fraction=-1),
                lambda r: r.update(independent_only="unknown"),
            ):
                report = deepcopy(self.report)
                change(report[branch][key])
                with self.subTest(branch=branch, change=change), self.assertRaises(ValueError):
                    with redirect_stdout(io.StringIO()):
                        release.check(report)

    def test_retry_cannot_lose_a_passing_light(self):
        row = self.report["standard_retry"]["khronos-carconcept"]
        dim = next(
            v for v in row["cycles"]["views"]
            if v["pitch"] == -15 and v["light_scale"] == 0.25
        )
        self.assertTrue(dim["passed"])
        dim.update(color=0.061, passed=False)
        with (
            redirect_stdout(io.StringIO()),
            self.assertRaisesRegex(ValueError, "lost lighting color"),
        ):
            release.check(self.report)

    def test_wrong_automatic_mode(self):
        result = dict(
            adaptive=True, bake_normals=True, visual="coverage_control",
            policy=dict(source="builtin", target="roblox-mobile", profile="standard"),
        )
        edge_suite.check_strategy(result, automatic=True)
        for key in ("profile", "target", "source"):
            bad = dict(result, policy={**result["policy"], key: "wrong"})
            with self.assertRaisesRegex(ValueError, "policy"):
                edge_suite.check_strategy(bad, automatic=True)
        with self.assertRaisesRegex(ValueError, "strategy"):
            edge_suite.check_strategy(dict(result, visual="disabled"), automatic=True)


class PropEvidence(unittest.TestCase):
    def setUp(self):
        self.models = json.loads(unseen.PINS.read_bytes())["models"]
        self.pin = json.loads(release.PIN.with_name("unseen-windows.json").read_bytes())
        self.rows = deepcopy(self.pin["rows"])

    def check(self):
        with redirect_stdout(io.StringIO()):
            unseen.check_regressions(self.rows, self.models, self.pin)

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
                self.models[-1].update(asset=asset, id="ph-" + asset.replace("_", "-"))
                path.write_text(json.dumps({"models": self.models}))
                with (
                    patch.object(unseen, "PINS", path),
                    patch.object(unseen, "verify") as verify,
                ):
                    with self.assertRaisesRegex(ValueError, "overlap"):
                        unseen.models(True)
                    verify.assert_not_called()


class DetailEvidence(unittest.TestCase):
    def test_fresh_and_pinned_hashes_and_non_edge_failures(self):
        from detail_review import review
        from PIL import Image

        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            pinned, fresh = root / "case-source.png", root / "fresh.png"
            Image.new("RGBA", (32, 32), "white").save(pinned)
            Image.new("RGBA", (32, 32), "black").save(fresh)
            region = dict(xywh=[0, 0, 8, 8], min_iou=0.95, max_color=0.06)
            policy = {"case": dict(source_png=release.sha(pinned), regions={"plate": region})}
            source = dict(sha256="src", image=fresh.name, png_sha256=release.sha(fresh))
            module = dict(sha256="out", image=fresh.name)
            case = dict(id="case", pitch=0, yaw=0, source=source, module=module)
            (root / "data.json").write_text(json.dumps(dict(cases=[case], render={})))
            result = review(root, policy, root)
            plate = result["cases"]["case"]["regions"]["plate"]
            self.assertEqual(plate["failed_checks"], ["color"])
            fresh.write_bytes(pinned.read_bytes())
            with self.assertRaisesRegex(ValueError, "Stale source"):
                review(root, policy, root)


if __name__ == "__main__":
    unittest.main()
