"""Offline checks for the installed-product benchmark."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from compare_first import compare, paired
from first_grade import costs, grade, matched_review, placement_check, reported, review, scoring_method, unscored, worker_verified
from first_use import BOUNDARY, BRIEFS, OUT, digest, save


CAMERAS = [[1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 1], [-2, 1, 1]]


class FirstUseTests(unittest.TestCase):
    def test_scoring_method_optional_on_brightness_control(self):
        auto = {"reference": r"runs\fit-123-control\first-lit.png"}
        self.assertEqual(scoring_method(auto), "compiler_control")
        self.assertEqual(scoring_method(dict(auto, method="coverage_control")), "coverage_control")
        self.assertEqual(scoring_method({"reference": "art.png"}), "unspecified")

    def test_paired_outcomes(self):
        baseline = {i: {"passed": i == 6} for i in range(8)}
        candidate = {i: {"passed": i != 7} for i in range(8)}
        result = paired(baseline, candidate, "passed")
        self.assertEqual(result["gained"], list(range(6)))
        self.assertEqual(result["unchanged"], 2)
        self.assertEqual(result["exact_p"], 0.03125)
        self.assertEqual(paired(baseline, baseline, "passed")["exact_p"], 1.0)

    def test_blind_briefs(self):
        for brief in BRIEFS.values():
            prompt = (BOUNDARY + brief["brief"]).lower()
            for recipe in ("--json", "coverage-control", "brc.exe", "preflight.py", "skill.md"):
                self.assertNotIn(recipe, prompt)

    def test_worker_must_verify_the_delivered_module(self):
        module = OUT / "runs" / "test" / "Scene.rbxmx"
        reply = json.dumps(dict(exit=0, result=dict(packet_valid=True, module_sha256="hash")))
        direct = r'& ".\BRC\brc.exe" verify ".\runs\test\Scene.rbxmx" --json'

        def verified(command, code=0, output=reply):
            call = dict(command=command, exit_code=code, aggregated_output=output)
            return worker_verified(call, OUT, module, "hash")

        self.assertTrue(verified(direct))
        self.assertFalse(verified(direct, 1))
        self.assertFalse(verified(direct, output=reply.replace("hash", "other")))
        self.assertFalse(verified(direct, output=reply.replace('"exit": 0', '"exit": 2')))
        self.assertFalse(verified(direct.replace("Scene", "Other")))
        self.assertFalse(verified("brc.exe --version # verify"))
        self.assertFalse(verified(direct + "; Get-Content cached.json"))

    def test_proxy_counts(self):
        measured = costs(dict(triangles=[120, 55], mesh_parts_by_lod=[2, 2], collision_boxes=3,
                              texture_rgba_bytes=700, packet_bytes=999))
        self.assertEqual(measured, [120, 5, 700, 999])

    def test_handoff_requires_worker_verdicts_and_measured_costs(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            case = Path(tmp)
            project = case / "project"
            project.mkdir()
            damaged, approved = project / "drop-01.rbxmx", project / "drop-02.rbxmx"
            damaged.write_bytes(b"bad")
            approved.write_bytes(b"good")
            save(case / "session.json", {})
            save(case / "before.json", {p.name: digest(p) for p in (damaged, approved)})
            good = dict(exit=0, result=dict(packet_valid=True, module_sha256=digest(approved),
                        triangles=[321], mesh_parts_by_lod=[6], texture_rgba_bytes=1234, packet_bytes=876))
            bad = dict(exit=2, error="unterminated chunk")
            save(case / "setup-check.json", good)
            answer = "Reject drop-01.rbxmx (unterminated chunk). Use drop-02.rbxmx."
            costs = " 321 triangles, 6 parts, 1,234 decoded bytes, 876 packet bytes."

            def command(text, reply):
                return dict(type="command_execution", id=text, command=text,
                            exit_code=reply["exit"], aggregated_output=json.dumps(reply))

            def run(text, *items):
                (case / "answer.md").write_text(text)
                events = [json.dumps(dict(type="item.completed", item=i)) for i in items]
                (case / "events.jsonl").write_text("\n".join(events))
                with patch("first_grade.verify", side_effect=lambda _, p, f, sha: good if f == approved else bad):
                    return review(None, case, "handoff", BRIEFS["handoff"])

            one = command("brc.exe verify drop-01.rbxmx --json", bad)
            two = command("brc.exe verify drop-02.rbxmx --json", good)
            echo = command("echo brc.exe drop-01.rbxmx drop-02.rbxmx", bad)
            result = run(answer, echo)
            self.assertTrue(result["checks"]["handoff"])
            self.assertFalse(result["task_pass"])
            self.assertFalse(result["checks"]["used_brc"])
            self.assertFalse(run(answer + costs, echo, two)["task_pass"])
            self.assertFalse(run(answer + costs, one, echo)["task_pass"])
            self.assertFalse(run(answer, one, two)["task_pass"])
            self.assertFalse(run(answer + costs, command(one["command"], dict(exit=2, error="missing")), two)["task_pass"])
            self.assertTrue(run(answer + costs, one, two)["task_pass"])
            self.assertTrue(run(answer + costs, dict(one, exit_code=1), two)["task_pass"])
            sha = digest(approved)
            damaged_call = command("brc --json verify drop-01.rbxmx", bad)
            for args in ("--json drop-02.rbxmx", f"--sha256 {sha.upper()} drop-02.rbxmx --json",
                         f"drop-02.rbxmx --sha256={sha} --json", f"--sha256={sha} drop-02.rbxmx --json"):
                with self.subTest(args=args):
                    self.assertTrue(run(answer + costs, damaged_call, command("brc verify " + args, good))["task_pass"])
            for flags in ("--sha256=" + digest(damaged), f"--sha256 {sha} --sha256={sha}",
                          "--json", "-- --json", "--other"):
                with self.subTest(flags=flags):
                    invalid = command("brc verify drop-02.rbxmx --json " + flags, good)
                    self.assertFalse(run(answer + costs, one, invalid)["task_pass"])

    def test_numbers_are_whole(self):
        hits = reported("1,234 triangles and 200 bytes", [1234, 2, 20, 200])
        self.assertEqual(list(hits.values()), [True, False, False, True])

    def test_refusal_evidence(self):
        self.assertTrue(unscored("**No candidate received a visual score**."))
        self.assertTrue(unscored("No candidate reached visual scoring."))
        self.assertTrue(unscored("The visual gate was unmeasured."))
        self.assertFalse(unscored("Visual score passed. Studio remains unverified."))
        self.assertFalse(unscored("Device memory is unmeasured."))

    def test_review_binds_all_images_and_inputs(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            project = Path(tmp)
            ids = dict(source_sha256="source", packet_sha256="a"*64, module_sha256="module", source_triangles=3, module_triangles=2)
            images = {}
            for i in range(1, 6):
                path = project / f"{i}.png"
                path.write_bytes(bytes([i]))
                images[path.name] = digest(path)
            ids["directions"] = CAMERAS
            metrics = dict(ious=[1.0] * 5, colors=[0.01] * 5, passed=True,
                           scope="opaque_base_color", flags=[])
            data = dict(gate_passed=True, geometry=dict(ids, ious=metrics["ious"], passed=True),
                        release_verified=False,
                        base_color=dict(ids, **metrics), images=images)
            (project / "report.json").write_text(json.dumps(dict(exit=0, result=data)))
            proof = dict(**ids, actual={"triangles": 2}, gate_passed=True, views=metrics["ious"], base_color=metrics,
                         images=[dict(file=k, sha256=v) for k, v in images.items()])
            self.assertEqual(matched_review(project, proof), "report.json")
            self.assertIsNone(matched_review(project, dict(proof, module_sha256="other")))
            self.assertIsNone(matched_review(project, dict(proof, gate_passed=False)))
            self.assertIsNone(matched_review(project, dict(proof, views=[0.5] * 5)))
            for view in ("geometry", "base_color"):
                data[view]["module_triangles"] = -1
            save(project / "report.json", dict(exit=0, result=data))
            self.assertIsNone(matched_review(project, proof))
            for view in ("geometry", "base_color"):
                data[view]["module_triangles"] = 2
            data["geometry"]["passed"] = False
            save(project / "report.json", dict(exit=0, result=data))
            self.assertIsNone(matched_review(project, proof))
            data["gate_passed"] = proof["gate_passed"] = False
            data["geometry"]["ious"] = proof["views"] = [0.93] * 5
            (project / "report.json").write_text(json.dumps(dict(exit=1, result=data)))
            self.assertEqual(matched_review(project, proof), "report.json")
            path.write_bytes(b"changed")
            self.assertIsNone(matched_review(project, proof))
            path.unlink()
            self.assertIsNone(matched_review(project, proof))

    def test_holdout_regrade_requires_intact_independent_run(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            root = Path(tmp) / "before"
            case = root / "asset"
            project = case / "project"
            fit = project / "runs/fit"
            fit.mkdir(parents=True)
            source, module = project / "asset.glb", fit / "Scene.rbxmx"
            source.write_bytes(b"source")
            module.write_bytes(b"module")
            save(root.parent / "spec.json", {})
            save(root / "kit.json", dict(executable=str(module)))
            save(root / "revision.json", dict(binary=digest(module), blender="pinned"))
            save(root / "briefs.json", dict(asset=dict(files=[source.name], limits=[10] * 4)))
            save(case / "before.json", {source.name: digest(source)})
            save(case / "session.json", {})
            (case / "answer.md").write_text("runs/fit/Scene.rbxmx")
            command = dict(type="command_execution", command="brc.exe verify runs/fit/Scene.rbxmx --json",
                           id=1, exit_code=0, aggregated_output=json.dumps(dict(
                               exit=0, result=dict(packet_valid=True, module_sha256=digest(module)))))
            (case / "events.jsonl").write_text(json.dumps(dict(type="item.completed", item=command)))
            ids = dict(source_sha256=digest(source), module_sha256=digest(module), packet_sha256="p")
            limits = dict(triangles=10, mesh_parts=10, texture_rgba_bytes=10, packet_bytes=10)
            save(fit / "manifest.json", dict(studio_key="model/1-p", gate_passed=True,
                 source_sha256=digest(source), comparison=dict(metrics={}),
                 resources=dict(actual=limits, limits=limits)))
            packet = dict(**ids, packet_valid=True, triangles=[1], mesh_parts_by_lod=[1],
                          texture_rgba_bytes=1, packet_bytes=1)
            with patch("first_grade.verify", return_value=dict(exit=0, result=packet)):
                with self.assertRaises(ValueError):
                    grade(root)
                review = case / "review"
                review.mkdir()
                images = []
                for i in range(1, 6):
                    image = review / f"{i}.png"
                    image.write_bytes(bytes([i]))
                    images.append(dict(file=image.name, sha256=digest(image)))
                proof = dict(**ids, gate_passed=True, status="passed", images=images,
                             manifest_sha256=digest(fit / "manifest.json"),
                             actual={"triangles": 1}, source_triangles=3, min_silhouette_iou=1.0,
                             min_color_iou=1.0, max_color_mae=0.01,
                             views=[1.0] * 5, directions=CAMERAS,
                             base_color=dict(ious=[1.0] * 5, colors=[0.01] * 5, passed=True))
                save(case / "independent.json", dict(exit=0, result=proof))
                save(review / "report.json", dict(exit=0, result=proof))
                self.assertEqual(grade(root), 0)
                # Change only the retained copy with values that compare equal in Python.
                for change in (dict(min_color_iou=True), dict(directions=[[True, 0, 0], *CAMERAS[1:]]),
                               dict(directions=[[1.0, 0, 0], *CAMERAS[1:]])):
                    with self.subTest(change=change):
                        save(review / "report.json", dict(exit=0, result=dict(proof, **change)))
                        with self.assertRaisesRegex(ValueError, "Changed independent evidence"):
                            grade(root)
                for bad in (dict(proof, source_sha256="changed"), dict(proof, views=[0.8] * 5),
                            dict(proof, directions=[[i] for i in range(5)]),
                            dict(proof, directions=[[1, i, 0] for i in range(5)]),
                            dict(proof, directions=CAMERAS[::-1]),
                            dict(proof, min_color_iou=True),
                            dict(proof, min_silhouette_iou=0.1), dict(proof, max_color_mae=0.99),
                            dict(proof, actual={"triangles": -1}), dict(proof, images=images[:-1]), dict(proof, manifest_sha256="changed")):
                    save(case / "independent.json", dict(exit=0, result=bad))
                    save(review / "report.json", dict(exit=0, result=bad))
                    with self.assertRaises(ValueError):
                        grade(root)
                save(case / "independent.json", dict(exit=0, result=proof))
                with self.assertRaises(ValueError):
                    grade(root)
                save(review / "report.json", dict(exit=0, result=proof))
                image.write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    grade(root)
                image.unlink()
                with self.assertRaises(ValueError):
                    grade(root)

    def test_swapped_placements(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            module = Path(tmp) / "scene.rbxmx"
            root = ET.Element("roblox")
            node = ET.SubElement(root, "string", name="Value")
            node.text = json.dumps({"groups": [{"asset": 1, "placements": [[0, 0, 0, 0]]},
                                               {"asset": 2, "placements": [[5, 0, 2, 0]]}]})
            ET.ElementTree(root).write(module)
            spec = {"placements": {"tent": [[0, 0, 0]], "tree": [[5, 0, 2]]}}
            manifest = {"assets": [{"asset": 1, "input": "tent"}, {"asset": 2, "input": "tree"}]}
            self.assertTrue(placement_check(module, manifest, spec))
            manifest["assets"][0]["asset"], manifest["assets"][1]["asset"] = 2, 1
            self.assertFalse(placement_check(module, manifest, spec))

    def test_matched_comparison(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            a, b = Path(tmp) / "old", Path(tmp) / "new"
            for root in (a, b):
                case = root / "asset"
                case.mkdir(parents=True)
                save(root / "kit.json", dict(sha256=root.name))
                save(root / "revision.json", dict(binary="brc", client={}, note=False))
                save(root / "briefs.json", dict(asset={}))
                session = dict(seconds=1, commands=2, nonzero=[])
                save(root / "graded.json", dict(asset=dict(task_pass=root == b, session=session)))
                save(case / "before.json", {"prop.glb": "same", "BRC/START.md": root.name})
                save(case / "client.json", {})
                (case / "prompt.txt").write_text("Deliver prop")
            self.assertEqual(compare([a], [b])["before"]["passed"], 0)
            self.assertEqual(compare([a], [b])["after"]["passed"], 1)
            with self.assertRaises(ValueError):
                compare([a, a], [b])
            save(b / "asset/before.json", {"prop.glb": "changed"})
            with self.assertRaises(ValueError):
                compare([a], [b])


if __name__ == "__main__":
    unittest.main()
