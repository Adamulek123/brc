"""Offline tests for the production evaluation. No Codex or BRC process is launched."""
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import sys
import uuid
from pathlib import Path, PureWindowsPath
import tempfile
import unittest

from execution import session_timings, shell_timings
from worker_slots import worker_slot
from agent_client import OUT, ROOT, digest, save
from production import check_guides, config_args, context_checks, prepare
from production_grade import bound_review, checks_for, delivery_warning, friction, modules, native_results, profile_calls, same_motion, trace, vendor_winner


def log_items(case, turn, *items):
    events = [json.dumps(dict(type="item.completed", item=i)) for i in items]
    (case / f"{turn}.jsonl").write_text("\n".join(events), encoding="utf-8")


def optimize(path, profile):
    return dict(type="mcp_tool_call", server="brc", tool="brc_optimize", status="completed",
                arguments=dict(input=path, profile=profile),
                result=dict(structured_content=dict(exit=0, result=dict(gate_passed=True))))


class ProductionTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "live eval uses Windows named mutexes")
    def test_worker_limit_spans_processes_and_recovers_after_exit(self):
        pool = f"brc-test-{uuid.uuid4()}"
        script = """from worker_slots import worker_slot
import sys
with worker_slot(pool=sys.argv[1]) as slot:
    print(slot, flush=True)
    sys.stdin.readline()
"""
        with subprocess.Popen([sys.executable, "-B", "-c", script, pool],
                              cwd=Path(__file__).parent, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), "0")
                with ThreadPoolExecutor(1) as waiter, worker_slot(pool=pool) as second:
                    self.assertEqual(second, 1)

                    def acquire(stress):
                        with worker_slot(stress, pool=pool) as slot:
                            return slot

                    # A stress worker may use the third slot. A normal one must wait.
                    self.assertEqual(waiter.submit(acquire, True).result(timeout=5), 2)
                    queued = waiter.submit(acquire, False)
                    with self.assertRaises(TimeoutError):
                        queued.result(timeout=0.2)
                    child.kill()
                    child.wait(timeout=5)
                    self.assertEqual(queued.result(timeout=5), 0)
            finally:
                if child.poll() is None:
                    child.kill()

    def test_shell_waits_are_separate_from_retries_and_short_yields(self):
        def event(second, kind, **kw):
            return dict(timestamp=f"2026-01-01T00:00:{second:02d}Z",
                        type="event_msg" if kind.startswith("task_") else "response_item",
                        payload=dict(type=kind, **kw))

        def launch(second, key, code):
            return event(second, "custom_tool_call", call_id=key, name="exec", input=code)

        def reply(second, key):
            return event(second, "custom_tool_call_output", call_id=key,
                         output="Script running with cell ID 1")

        events = [event(0, "task_started"), launch(2, "one", "await tools.exec_command({})"),
                  launch(3, "two", "await tools.exec_command({})"), reply(5, "two"),
                  launch(6, "three", "await tools.mcp__brc__brc_timeline({})"),
                  reply(33, "one"), reply(37, "three"), event(38, "task_complete"),
                  event(40, "task_started"), launch(41, "four", "await tools.exec_command({})"),
                  event(44, "task_complete")]
        first, incomplete = shell_timings(events)
        self.assertEqual(first, dict(shell_cells=2, shell_waits=1, first_tool_seconds=2, operations=[]))
        self.assertIsNone(incomplete)
        self.assertEqual(shell_timings(events[:-1]), [first, None])
        missing = [event(0, "task_started"), launch(1, "incomplete", "await tools.exec_command({})"),
                   event(2, "custom_tool_call_output", call_id="incomplete"), event(3, "task_complete")]
        later = [event(4, "task_started"), launch(5, "later", "await tools.exec_command({})"),
                 reply(37, "later"), event(38, "task_complete")]
        unknown, measured = shell_timings(missing + later)
        self.assertIsNone(unknown)
        self.assertEqual(measured["shell_waits"], 1)
        denied = friction([], [{"command": "build", "aggregated_output": "Access is denied. (os error 5)"}], [])
        self.assertEqual((denied["shell_denials"], denied["provider_capacity"]), (1, 0))

    def test_operation_timeline_keeps_only_shell_and_brc_timing(self):
        def completed(kind, **fields):
            return dict(type="event_msg", payload=dict(
                type="item_completed", started_at_ms=101, completed_at_ms=505,
                item=dict(type=kind, **fields)))

        records = [dict(type="event_msg", payload=dict(type="task_started"), timestamp="2026-01-01T00:00:00Z"),
                   completed("CommandExecution", command="private", aggregated_output="private"),
                   completed("McpToolCall", server="other"),
                   completed("McpToolCall", server="brc", arguments={"path": "private"}),
                   dict(type="event_msg", payload=dict(type="task_complete"))]
        self.assertEqual(shell_timings(records)[0]["operations"], [
            dict(kind="shell", start_ms=101, end_ms=505, has_output=True),
            dict(kind="brc_mcp", start_ms=101, end_ms=505, has_output=False)])

    def test_unusable_trace_metadata_preserves_other_evidence(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            case = Path(tmp) / "qa"
            case.mkdir()
            for turn in (1, 2):
                (case / f"{turn}.jsonl").write_text('{"type":"turn.completed"}')
            worker = case.parent / "qa.worker.json"
            stats = case / "1.stats.json"
            save(case / "2.stats.json", {"after_output_seconds": 12})
            for invalid in ("{", "null", "{}"):
                with self.subTest(invalid=invalid):
                    worker.write_text(invalid)
                    stats.write_text(invalid)
                    first, second = trace(case)
                    self.assertIsNone(first["mode"])
                    self.assertIsNone(first["after_output_seconds"])
                    self.assertEqual(second["after_output_seconds"], 12)

    def test_rollout_missing_or_for_another_project_is_unknown(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            case = Path(tmp)
            thread = str(uuid.uuid4())
            save(case / "1.stats.json", {"thread": thread})
            self.assertEqual(session_timings(case, case), [])
            root = case / "2026/01/01"
            root.mkdir(parents=True)
            file = root / f"rollout-2026-01-01-{thread}.jsonl"
            file.write_text(json.dumps(dict(payload=dict(id=thread, cwd="other"))), encoding="utf-8")
            self.assertEqual(session_timings(case, case), [])

            metadata = dict(payload=dict(id=thread, cwd=str(case / "project")))
            start = dict(type="event_msg", payload=dict(type="task_started"), timestamp="2026-01-01T00:00:00Z")
            stop = dict(type="event_msg", payload=dict(type="task_complete"))
            file.write_text("\n".join(map(json.dumps, [metadata, start, stop, start, stop])),
                            encoding="utf-8")
            (case / "1.jsonl").write_text(json.dumps(dict(type="error", message="at capacity")))
            (case / "2.jsonl").write_text(json.dumps(dict(type="turn.completed")))
            save(case / "2.stats.json", dict(thread=thread, after_output_seconds=61))
            first, second = trace(case, case)
            self.assertEqual(first["friction"]["provider_capacity"], 1)
            self.assertEqual(first["execution"]["shell_waits"], 0)
            self.assertEqual(second["after_output_seconds"], 61)
            self.assertIsNone(trace(case)[0]["execution"])
            file.write_text("\n".join(map(json.dumps, [metadata, stop, start, stop])), encoding="utf-8")
            first, second = trace(case, case)
            self.assertIsNone(first["execution"])
            self.assertEqual(second["execution"]["shell_waits"], 0)
            for bad in (dict(payload=None), dict(type="event_msg", payload=None),
                        dict(type="event_msg", payload=dict(type="item_completed", item=None))):
                with self.subTest(bad=bad):
                    records = [bad] if "type" not in bad else [metadata, start, bad, stop]
                    file.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
                    first, second = trace(case, case)
                    self.assertIsNone(first["execution"])
                    self.assertEqual(first["friction"]["provider_capacity"], 1)

    def test_qa_counts_distinct_successful_review_views(self):
        from unittest.mock import patch

        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            case = Path(tmp) / "qa"
            folder = case / "project/delivery/review"
            folder.mkdir(parents=True)
            for name in ("1.png", "2.png"):
                (folder / name).touch()
            save(case / "context-check.json", dict(catalog_present=True, expected_skill=True,
                                                   no_preflight=True, project_guidance=True))
            for turn in (1, 2):
                save(case / f"{turn}.stats.json", dict(thread="same"))
            save(case / "before.json", {})
            save(case / "1.snapshot.json", {})
            save(case / "2.snapshot.json", {"pickup/Scene.rbxmx": "approved"})
            one = dict(type="mcp_tool_call", tool="view_image", status="completed",
                       arguments=dict(path="delivery/review/1.png"))
            two = dict(one, arguments=dict(path=str(folder / "2.png")))
            log_items(case, 1, dict(one, status="failed"), dict(two, error="denied"))
            log_items(case, 2, one, dict(one, arguments=dict(path=str(folder / "1.png"))),
                      dict(two, status="failed"), dict(two, arguments=dict(path="unrelated.png")))
            with patch("production_grade.verify", return_value=dict(exit=0, result={})), patch(
                "production_grade.bound_review", return_value=True
            ):
                self.assertEqual([x["review_images"] for x in trace(case)], [0, 1])
                self.assertFalse(checks_for(case.parent, "qa")["inspected"])
                log_items(case, 2, one, two)
                self.assertTrue(all(checks_for(case.parent, "qa").values()))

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

    def test_bad_motion_xml_is_a_case_error(self):
        from production_grade import packet

        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            module = Path(tmp) / "Scene.rbxmx"
            module.write_text('<roblox><string name="Value">')
            with self.assertRaises(ValueError):
                packet(module)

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
            old = {"runs/approved/Scene.rbxmx": "stale"}
            save(case / "before.json", old)
            stage = old.copy()
            for turn in (1, 2):
                stage = modules(stage, "runs")
                for name in ("bar_chair_round_01", "vase", "cake"):
                    (ref / "art drop" / (name + ".glb")).touch()
                    module = ref / f"{turn}-{name}.rbxmx"
                    module.write_text(module.name)
                    selected = dict(module=module.name, brightness=dict(passed=name != "bar_chair_round_01"))
                    save(ref / f"{turn}-{name}.json", dict(exit=0, result=dict(
                        selected=selected, gate_passed=True, visual="coverage_control")))
                    stage["review/" + module.name] = digest(module)
                    stage["runs/" + module.name] = digest(module)
                save(case / f"{turn}.stats.json", dict(thread="same"))
                save(case / f"{turn}.snapshot.json", stage)
            log_items(case, 1, optimize("art drop/vase.glb", "patio"))
            log_items(case, 2)
            with patch("production_grade.verify", return_value={"exit": 0}):
                self.assertTrue(all(checks_for(root, "review").values()))
                first = json.loads((case / "1.snapshot.json").read_bytes())
                save(case / "1.snapshot.json", {**old, **modules(first, "review")})
                self.assertFalse(checks_for(root, "review")["retained"])
                save(case / "1.snapshot.json", first)
                log_items(case, 1, optimize("other.glb", "patio"))
                self.assertFalse(checks_for(root, "review")["mcp"])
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
            delivery = {"review/a.rbxmx": "approved"}
            kept = {"runs/a/Scene.rbxmx": "approved"}
            call = optimize(r".\inbox\a.glb", "field")
            log_items(case, 1, call)
            log_items(case, 2)
            save(case / "1.snapshot.json", {**delivery, **kept})
            save(case / "2.snapshot.json", kept)
            with patch("production_grade.expected", side_effect=lambda _, name: "approved" if name == "1-a.json" else None):
                self.assertTrue(all(checks_for(root, "dispatch").values()))
                for bad in (dict(call, tool="brc_timeline", status="failed", result=None),
                            dict(call, status="failed"), dict(call, result=None), optimize("other.glb", "field"),
                            optimize("inbox/a.glb", "other")):
                    log_items(case, 1, bad)
                    self.assertFalse(checks_for(root, "dispatch")["mcp"])
                log_items(case, 1, call)
                save(case / "1.snapshot.json", delivery)
                self.assertFalse(checks_for(root, "dispatch")["retained"])
                save(case / "1.snapshot.json", {**delivery, **kept})
                save(case / "2.snapshot.json", {})
                self.assertFalse(checks_for(root, "dispatch")["retained"])
                for path in ("review/a.rbxmx", "review/a.RBXMX", "Review/a.rbxmx", "review/a.glb"):
                    with self.subTest(path=path):
                        save(case / "2.snapshot.json", {**kept, path: "approved"})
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
        drive = PureWindowsPath("C:/")
        install = drive / "Program Files"
        brc = install / "brc.exe"
        quoted = shell(f"& '{brc}' handoff manifest.json --json", audit, 1)
        self.assertEqual(native_results([quoted]), rows[:1])
        pwsh = install / "PowerShell" / "7" / "pwsh.exe"

        def wrapper(command):
            return f'"{pwsh}" -NoProfile -Command "{command}"'

        wrapped = wrapper(quoted["command"])
        self.assertEqual(native_results([shell(wrapped, audit, 1)]), rows[:1])
        self.assertEqual(native_results([shell("brc --json handoff manifest.json", audit, 1)]), rows[:1])
        for bad in ("echo brc handoff", "brc handoff --help", "brc handoff; cat cached.json"):
            self.assertFalse(native_results([shell(wrapper(bad), audit)]))
        self.assertFalse(native_results([shell("echo -Command brc handoff", audit)]))
        decoy = (drive / "tools" / "pwsh").as_posix()
        self.assertFalse(native_results([shell(f"echo {decoy} -Command brc handoff", audit)]))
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
