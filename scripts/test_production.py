"""Audit production evidence without compiler binaries, downloads or Blender."""

import hashlib
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import compare_glb
import production_blend as blend
import production_client as client
import production_diagnostic as diagnostic
import production_suite as suite
import verify_asset
from bench_mobile import accepted
from production_blend import distinct_faces
from production_client import require_lighting
from production_diagnostic import failures
from production_suite import (
    POLICIES,
    ROOT,
    SOURCES,
    apply_colors,
    refusal,
    rejection,
    sha,
    summarize,
)


class KitReview(unittest.TestCase):
    def test_blender_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, module = root / "asset.glb", root / "Scene.rbxmx"

            def render(command, **kwargs):
                work = kwargs["cwd"]
                self.assertIn("--disable-autoexec", command)
                self.assertEqual(kwargs["check"], True)
                if fault == "blender":
                    raise subprocess.CalledProcessError(2, command)
                job = json.loads((work / "job.json").read_bytes())
                geo = dict(source_sha256=job["source_sha256"], module_sha256=job["module_sha256"],
                           packet_sha256="a" * 64, source_triangles=2, module_triangles=2,
                           directions=[[1, -2, 3], [0, 1, 0], [0, 0, 1], [1, 1, 1], [-2, 1, 1]],
                           ious=[1.0] * 5, passed=True)
                rgb = dict(geo, scope="opaque_base_color", colors=[0.0] * 5)
                images = work / "images"
                images.mkdir()
                for i in range(1, 6):
                    image = images / f"{i}.png"
                    image.write_bytes(bytes([i]))
                report = dict(geometry=geo, base_color=rgb, gate_passed=True, release_verified=False,
                              images={p.name: sha(p) for p in images.iterdir()})
                if fault == "missing":
                    image.unlink()
                elif fault == "changed":
                    image.write_bytes(b"changed")
                elif fault == "input":
                    source.write_bytes(b"changed")
                elif fault == "digest":
                    rgb["module_sha256"] = "b" * 64
                elif fault == "duplicate":
                    geo["directions"][4] = geo["directions"][0]
                elif fault == "scaled":
                    geo["directions"] = rgb["directions"] = [[i, i, i] for i in range(1, 6)]
                elif fault == "boolean triangles":
                    geo["source_triangles"] = 1
                    rgb["source_triangles"] = True
                elif fault == "float triangles":
                    rgb["module_triangles"] = 2.0
                elif fault in ("miss", "false pass"):
                    rgb["colors"][4] = 0.1
                    if fault == "miss":
                        report["gate_passed"] = rgb["passed"] = False
                elif fault == "malformed":
                    del report["gate_passed"]
                (work / "result.json").write_text(json.dumps(report))

            for fault in ("pass", "miss", "missing", "changed", "input", "digest",
                          "duplicate", "scaled", "boolean triangles", "float triangles",
                          "false pass", "malformed", "blender"):
                output = root / fault
                source.write_bytes(b"source")
                module.write_bytes(b"module")
                args = ["compare_glb", str(source), str(module), str(output), "--blender", sys.executable]
                with (self.subTest(fault=fault), patch.object(sys, "argv", args),
                      patch.object(compare_glb.subprocess, "run", render), patch("builtins.print") as log):
                    expected = {"pass": 0, "miss": 1}.get(fault, 2)
                    self.assertEqual(compare_glb.main(), expected)
                    reply = json.loads(log.call_args.args[0])
                    self.assertEqual(reply["exit"], expected)
                    if expected == 2:
                        self.assertFalse(output.exists())
                    else:
                        self.assertEqual(json.loads((output / "report.json").read_bytes()), reply)
                        self.assertEqual(reply["result"]["images"],
                                         {f"{i}.png": sha(output / f"{i}.png") for i in range(1, 6)})


def expected_limits(policy):
    return {
        "triangles": policy["triangles"],
        "mesh_parts": policy["parts"],
        "texture_rgba_bytes": policy["texture_bytes"],
        "packet_bytes": policy["packet_bytes"],
    }


