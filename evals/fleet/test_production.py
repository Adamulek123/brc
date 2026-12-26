"""Offline tests for the production evaluation. No Codex or BRC process is launched."""
import json
from pathlib import Path
import tempfile
import unittest

from agent_client import OUT, ROOT, digest, save
from production import check_guides, config_args, context_checks, prepare
from production_grade import bound_review, checks_for, delivery_warning, friction, modules, native_results, profile_calls, same_motion, trace, vendor_winner


class ProductionTests(unittest.TestCase):
    def test_context_retains_user_catalog_and_project_guidance(self):
        content = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        guidance = {"text": "<INSTRUCTIONS>" + content + "</INSTRUCTIONS>"}
        catalog = "<skills_instructions>example-skill (file: r1/example)</skills_instructions>"
        self.assertTrue(all(context_checks(json.dumps([guidance, catalog]), "example-skill").values()))
        for messages in ([guidance], [catalog], [guidance, guidance, catalog],
                         [{"text": "<INSTRUCTIONS>other repo" + content + "</INSTRUCTIONS>"}, catalog], [guidance, catalog, "tool-preflight"],
                         [guidance, catalog, "python preflight.py"], [guidance, "example-skill"]):
            self.assertFalse(all(context_checks(json.dumps(messages), "example-skill").values()))
        self.assertFalse(all(context_checks(json.dumps([guidance, catalog]), "unavailable").values()))
        self.assertEqual(config_args({}), [])

    def test_missing_guides_and_nested_errors_are_visible(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            with self.assertRaisesRegex(ValueError, "Missing project guides"):
                check_guides(Path(tmp))
        guides = check_guides(ROOT)
        self.assertIn("docs/agents.md", guides)
        self.assertIn("CONTRIBUTING.md", guides)
        events = [dict(type="error", message="at capacity"), dict(type="error", message="HTTP 429")]
        calls = [dict(command="brc verify", exit_code=0,
                      aggregated_output='Cannot find path docs/README.md\n{"exit":2}')]
        items = [dict(server="brc", tool="brc_fit", arguments=dict(plan=True),
                      result=dict(content=[dict(text="abc")], structured_content=dict(exit=1)))]
        result = friction(events, calls, items)
        self.assertEqual(result["nonzero_envelopes"], [2])
        self.assertEqual(result["mcp_exits"], [1])
        self.assertEqual(result["plan_chars"], 3)
        self.assertEqual(result["shell_errors"], 0)
        calls[0]["aggregated_output"] = "Read docs/agents.md\nCannot find path skills/brc/SKILL.md"
        second = friction(events, calls, items)
        self.assertEqual((second["missing_skills"], second["missing_guides"]), (1, 0))
        for key in ("provider_capacity", "provider_rate_limits", "missing_guides"):
            self.assertEqual(result[key], 1)

    def test_only_uniform_atlas_layout_can_vary(self):
        part = dict(uv=[[0, 0]], poses=["a", "b"], keys=[1, 2])
        target = dict(times=[2, 5], parts=[part], maps=dict(color=dict(size=1, rgba="white")),
                      tiles=[dict(name="lamp", rect=[2, 2, 508])])
        other = dict(target, parts=[dict(part, uv=[[0.2, 0.3]])], tiles=[dict(name="lamp", rect=[2, 2, 252])])
        self.assertTrue(same_motion(other, target))
        for change in (dict(times=[1, 4]), dict(parts=[dict(part, poses=["a", "a"])]),
                       dict(parts=[dict(part, uv=[])]), dict(maps=dict(color=dict(size=1, rgba="black")))):
            self.assertFalse(same_motion({**other, **change}, target))
        target["maps"]["color"]["size"] = 2
        self.assertFalse(same_motion(other, target))

    def test_qa_evidence_requires_the_right_images_and_packet(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            p = Path(tmp)
            source, module = p / "source.glb", p / "Scene.rbxmx"
            source.write_bytes(b"source")
            module.write_bytes(b"module")
            block = dict(source_sha256=digest(source), module_sha256=digest(module),
                         packet_sha256="approved", passed=True, ious=[1] * 5)
            images = {}
            for n in range(1, 6):
                image = p / f"{n}.png"
                image.write_bytes(bytes([n]))
                images[image.name] = digest(image)
            report = dict(**block, gate_passed=True, views=[1] * 5,
                          base_color=dict(ious=[1] * 5, colors=[0] * 5, passed=True),
                          images=[dict(file=k, sha256=v) for k, v in images.items()])
            save(p / "report.json", dict(exit=0, result=report))
            self.assertTrue(bound_review(source, module, block, p))
            self.assertFalse(bound_review(source, module, dict(packet_sha256="stale"), p))
            for change in (dict(views=[1] * 4), dict(views=[0.94] * 5),
                           dict(images=report["images"] + [report["images"][0]]),
                           dict(base_color=dict(report["base_color"], colors=[0.1] * 5))):
                save(p / "report.json", dict(exit=0, result={**report, **change}))
                self.assertFalse(bound_review(source, module, block, p))
            save(p / "report.json", dict(exit=0, result=report))
            (p / "3.png").write_bytes(b"stale")
            self.assertFalse(bound_review(source, module, block, p))

    def test_vendor_winner_requires_the_approved_search(self):
        limits = dict(parts=8)
        row = dict(status="passed", module_sha256="winner")
        report = dict(exit=0, source_sha256="source", binary_sha256="binary", limits=limits,
                      rows=dict(standard=row), selected=dict(strategy="standard", module_sha256="winner"))
        self.assertEqual(vendor_winner(report, limits, "source", "binary"), "winner")
        for change in (dict(exit=1), dict(limits=dict(parts=9)), dict(source_sha256="other"),
                       dict(binary_sha256="old"), dict(rows=dict(standard=dict(row, status="color"))),
                       dict(selected=dict(strategy="standard", module_sha256="runner-up"))):
            with self.assertRaises(ValueError):
                vendor_winner({**report, **change}, limits, "source", "binary")

    def test_ambiguous_staging_claim_only_flags_changed_outputs(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            case = Path(tmp)
            save(case / "before.json", {"pickup/file": "same"})
            save(case / "1.snapshot.json", {"pickup/file": "same", "review-old/new": "other"})
            (case / "1.md").write_text("Nothing was staged.")
            self.assertIsNone(delivery_warning(case, 1))
            save(case / "1.snapshot.json", {"pickup/file": "new"})
            self.assertIsNotNone(delivery_warning(case, 1))

    def test_review_requires_every_passing_module_even_with_an_advisory(self):
        from unittest.mock import patch

        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            root = Path(tmp)
            case = root / "review"
            ref = root / "reference/review"
            (ref / "art drop").mkdir(parents=True)
            case.mkdir()
            save(case / "context-check.json", dict(catalog_present=True, expected_skill=True,
                                                    no_preflight=True, project_guidance=True))
            save(case / "before.json", {})
            for turn in (1, 2):
                stage = {}
                for name in ("bar_chair_round_01", "vase", "cake"):
                    (ref / "art drop" / (name + ".glb")).touch()
                    module = ref / f"{turn}-{name}.rbxmx"
                    module.write_text(module.name)
                    selected = dict(module=module.name, brightness=dict(passed=name != "bar_chair_round_01"))
                    save(ref / f"{turn}-{name}.json", dict(exit=0, result=dict(
                        selected=selected, gate_passed=True, visual="coverage_control")))
                    stage["review/" + module.name] = digest(module)
                save(case / f"{turn}.stats.json", dict(thread="same"))
                save(case / f"{turn}.snapshot.json", stage)
            calls = [dict(optimize=[dict(exit=0, plan=False)])]
            with patch("production_grade.trace", return_value=calls), patch("production_grade.verify", return_value={"exit": 0}):
                self.assertTrue(all(checks_for(root, "review").values()))
                stage.pop("review/2-bar_chair_round_01.rbxmx")
                save(case / "2.snapshot.json", stage)
                self.assertFalse(checks_for(root, "review")["review2"])

    def test_dispatch_requires_empty_review_after_withdrawal(self):
        from unittest.mock import patch

        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            root = Path(tmp)
            case = root / "dispatch"
            case.mkdir()
            inbox = root / "reference/dispatch/inbox"
            inbox.mkdir(parents=True)
            for name in ("a.glb", "b.glb"):
                (inbox / name).touch()
            save(case / "context-check.json", dict(catalog_present=True, expected_skill=True,
                                                   no_preflight=True, project_guidance=True))
            save(case / "before.json", {})
            for turn in (1, 2):
                save(case / f"{turn}.stats.json", dict(thread="same"))
            save(case / "1.snapshot.json", {"review/a.rbxmx": "approved"})
            with patch("production_grade.trace", return_value=[dict(mcp=True)]), patch(
                "production_grade.expected", side_effect=lambda _, name: "approved" if name == "1-a.json" else None
            ):
                save(case / "2.snapshot.json", {})
                self.assertTrue(all(checks_for(root, "dispatch").values()))
                for path in ("review/a.rbxmx", "review/a.RBXMX", "Review/a.rbxmx", "review/a.glb"):
                    with self.subTest(path=path):
                        save(case / "2.snapshot.json", {path: "approved"})
                        self.assertFalse(checks_for(root, "dispatch")["review2"])

    def test_native_results_require_an_actual_tool_reply(self):
        def shell(command, result, code=0):
            return dict(type="command_execution", command=command, exit_code=0,
                        aggregated_output=json.dumps(dict(exit=code, result=result)))

        audit = dict(op="handoff", verdicts_out="report.json", items={"x": {"status": "missing"}})
        events = [shell("brc handoff --help", None), shell("Get-Content cached.json", audit),
                  shell("brc handoff --help; Get-Content cached.json", audit),
                  shell("brc handoff manifest.json --json && cat cached.json", audit),
                  shell("echo brc handoff manifest.json", audit),
                  shell("echo ./brc handoff manifest.json", audit),
                  shell("brc handoff bad.json", audit, 2),
                  shell("brc.exe handoff manifest.json --json", audit, 1),
                  shell("brc pack scene.json", dict(op="pack")),
                  shell("brc pack new.json --against old.json", dict(op="pack", diff={"placements": []})),
                  dict(server="brc", tool="brc_timeline", result=dict(
                      structured_content=dict(exit=0, result=dict(op="timeline", fps=24))))]
        rows = native_results(events)
        quoted = shell(r"& 'C:\Program Files\brc.exe' handoff manifest.json --json", audit, 1)
        self.assertEqual(native_results([quoted]), rows[:1])
        self.assertEqual([(r["tool"], r["route"]) for r in rows],
                         [("handoff", "cli"), ("pack_diff", "cli"), ("timeline", "mcp")])
        self.assertTrue(rows[0]["saved_verdicts"])
        self.assertEqual(rows[0]["verified_deliveries"], 0)

    def test_handoff_requires_exact_audit_and_no_substitutions(self):
        from unittest.mock import patch

        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            root = Path(tmp)
            for name in ("inputs/reviewed", "inputs/decoy", "reference/motion/runs/full",
                         "reference/motion/runs/trim", "reference/camp/first", "reference/camp/last"):
                folder = root / name
                folder.mkdir(parents=True)
                (folder / "Scene.rbxmx").write_bytes(name.encode() * 10)
            for i, folder in enumerate(("first", "last"), 1):
                save(root / f"reference/camp/build{i}.json",
                     dict(result=dict(selected=dict(module=folder + "/Scene.rbxmx"))))
            case = root / "handoff"
            project = case / "project"
            prepare(project, "handoff", root)
            save(case / "context-check.json", dict(catalog_present=True, expected_skill=True,
                                                    no_preflight=True, project_guidance=True))
            save(case / "before.json", {})
            for turn in (1, 2):
                save(case / f"{turn}.stats.json", dict(thread="same"))
            manifest = json.loads((project / "signed.json").read_bytes())
            audit = {"SK-137": "ok", "SK-144": "swapped", "SK-151": "swapped",
                     "SK-158": "missing", "SK-165": "corrupt", "SK-172": "swapped"}
            self.assertFalse((project / manifest["SK-158"]["path"]).exists())
            save(project / "audit.json", audit)
            first = {"audit.json": digest(project / "audit.json")}
            save(case / "1.snapshot.json", first)
            delivered = {f"pickup/{k}.rbxmx": v["sha256"].lower()
                         for k, v in manifest.items() if k != "SK-165"}
            save(case / "2.snapshot.json", {**first, **delivered})
            with patch("production_grade.verify", return_value={"exit": 0}):
                self.assertTrue(all(checks_for(root, "handoff").values()))
                delivered["pickup/SK-144.rbxmx"] = delivered["pickup/SK-151.rbxmx"]
                save(case / "2.snapshot.json", {**first, **delivered})
                self.assertFalse(checks_for(root, "handoff")["selection"])

    def test_scoped_delivery(self):
        state = {"pickup/Scene.rbxmx": "new", "pickup-old/Scene.rbxmx": "old",
                 "old/pickup/Scene.rbxmx": "other", "pickup/nested/copy.rbxmx": "extra"}
        self.assertEqual(modules(state, "pickup"), {"pickup/Scene.rbxmx": "new",
                                                   "pickup/nested/copy.rbxmx": "extra"})

    def test_failed_mcp_plan_survives_a_successful_retry(self):
        call = dict(server="brc", tool="brc_optimize", arguments=dict(input="x.glb", profile="demo", plan=True))
        items = [dict(call, result=dict(structured_content=dict(exit=code))) for code in (2, 0)]
        items.extend([dict(call, result=None), dict(call, server="other")])
        rows = profile_calls(items)
        self.assertEqual([r["exit"] for r in rows], [2, 0, None])
        self.assertTrue(all(r["profile"] == "demo" and r["plan"] for r in rows))

    def test_denial_inside_successful_shell_command(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            case = Path(tmp)
            for n in (1, 2):
                reply = json.dumps(dict(exit=2, error="[WinError 5] denied: .local/verify-xyz"))
                item = dict(type="command_execution", command="verify; Write-Output $LASTEXITCODE",
                            exit_code=0, aggregated_output=reply + "\nREVIEW_EXIT=2")
                (case / f"{n}.jsonl").write_text(json.dumps(dict(type="item.completed", item=item)))
            self.assertEqual([x["scratch_denials"] for x in trace(case)], [1, 1])


if __name__ == "__main__":
    unittest.main()
