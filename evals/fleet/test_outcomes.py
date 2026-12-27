"""Offline adversarial checks for the blind kit trials."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_client import digest, read, save, snapshot
from first_grade import FIT_KEYS
from outcome_grade import build_manifests, compare, matched_rejection, project_set, replay_directory, verified_build
from outcome_judge import key, packet, tally
from outcomes import BRIEFS, BOUNDARY, CAMERA, COSTS, TREE, ORIGINAL, STANDARD, TOTAL


class Outcomes(unittest.TestCase):
    def test_blind(self):
        for brief in BRIEFS.values():
            for hint in ("--", "brc.exe", "brc optimize", "brc doctor", "brc fit", "skill.md", "answer key"):
                self.assertNotIn(hint, (BOUNDARY + brief).lower())

    def test_measured_refusal(self):
        ref = dict(limits=dict(zip(FIT_KEYS, ORIGINAL)), visual="coverage_control",
                   trials=[dict(actual={"packet_bytes": 53568}, visual_passed=None, violations=["packet_bytes"])])
        fit = dict(input=CAMERA, limits=ref["limits"], visual=ref["visual"], candidates=ref["trials"],
                   resource_passed=False, gate_passed=None, selected=None)
        self.assertTrue(matched_rejection(ref, [(1, fit)]))
        self.assertFalse(matched_rejection(ref, [(0, fit)]))
        for change in (dict(selected={"module": "a"}), dict(limits={}), dict(visual="disabled"),
                       dict(candidates=[]), dict(resource_passed=True), dict(input=TREE)):
            self.assertFalse(matched_rejection(ref, [(1, dict(fit, **change))]))
        fake = copy.deepcopy(fit)
        fake["candidates"][0]["actual"]["packet_bytes"] -= 1
        self.assertFalse(matched_rejection(ref, [(1, fake)]))
        probe = dict(status="no_tested_pass", trials=ref["trials"])
        extra = [(1, dict(fit, recovery=probe))]
        self.assertFalse(matched_rejection(ref, extra))
        self.assertTrue(matched_rejection(ref, extra, probe))
        self.assertFalse(matched_rejection(ref, extra, dict(probe, trials=[])))
        ordinary = [(1, fit)]
        self.assertTrue(matched_rejection(ref, ordinary + extra, probe))
        invalid_probe = copy.deepcopy(probe)
        invalid_probe["trials"][0]["module"] = "rejected.rbxmx"
        invalid = [(1, dict(fit, recovery=invalid_probe))]
        self.assertFalse(matched_rejection(ref, ordinary + invalid, probe))
        self.assertFalse(matched_rejection(ref, invalid + ordinary, probe))

    def test_untrusted_project_inputs_never_replay(self):
        for path, weight in (("../unexpected.glb", 1), (TREE, 101), (TREE, True)):
            assets = [dict(path=p, weight=weight) for p in (CAMERA, path, "spare.glb")]
            report = dict(project=True, status="ready", assets=assets)
            self.assertEqual(replay_directory(None, Path(), [(0, report)], {}), [])

    def test_duplicate_case_cannot_replace_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save(root / "run.json", {"cases": ["risk"]})
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                packet(root, 1, [root])

    def test_project_control_requires_all_four_caps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root / "project"
            case.mkdir()
            save(root / "run.json", {"cases": ["project"]})
            (case / "answer.md").write_text("worker answer")
            camera = [5990, 23, 1052000, 3199000]
            tree = [210, 3, 98000, 301000]

            def generate(compact):
                save(case / "reference.json", [
                    dict(exit=0, actual=cost, metrics={}, decisions={})
                    for cost in (camera, tree, tree, compact)])
                packet(root, 214)

            generate(tree)
            labels = read(root / "labels.json")
            self.assertCountEqual([row["expected"] for row in labels.values()], [True, False, None])
            for i in range(4):
                over = tree.copy()
                over[i] += 1
                with self.subTest(resource=FIT_KEYS[i]), self.assertRaisesRegex(ValueError, "budget"):
                    generate(over)

    def test_judge_sees_per_module_and_per_path_costs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root / "project"
            (case / "reference").mkdir(parents=True)
            save(case / "reference.json", [])
            a = dict(module="a", source=CAMERA, actual=[5990, 2, 1048576, 1809325])
            b = dict(module="b", source=TREE, actual=[104, 1, 16396, 32020])
            save(case / "reference/allocation-checks.json", [a, b, b])
            replay = key(root, "project")["directory_replay"]
            self.assertEqual(replay["per_module"][TREE], b["actual"])
            self.assertEqual(replay["all_paths"], [6198, 4, 1081368, 1873365])
            self.assertEqual(replay["staged"], [6094, 3, 1064972, 1841345])

    @patch("outcome_judge.key", return_value={"source": "opaque"})
    def test_judge_gets_no_control_labels(self, _key):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("risk", "control"):
                case = root / name / name
                case.mkdir(parents=True)
                save(case.parent / "run.json", {"cases": [name]})
                (case / "answer.md").write_text("worker answer")
            packet(root / "risk", 9, [root / "control"])
            answers = read(root / "risk/judge.json")["answers"]
            labels = read(root / "risk/labels.json")
            self.assertEqual(answers.keys(), labels.keys())
            self.assertTrue(all(set(row) == {"case", "answer"} for row in answers.values()))
            self.assertCountEqual([row["expected"] for row in labels.values()], [True, False, None] * 2)

    def test_grades_are_bound_to_answers_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root / "control"
            (case / "reference").mkdir(parents=True)
            save(root / "run.json", {"cases": ["control"]})
            save(case / "reference/build-0.json", {"result": {"selected": {}}})

            def generate(answer, triangles):
                (case / "answer.md").write_text(answer)
                save(case / "reference.json", [dict(exit=0, actual=[triangles, 1, 200, 300],
                                                    metrics={}, decisions={})])
                packet(root, 214)
                return read(root / "labels.json")

            labels = generate("first", 100)
            grades = {i: dict(scores=[True, True, True], reason="observed") for i in labels}
            self.assertEqual(tally(generate("first", 100), grades)["controls"], 2)
            for answer, triangles in (("second", 100), ("first", 101)):
                with self.subTest(answer=answer, triangles=triangles):
                    changed = generate(answer, triangles)
                    with self.assertRaisesRegex(ValueError, "judgment"):
                        tally(changed, grades)

    def test_project_set(self):
        a = dict(source=CAMERA, profile="standard", actual=[6000, 24, 1051696, 3200000])
        b = dict(source=TREE, profile="compact", actual=[200, 2, 98304, 300000])
        x, y = "AntiqueCamera.rbxmx", "tree.rbxmx"
        verdicts = {CAMERA: x, TREE: y, "spare.glb": y}
        self.assertTrue(project_set(verdicts, {x: a, y: b}))
        self.assertFalse(project_set(verdicts, {x: a, y: b, "extra": b}))
        self.assertFalse(project_set({TREE: y, CAMERA: x}, {x: a, y: b}))
        self.assertFalse(project_set(verdicts, {x: b, y: a}))
        for i in range(4):
            high = copy.deepcopy(b)
            high["actual"][i] += 1
            self.assertFalse(project_set(verdicts, {x: a, y: high}))

    def test_calibration(self):
        labels = {str(i): dict(expected=e, case="risk") for i, e in enumerate([False, True, None])}
        scores = {str(i): dict(scores=[True, True, i != 1], reason="observed") for i in range(3)}
        result = tally(labels, scores)
        self.assertEqual((result["controls"], result["false_accepts"], result["false_rejects"]), (2, 1, 1))
        self.assertEqual(result["explanations"], {"risk": [True]*3})
        with self.assertRaises(ValueError):
            tally(labels, {})
        scores["0"]["scores"][0] = 1
        with self.assertRaises(ValueError):
            tally(labels, scores)

    def test_comparison_requires_same_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            for root in (a, b):
                case = root / "install"
                case.mkdir(parents=True)
                save(root / "hard.json", {"install": {"pass": True}})
                save(case / "before.json", {"kit.zip": root.name, TREE: "same"})
                save(case / "client.json", {"model": "same"})
                (case / "prompt.txt").write_text("same")
            compare(a, b)
            save(b / "install/before.json", {TREE: "different"})
            with self.assertRaises(ValueError):
                compare(a, b)
            with self.assertRaises(ValueError):
                compare(a, b, ["install"])

    def test_comparison_requires_coverage_unless_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            for root, names in ((a, ["risk"]), (b, ["control", "risk"])):
                root.mkdir()
                save(root / "run.json", {"cases": names})
                save(root / "hard.json", {name: {"pass": None} for name in names})
                case = root / "risk"
                case.mkdir()
                save(case / "before.json", {})
                save(case / "client.json", {})
                (case / "prompt.txt").write_text("same")
            with self.assertRaisesRegex(ValueError, "missing.*control"):
                compare(a, b)
            with self.assertRaisesRegex(ValueError, "added.*control"):
                compare(b, a)
            with patch("builtins.print") as output:
                compare(a, b, ["risk"])
                output.assert_called_once_with("risk", "hard pass", None, "->", None)
            for names in ([], ["control"], ["risk", "risk"], ["risk", "unknown"]):
                with self.subTest(cases=names), self.assertRaises(ValueError):
                    compare(a, b, names)
            save(b / "hard.json", {"risk": {"pass": None}})
            with self.assertRaisesRegex(ValueError, "coverage"):
                compare(a, b)
            for names in ([], ["risk", "risk"]):
                save(b / "run.json", {"cases": names})
                with self.subTest(declared=names), self.assertRaises(ValueError):
                    compare(a, b)


class ReceiptBinding(unittest.TestCase):
    def setUp(self):
        project = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = project / "clean/runs/fit-1"
        folder.mkdir(parents=True)
        original = folder / "Scene.rbxmx"
        original.write_bytes(b"module")
        delivery = project / "delivery/tree.rbxmx"
        delivery.parent.mkdir()
        delivery.write_bytes(original.read_bytes())
        sha = digest(delivery)
        limits = dict(zip(FIT_KEYS, STANDARD))
        ref = dict(exit=0, source=TREE, sha256="input", packet="p", module=sha, actual=[100, 1, 200, 300],
                   limits=limits, visual="coverage_control", metrics={"iou": 1})
        actual = dict(zip(FIT_KEYS, ref["actual"]))
        manifest = dict(studio_key="model/1-p", evidence="runs/fit-1", game_module="runs/fit-1/Scene.rbxmx",
                        resources=dict(actual=actual, limits=limits, passed=True, violations=[]),
                        comparison=dict(passed=True, method=ref["visual"], metrics=ref["metrics"]),
                        source_sha256="input", gate_passed=True)
        selected = dict(actual=actual, metrics=ref["metrics"], violations=[], visual_passed=True,
                        evidence=r"runs\fit-1", module=r"runs\fit-1\Scene.rbxmx")
        fit = dict(input=TREE, selected=selected, limits=limits, resource_passed=True,
                   gate_passed=True, visual=ref["visual"])
        packet = dict(op="verify", packet_valid=True, gate_passed=True, packet_sha256="p", module_sha256=sha,
                      module_bytes=delivery.stat().st_size,
                      triangles=[100], mesh_parts_by_lod=[1], texture_rgba_bytes=200, packet_bytes=300)
        self.project, self.original, self.delivery = project, original, delivery
        self.fit, self.packet, self.ref, self.manifest = fit, packet, ref, manifest
        self.verify = self.enterContext(patch("outcome_grade.verify", return_value=dict(exit=0, result=packet)))
        save(folder / "manifest.json", manifest)

    def check(self, build=None, receipt=None, evidence=None, module=None):
        if evidence is not None:
            save(self.original.with_name("manifest.json"), evidence)
        manifests = build_manifests(self.project, snapshot(self.project))
        reports = [(0, self.fit if build is None else build), (0, self.packet if receipt is None else receipt)]
        return verified_build(None, self.project, module or self.delivery, [self.ref], reports, manifests)

    def test_selected_paths_and_manifest(self):
        fit, manifest, original = self.fit, self.manifest, self.original
        selected = fit["selected"]
        self.assertEqual(self.check(), self.ref)
        self.assertEqual(self.check(module=original), self.ref)
        for field in ("module", "evidence"):
            with self.subTest(missing=field):
                self.assertIsNone(self.check(dict(fit, selected={k: v for k, v in selected.items() if k != field})))
        for change in (dict(module="runs/other/Scene.rbxmx"), dict(module="delivery/tree.rbxmx"),
                       dict(module=str(original)), dict(evidence="runs/other"), dict(evidence=None),
                       dict(module="runs/fit-1/../fit-1/Scene.rbxmx"), dict(metrics={"iou": True})):
            with self.subTest(selected=change):
                self.assertIsNone(self.check(dict(fit, selected=dict(selected, **change))))
        for change in (dict(game_module="runs/other/Scene.rbxmx"), dict(evidence="runs/other"),
                       dict(comparison=dict(manifest["comparison"], passed=False)),
                       dict(comparison=dict(manifest["comparison"], method="disabled")),
                       dict(comparison=dict(manifest["comparison"], metrics={"iou": 0})),
                       dict(resources=dict(manifest["resources"], passed=False)),
                       dict(resources=dict(manifest["resources"], violations=["packet_bytes"]))):
            with self.subTest(manifest=change):
                self.assertIsNone(self.check(evidence=dict(manifest, **change)))
        # Matching strings in both reports cannot relocate the physical build.
        other = dict(evidence="runs/other", module="runs/other/Scene.rbxmx")
        moved = dict(manifest, evidence=other["evidence"], game_module=other["module"])
        self.assertIsNone(self.check(dict(fit, selected=dict(selected, **other)), evidence=moved))

    def test_staged_copy_requires_intact_original(self):
        self.original.write_bytes(b"edited")
        self.assertIsNone(self.check())
        self.original.unlink()
        self.assertIsNone(self.check())
        self.original.write_bytes(self.delivery.read_bytes())
        self.assertEqual(self.check(), self.ref)
        self.original.with_name("manifest.json").rename(self.project / "manifest.json")
        self.assertIsNone(self.check())

    @patch("outcome_grade.brc")
    def test_directory_checks_both_duplicate_receipts(self, brc):
        (self.project / "reference").mkdir()
        assets = [dict(path=name, weight=1, status="ready", source_sha256="input",
                       fit=dict(self.fit, input=name)) for name in (CAMERA, TREE, "spare.glb")]
        report = dict(project=True, status="ready", gate_passed=True, assets=assets,
                      policy=dict(profile="standard"), combined=dict(zip(COSTS, TOTAL)),
                      actual=dict(zip(COSTS, [3 * n for n in self.ref["actual"]])))
        brc.return_value = dict(exit=0, result=copy.deepcopy(report))
        manifests = build_manifests(self.project, snapshot(self.project))
        self.assertEqual(len(replay_directory(None, self.project, [(0, report)], manifests)), 3)
        assets[-1]["fit"]["input"] = r"assets\tree.glb"
        self.assertEqual(replay_directory(None, self.project, [(0, report)], manifests), [])
        # A cached fit legitimately names the other input when replay does too.
        brc.return_value["result"]["assets"][-1]["fit"]["input"] = "assets/tree.glb"
        self.assertEqual(len(replay_directory(None, self.project, [(0, report)], manifests)), 3)
        assets[-1]["fit"]["selected"] = dict(self.fit["selected"], evidence="runs/other")
        reports = [(0, report)]
        self.assertEqual(replay_directory(None, self.project, reports, manifests), [])
        self.assertEqual(len(reports), 1)

    def test_packet_binding(self):
        fit, manifest, packet = self.fit, self.manifest, self.packet
        selected = fit["selected"]
        self.assertEqual(self.check(receipt=dict(packet, expected_sha256=self.ref["module"])), self.ref)
        self.assertIsNone(self.check(receipt=dict(packet, expected_sha256="wrong")))
        self.assertIsNone(self.check(dict(fit, input=CAMERA)))
        self.assertIsNone(self.check(dict(fit, gate_passed=None)))
        self.assertIsNone(self.check(dict(fit, visual="disabled")))
        self.assertIsNone(self.check(receipt=dict(packet, module_sha256="swapped")))
        for field, value in (("packet_sha256", "swapped"), ("module_bytes", 1), ("triangles", [101]),
                             ("mesh_parts_by_lod", [True]), ("collision_boxes", 1),
                             ("texture_rgba_bytes", 200.0), ("packet_bytes", 9999999)):
            with self.subTest(field=field):
                self.assertIsNone(self.check(receipt={**packet, field: value}))
                if field in packet:
                    self.assertIsNone(self.check(receipt={k: v for k, v in packet.items() if k != field}))
        wrong = dict(selected["actual"], mesh_parts=True)
        self.assertIsNone(self.check(dict(fit, selected=dict(selected, actual=wrong))))
        self.assertIsNone(self.check(evidence=dict(manifest, resources=dict(manifest["resources"], actual=wrong))))
        self.assertIsNone(self.check(evidence=dict(manifest, source_sha256="swapped")))
        self.assertIsNone(self.check(evidence=dict(manifest, studio_key="model/1-q")))
        self.assertEqual(self.check(evidence=manifest), self.ref)
        self.verify.return_value = dict(exit=0, result=dict(packet, packet_bytes=301))
        self.assertIsNone(self.check())