class Production(unittest.TestCase):
    def test_review_workspace_cleans_up_after_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            with self.assertRaisesRegex(RuntimeError, "render failed"):
                with verify_asset.workspace(parent) as work:
                    self.assertEqual(work.parent, parent.resolve())
                    (work / "job.json").write_text("{}")
                    raise RuntimeError("render failed")
            self.assertEqual(list(parent.iterdir()), [])

    def test_only_checks_selected_files_and_the_whole_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scratch = root / ".local/production"
            folder = scratch / "sample"
            folder.mkdir(parents=True)
            selected = folder / "a.glb"
            selected.write_bytes(b"abc")
            entry = {
                "id": "a",
                "path": selected.relative_to(root).as_posix(),
                "sha256": sha(selected),
                "bytes": 3,
            }
            other = dict(
                entry, id="b", path=".local/production/sample/b.glb", sha256="0" * 64
            )
            manifest = root / "assets/production/sample.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({"models": [entry, other]}))
            with (
                patch.object(suite, "ROOT", root),
                patch.object(suite, "SCRATCH", scratch),
            ):
                names = ["sample"]
                pins, models = suite.load(names, ["a"])
                self.assertEqual(pins, {"sample": sha(manifest)})
                self.assertEqual(models, [entry])
                with self.assertRaises(FileNotFoundError):
                    suite.load(names)
                for ids in (["a", "a"], ["missing"], []):
                    with self.assertRaisesRegex(ValueError, "unknown or duplicate"):
                        suite.load(names, ids)
                selected.write_bytes(b"xyz")
                with self.assertRaisesRegex(ValueError, "changed source"):
                    suite.load(names, ["a"])
                selected.write_bytes(b"abc")
                manifest.write_text(json.dumps({"models": [entry, other, other]}))
                with self.assertRaisesRegex(ValueError, "duplicate id"):
                    suite.load(names, ["a"])

    def test_color_gate(self):
        row = {"status": "passed", "directions": [[a, 0, 1] for a in range(5)]}
        proof = {
            "id": "model",
            "directions": row["directions"],
            "colors": [0.06] * 5,
            "ious": [0.95] * 5,
            "scope": "opaque_base_color",
            "flags": [],
            "passed": True,
        }
        apply_colors({"model": row}, [proof])
        self.assertEqual(row["status"], "passed")
        for change in (
            {"colors": [0.2] * 5},
            {"ious": [0.94] * 5},
            {"ious": [1] * 4},
            {"directions": row["directions"][::-1]},
            {"colors": [float("nan")] * 5},
        ):
            with self.assertRaises(ValueError):
                apply_colors({"model": row}, [proof | change])
        apply_colors({"model": row}, [proof | {"colors": [0.1] * 5, "passed": False}])
        self.assertEqual(row["status"], "color")
        row["status"] = "silhouette"
        apply_colors({"model": row}, [proof])
        self.assertEqual(row["status"], "silhouette")

    def test_blender_duplicate_faces(self):
        # Two instances of a mesh with reversed duplicate indices. An
        # additional, unused mesh must not contribute to the active scene.
        mesh = {"primitives": [{"indices": 0}]}
        doc = {
            "accessors": [
                {"count": n, "componentType": 5123, "bufferView": 0} for n in (9, 3)
            ],
            "bufferViews": [{"byteOffset": 4}],
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0, "children": [1]}, {"mesh": 0}, {"mesh": 1}],
            "meshes": [mesh, {"primitives": [{"indices": 1}]}],
        }
        body = json.dumps(doc).encode()
        body += b" " * (-len(body) % 4)
        source = Mock()
        source.read_bytes.return_value = (
            struct.pack("<4sIII4s", b"glTF", 2, 52 + len(body), len(body), b"JSON")
            + body
            + struct.pack("<I4sI9Hxx", 24, b"BIN\0", 0, 0, 1, 2, 2, 1, 0, 0, 2, 3)
        )
        self.assertEqual(distinct_faces(source), 4)

    def test_errors(self):
        batch = {"exit": 2, "result": {"fits": [{"exit": 2, "error": "broken"}]}}
        self.assertFalse(accepted(batch, False))
        self.assertTrue(accepted(batch, True))
        self.assertFalse(accepted({"exit": 2, "error": "broken"}, True))
        self.assertFalse(accepted({"exit": 2, "result": {"fits": []}}, True))
        with self.assertRaises(ValueError):
            rejection("broken")
        with self.assertRaises(ValueError):
            rejection(
                "static GLB import failed, try Blender evaluation with --input or save as .blend: bad file"
            )
        limits = expected_limits(POLICIES["standard"])
        attempt = {
            "actual": limits,
            "metrics": {"color": 0.06, "iou": 0.95},
            "violations": [],
        }
        with self.assertRaisesRegex(ValueError, "invalid visual refusal"):
            refusal({"misses": [attempt]}, {"resource_passed": True, "limits": limits})
        with self.assertRaisesRegex(ValueError, "expected exactly one refusal reason"):
            refusal(
                {"misses": [{"metrics": None, "violations": []}]},
                {"resource_passed": False},
            )

    def digest(self, value):
        self.assertRegex(value, r"^[a-f0-9]{64}$")

    def fit(self, row, policy, model, route):
        if row["status"] == "unsupported":
            self.assertEqual(route, "native")
            self.assertEqual(
                rejection(
                    "static GLB import failed, try Blender evaluation with --input or save as .blend: "
                    + row["reason"]
                ),
                row,
            )
            return
        removed = row.get("duplicate_faces_removed", 0)
        expected = (
            244
            if route == "saved-blend" and model["id"] == "khronos-abeautifulgame"
            else 0
        )
        self.assertEqual(removed, expected)
        self.assertEqual(row["source_triangles"] + removed, model["triangles"])
        self.digest(row["control_rgb"])
        if route == "saved-blend":
            self.digest(row["blend_sha256"])
            self.assertGreater(row["blend_bytes"], 0)
        limits = expected_limits(policy)
        if row["status"] in ("visual", "budget"):
            self.assertNotIn("module_sha256", row)
            self.assertEqual(12, row["attempts"])
            self.assertEqual(
                [(a["budget"], a["atlas_size"]) for a in row["misses"]],
                [
                    (policy["triangles"] // d, n)
                    for d in (1, 2, 4)
                    for n in (256, 128, 64, 32)
                ],
            )
            for a in row["misses"]:
                actual = a["actual"]
                if actual is None:
                    self.assertEqual(a["violations"], ["atlas_too_small"])
                    self.assertIsNone(a["metrics"])
                    self.assertLess(
                        a["atlas_size"] // math.ceil(math.sqrt(model["materials"])), 8
                    )
                    continue
                self.assertEqual(set(actual), set(limits))
                errors = {
                    k for k, v in actual.items() if v is not None and v > limits[k]
                }
                self.assertEqual(set(a["violations"]), errors)
                self.assertEqual(bool(errors), a["metrics"] is None)
                if not errors:
                    self.assertTrue(all(v and v > 0 for v in actual.values()))
            check = dict(row)
            refusal(check, {"resource_passed": row["status"] == "visual"})
            self.assertEqual(row, check)
            return
        for k in ("packet_sha256", "module_sha256"):
            self.digest(row[k])
        self.assertEqual(set(limits), set(row["actual"]))
        self.assertTrue(all(0 < row["actual"][k] <= v for k, v in limits.items()))
        self.assertGreater(row["module_bytes"], row["actual"]["packet_bytes"])
        self.assertIn(type(row["iou"]), (float, int))
        self.assertIn(type(row["color"]), (float, int))
        self.assertTrue(0.95 <= row["iou"] <= 1 and 0 <= row["color"] <= 0.06)
        self.assertEqual(row["status"], self.independent_status(row))

    def independent_status(self, row):
        self.assertEqual(len(row["views"]), 5)
        self.assertEqual(len(row["directions"]), 5)
        self.assertEqual(len({tuple(d) for d in row["directions"]}), 5)
        for value in row["views"]:
            self.assertIn(type(value), (float, int))
            self.assertTrue(0 <= value <= 1)
        status = "passed" if min(row["views"]) >= 0.95 else "silhouette"
        if "base_color" in row:
            check = {"status": status, "directions": row["directions"]}
            proof = dict(row["base_color"], id="case", directions=row["directions"])
            apply_colors({"case": check}, [proof])
            status = check["status"]
        return status

    def test_diagnostic(self):
        self.check_diagnostic("production-diagnostic", "production-v2")
        self.check_diagnostic("production-v3-diagnostic", "production-v3")
        self.check_diagnostic("production-v4-diagnostic", "production-v4")

    def test_strict_lighting_evidence(self):
        source = ROOT / "docs/measurements/production-v3-diagnostic-windows.json"
        report = json.loads(source.read_bytes())
        missed = failures(report)
        self.assertEqual(len(missed), 10)
        self.assertCountEqual(
            missed["khronos-stainedglasslamp"], ["silhouette", "cycles"]
        )
        row = next(iter(report["rows"].values()))
        views = row["cycles"]["views"]
        for invalid in (
            views[:-1],
            [views[0]] * 6,
            [dict(views[0], iou=float("nan")), *views[1:]],
            [views[0], dict(views[1], light_scale=True), *views[2:]],
            [dict(views[0], passed=not views[0]["passed"]), *views[1:]],
        ):
            row["cycles"]["views"] = invalid
            with self.assertRaises(ValueError):
                failures(report)

    def test_exact_lighting_replay(self):
        root = ROOT / "docs/measurements"
        data = json.loads((root / "production-v4-coverage-windows.json").read_bytes())
        proof = json.loads(
            (root / "production-v4-diagnostic-windows.json").read_bytes()
        )
        accepted = []
        for name, row in proof["rows"].items():
            module = data["rows"][name + "/standard"]
            self.assertEqual(row["module_sha256"], module["module_sha256"])
            if row["independent_only"] == "passed" and row["cycles"]["passed"]:
                accepted.append(name)
            else:
                with self.assertRaises(ValueError):
                    require_lighting(data, proof, [name], "standard")
        require_lighting(data, proof, accepted, "standard")
        with self.assertRaises(ValueError):
            require_lighting(data, proof, accepted, "compact")
        first = proof["rows"][accepted[0]]
        first["packet_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            require_lighting(data, proof, accepted, "standard")

    def check_diagnostic(self, diagnostic_file, native_file):
        root = ROOT / "docs/measurements"
        r = json.loads((root / f"{diagnostic_file}-windows.json").read_bytes())
        native = json.loads((root / f"{native_file}-windows.json").read_bytes())
        self.assertIs(r["diagnostic_only"], True)
        self.assertIs(r["lit_gate_evaluated"], False)
        for key in ("binary_sha256", "manifests"):
            self.assertEqual(native[key], r[key])
        if native_file in ("production-v3", "production-v4"):
            self.assertEqual(native["blender_sha256"], r["cycles_blender_sha256"])
        self.assertEqual(list(r["rows"]), native["models"])
        self.assertEqual(r["limits"], expected_limits(POLICIES["standard"]))
        for name, row in r["rows"].items():
            with self.subTest(name=name):
                self.assertNotIn("gate_passed", row)
                self.assertNotIn("status", row)
                release = native["rows"][name + "/standard"]
                self.assertEqual(row["source_triangles"], release["source_triangles"])
                if native_file in ("production-v3", "production-v4"):
                    self.assertIn("cycles", row)
                    if release["status"] == "passed":
                        self.assertEqual(row["module_sha256"], release["module_sha256"])
                if row["independent_only"] == "budget":
                    self.assertTrue(row["violations"] and all(row["violations"]))
                    self.assertEqual(release["status"], "budget")
                    continue
                self.assertEqual(set(row["actual"]), set(r["limits"]))
                for k, limit in r["limits"].items():
                    self.assertTrue(0 < row["actual"][k] <= limit)
                for k in ("module_sha256", "packet_sha256"):
                    self.digest(row[k])
                self.assertIn("base_color", row)
                self.assertEqual(row["independent_only"], self.independent_status(row))
                if "cycles" in row:
                    lit = row["cycles"]
                    self.assertEqual(lit["scope"], "cycles_agx_rgba")
                    self.assertEqual(lit["samples"], 16)
                    self.assertEqual(
                        [
                            (v["pitch"], v["yaw"], v["light_scale"])
                            for v in lit["views"]
                        ],
                        [
                            (pitch, yaw, s)
                            for pitch, yaw in ((-15, 20), (35, 115), (60, 230))
                            for s in (0.25, 1.0)
                        ],
                    )
                    for v in lit["views"]:
                        self.assertTrue(0 <= v["iou"] <= 1 and 0 <= v["color"] <= 1)
                        self.assertIs(
                            v["passed"], v["iou"] >= 0.95 and v["color"] <= 0.06
                        )
                    self.assertIs(lit["passed"], all(v["passed"] for v in lit["views"]))

    def test_studio_client(self):
        root = ROOT / "docs/measurements"
        runs = json.loads((root / "production-client-windows.json").read_bytes())
        self.assertEqual(set(runs), {"original", "background", "current"})
        self.assertEqual(
            runs["background"]["place_sha256"], runs["current"]["place_sha256"]
        )
        windows = runs["current"]["window_samples"]
        self.assertGreater(windows["count"], 0)
        self.assertTrue(0 <= windows["minimized"] <= windows["count"])
        for build, data in runs.items():
            path = root / (
                "production-windows.json"
                if build == "original"
                else "production-v2-windows.json"
            )
            self.digest(data["report_sha256"])
            self.assertEqual(
                data["report_lf_sha256"],
                hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
            )
            self.digest(data["place_sha256"])
            rows = json.loads(path.read_bytes())["rows"]
            expected = {
                key.removesuffix("/standard"): {
                    k: row[k] for k in ("actual", "module_sha256", "packet_sha256")
                }
                for key, row in rows.items()
                if key.endswith("/standard") and row["status"] == "passed"
            }
            self.assertEqual(data["sources"], expected)
            self.assertEqual(
                set(data["presets"]), {"samsung_galaxy_a06", "iphone_17_pro"}
            )
            for samples in data["presets"].values():
                self.assertCountEqual([s["scene"] for s in samples], list(expected))
                for sample in samples:
                    result = sample["result"]
                    self.assertIs(type(sample["ok"]), bool)
                    if not sample["ok"]:
                        self.assertTrue(isinstance(result, str) and result)
                        continue
                    for field in ("touch", "running", "studio"):
                        self.assertIs(result[field], True)
                    self.assertEqual(
                        result["meshes"],
                        expected[sample["scene"]]["actual"]["mesh_parts"],
                    )
                    self.assertEqual(result["samples"], 120)
                    frame = result["frameMs"]
                    for key in ("p50", "p95", "max"):
                        self.assertIn(type(frame[key]), (int, float))
                        self.assertTrue(math.isfinite(frame[key]))
                    self.assertTrue(0 < frame["p50"] <= frame["p95"] <= frame["max"])
                    self.assertIs(result["frameBudget30"], frame["p95"] <= 1000 / 30)

    def test_reports(self):
        manifests = {n: ROOT / "assets/production" / (n + ".json") for n in SOURCES}
        sources = [
            m for f in manifests.values() for m in json.loads(f.read_bytes())["models"]
        ]
        self.assertEqual(24, len(sources))
        self.assertEqual(len(sources), len({m["sha256"] for m in sources}))
        expected = {m["id"]: m for m in sources}
        self.assertEqual(len(sources), len(expected))
        for route, file in (
            ("native", "production-windows"),
            ("saved-blend", "production-blend-windows"),
            ("native", "production-v2-windows"),
            ("native", "production-v3-windows"),
            ("native", "production-v4-windows"),
            ("native", "production-v4-coverage-windows"),
            ("saved-blend", "production-v2-blend-windows"),
        ):
            r = json.loads((ROOT / "docs/measurements" / (file + ".json")).read_bytes())
            self.assertEqual(route, r["route"])
            if "coverage" in file:
                self.assertEqual(r["control_method"], "coverage_control")
            if "v2" in file or "v3" in file or "v4" in file:
                self.assertEqual(
                    r["color_gate"],
                    {"scope": "opaque_base_color", "iou": 0.95, "mae": 0.06},
                )
                for row in r["rows"].values():
                    self.assertNotEqual(row["status"], "unsupported")
                    self.assertEqual("base_color" in row, "actual" in row)
            self.assertEqual(r["manifests"], {n: sha(f) for n, f in manifests.items()})
            self.digest(r["binary_sha256"])
            self.digest(r["blender_sha256"])
            self.assertEqual(r["models"], list(expected))
            policies = (
                POLICIES if route == "native" else {"standard": POLICIES["standard"]}
            )
            self.assertEqual(r["policies"], policies)
            self.assertEqual(
                set(r["rows"]), {k + "/" + tier for k in expected for tier in policies}
            )
            for key, row in r["rows"].items():
                name, tier = key.split("/")
                with self.subTest(route=route, key=key):
                    self.fit(row, policies[tier], expected[name], route)
                    if "v3" in file or "v4" in file:
                        for attempt in row.get("misses", [row]):
                            if attempt.get("metrics") or "iou" in attempt:
                                coverage = attempt["coverage"]
                                if "coverage" in file:
                                    metric = attempt.get("metrics", attempt)
                                    for k in ("color", "iou"):
                                        self.assertEqual(metric[k], coverage[k])
                                    original = attempt["brightness"]
                                    score = original["metrics"]
                                    for k in ("color", "iou"):
                                        self.assertIn(type(score[k]), (float, int))
                                        self.assertTrue(0 <= score[k] <= 1)
                                    self.assertIs(
                                        original["passed"],
                                        score["iou"] >= 0.95 and score["color"] <= 0.06,
                                    )
                                for metric in ("iou", "color"):
                                    self.assertTrue(0 <= coverage[metric] <= 1)
                                self.assertTrue(
                                    0 < coverage["union_samples"] <= 256 * 256 * 4
                                )
            self.assertEqual(
                set(r["samples"]), {"cold", "ready"} if route == "native" else {"cold"}
            )
            self.assertGreater(r["trials"], 0)
            for transport in r["samples"].values():
                self.assertEqual(set(transport), set(expected))
                for samples in transport.values():
                    self.assertEqual(len(samples), r["trials"])
                    for sample in samples:
                        for k in ("wall_ms", "peak_bytes", "reply_bytes"):
                            self.assertTrue(math.isfinite(sample[k]) and sample[k] > 0)
            self.assertEqual(r["summary"], summarize(r["rows"], r["samples"]))


class Evidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.limits = suite.resource_limits(suite.POLICIES["standard"])

    def test_refusals(self):
        over = dict(
            self.limits, mesh_parts=25, texture_rgba_bytes=None, packet_bytes=None
        )
        budget = {"actual": over, "metrics": None, "violations": ["mesh_parts"]}
        visual = {
            "actual": self.limits,
            "metrics": {"iou": 0.94, "color": 0},
            "violations": [],
        }
        result = {"resource_passed": True, "limits": self.limits}
        row = {"misses": [budget, visual]}
        suite.refusal(row, result)
        self.assertEqual(row["status"], "visual")
        for bad in (
            dict(budget, metrics=visual["metrics"]),
            dict(budget, violations=["triangles"]),
            dict(budget, actual=self.limits),
            dict(visual, actual=over),
        ):
            with self.assertRaises(ValueError):
                suite.refusal({"misses": [visual, bad]}, result)

    def test_packed_refusal_requires_measured_coverage(self):
        model = {"path": "test.glb", "triangles": 10}
        metrics = {"iou": 0.94, "color": 0}
        candidate = dict(
            actual=self.limits,
            metrics=metrics,
            violations=[],
            coverage=dict(metrics, union_samples=100),
            brightness=1,
        )
        result = dict(
            input=str(suite.ROOT / model["path"]),
            visual="coverage_control",
            limits=self.limits,
            selected=None,
            control=dict(source_triangles=10, texture_rgba_bytes=4, rgb_sha256="test"),
            candidates=[candidate],
            gate_passed=False,
            resource_passed=True,
        )
        args = (model, ["standard"], self.work, self.work, 1, [{"exit": 1, "result": result}])
        self.assertEqual(suite.verify_pack(*args, coverage=True)["standard"]["status"], "visual")
        candidate["coverage"]["union_samples"] = 0
        with self.assertRaisesRegex(ValueError, "coverage"):
            suite.verify_pack(*args, coverage=True)

    def test_packed_budget_refusal_has_no_coverage(self):
        model = {"path": "test.glb", "triangles": 10}
        candidate = dict(
            actual=dict(self.limits, packet_bytes=self.limits["packet_bytes"] + 1),
            metrics=None,
            violations=["packet_bytes"],
        )
        result = dict(
            input=str(suite.ROOT / model["path"]),
            limits=self.limits,
            selected=None,
            control=dict(source_triangles=10, texture_rgba_bytes=4, rgb_sha256="test"),
            candidates=[candidate],
            gate_passed=None,
            resource_passed=False,
        )
        args = (model, ["standard"], self.work, self.work, 1, [{"exit": 1, "result": result}])
        for coverage in (False, True):
            result["visual"] = "coverage_control" if coverage else "compiler_control"
            for fields in ({}, {"coverage": None}):
                with patch.dict(candidate, fields):
                    row = suite.verify_pack(*args, coverage=coverage)["standard"]
                    self.assertEqual(row["status"], "budget")
            for samples in (0, 100):
                fake = dict(iou=1, color=0, union_samples=samples)
                with (
                    self.subTest(coverage=coverage, samples=samples),
                    patch.dict(candidate, coverage=fake),
                    self.assertRaisesRegex(ValueError, "coverage"),
                ):
                    suite.verify_pack(*args, coverage=coverage)

    def test_diagnostic_requires_real_budget_misses(self):
        model = {"id": "test", "triangles": 10, "path": "test.glb"}
        result = {
            "input": str(suite.ROOT / model["path"]),
            "selected": None,
            "resource_passed": False,
            "limits": self.limits,
        }
        reply = (1, {"fits": [{"exit": 1, "result": result}]}, {})
        with (
            patch.object(diagnostic, "load", return_value=({}, [model])),
            patch.object(diagnostic, "invoke", return_value=reply),
        ):
            for i, attempts in enumerate(
                ([], [{"violations": []}], [{"violations": ["atlas_too_small"]}])
            ):
                result["candidates"] = attempts
                folder = self.work / str(i)
                folder.mkdir()
                if i < 2:
                    with self.assertRaises(ValueError):
                        diagnostic.inspect(Path(__file__), None, folder, lit=True)
                else:
                    report = diagnostic.inspect(Path(__file__), None, folder, lit=True)
                    self.assertEqual(diagnostic.failures(report), {"test": ["budget"]})
                    self.assertIsNone(report["cycles_blender_sha256"])

    def test_independent_imports_must_agree(self):
        job = {
            "id": "test",
            "source": "test.glb",
            "source_sha256": "a",
            "module_sha256": "b",
            "packet_sha256": "c",
        }
        row = {"source_triangles": 10, "actual": {"triangles": 3}}
        shape = dict(
            job,
            source_triangles=10,
            module_triangles=3,
            directions=[(1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 1), (-2, 1, 1)],
            ious=[1] * 5,
            passed=True,
        )
        color = dict(
            shape,
            source_triangles=9,
            scope="opaque_base_color",
            colors=[0] * 5,
            flags=[],
        )
        with (
            patch.object(suite, "verify_views", side_effect=[[shape], [color]]),
            patch.object(blend, "distinct_faces", return_value=9),
            self.assertRaisesRegex(ValueError, "between imports"),
        ):
            suite.verify_geometry(None, self.work, [job], {"test": row}, colors=True)

    def test_invalid_or_changed_report_stops_build(self):
        report = self.work / "report.json"
        exe = Path(__file__)
        data = json.loads(
            (
                suite.ROOT / "docs/measurements/production-v4-coverage-windows.json"
            ).read_bytes()
        )
        data["binary_sha256"] = suite.sha(exe)
        name, row = next(
            (k.split("/")[0], v)
            for k, v in data["rows"].items()
            if k.endswith("/standard") and v["status"] == "passed"
        )

        def replay(model, tiers, work, dest, *args):
            (dest / "standard.rbxmx").touch()
            report.write_bytes(report.read_bytes() + b"\n")
            return {"standard": dict(row, status="compiled")}

        with (
            patch.object(client, "SCRATCH", self.work),
            patch.object(
                client,
                "load",
                return_value=(data["manifests"], [{"id": name, "path": "test.glb"}]),
            ),
            patch.object(client, "invoke", return_value=(0, {"fits": []}, {})) as invoke,
            patch.object(client, "verify_pack", side_effect=replay),
            patch.object(client, "build") as build,
        ):
            for change in (
                {"views": [True, *row["views"][1:]]},
                {"directions": [[i, 0, 0] for i in range(5)]},
                {"directions": [[i, i, i] for i in range(1, 6)]},
            ):
                with self.subTest(change=change), patch.dict(row, change):
                    report.write_text(json.dumps(data))
                    with self.assertRaisesRegex(ValueError, "silhouette"):
                        client.prepare(exe, report, self.work / "probe", [name], "standard")
                    invoke.assert_not_called()
            report.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "report changed"):
                client.prepare(exe, report, self.work / "probe", [name], "standard")
        build.assert_not_called()

    def test_changed_blender_invalidates_diagnostic(self):
        blender = self.work / "blender.exe"
        blender.touch()
        model = {"id": "test", "triangles": 1, "path": "test.glb", "sha256": "abc"}
        manifest = {
            "studio_key": "model/1-xyz",
            "source_sha256": "abc",
            "resources": {"actual": self.limits},
        }
        result = {
            "input": str(suite.ROOT / model["path"]),
            "selected": {"actual": self.limits, "module": "Scene.rbxmx"},
        }

        def invoke(exe, folder, requests, timeout):
            (folder / "Scene.rbxmx").touch()
            (folder / "manifest.json").write_text(json.dumps(manifest))
            return 0, {"fits": [{"exit": 0, "result": result}]}, {}

        with (
            patch.object(diagnostic, "load", return_value=({}, [model])),
            patch.object(diagnostic, "invoke", side_effect=invoke),
            patch.object(diagnostic, "packet_cost", return_value=(self.limits, "xyz")),
            patch.object(
                diagnostic,
                "verify_geometry",
                side_effect=lambda *a, **kw: blender.write_bytes(b"changed"),
            ),
            self.assertRaisesRegex(ValueError, "Blender changed"),
        ):
            diagnostic.inspect(Path(__file__), str(blender), self.work)

    def test_blender_sampling_and_deadline(self):
        psutil = MagicMock(NoSuchProcess=ProcessLookupError)
        proc = psutil.Popen.return_value.__enter__.return_value
        proc.memory_info.return_value.rss = 10
        proc.returncode = 0
        child, gone = Mock(), Mock()
        child.memory_info.return_value.rss = 20
        child.exe.return_value = sys.executable
        gone.memory_info.side_effect = ProcessLookupError
        proc.children.return_value = [child, gone]

        def launch(*args, stdout, **kwargs):
            stdout.write(b'{"exit":0}')
            proc.poll.side_effect = [None, 0]
            return psutil.Popen.return_value

        psutil.Popen.side_effect = launch
        with (
            patch.dict(sys.modules, psutil=psutil),
            patch.dict(os.environ, BLENDER=sys.executable),
        ):
            _, sample = blend.measure("compiler", self.work, {})
            self.assertEqual(sample["peak_bytes"], 30)
            child.exe.return_value = __file__
            with self.assertRaisesRegex(ValueError, "missed Blender"):
                blend.measure("compiler", self.work, {})
            with self.assertRaises(subprocess.TimeoutExpired):
                blend.measure("compiler", self.work, {}, timeout=0)
            proc.kill.assert_called_once()
            child.kill.assert_called_once()
            psutil.wait_procs.assert_called_once()


if __name__ == "__main__":
    unittest.main()
