"""Read local Codex timing evidence without retaining session content."""
from datetime import datetime
import json
from pathlib import Path
import re


def shell_timings(events):
    """Match launched shell cells to their first response, never to a later wait."""
    turns = []
    current = None
    for event in events:
        item = event["payload"]
        kind = item.get("type")
        if event["type"] == "event_msg" and kind == "task_started":
            if current is not None:
                turns.append(None)
            started = datetime.fromisoformat(event["timestamp"])
            current = dict(first_tool_seconds=None, shell_cells=0, shell_waits=0, operations=[])
            pending = {}
        elif current is None:
            continue
        elif event["type"] == "event_msg" and kind == "task_complete":
            # A missing response cannot establish an absence of stalls.
            turns.append(current if not pending else None)
            current = None
        elif event["type"] == "event_msg" and kind == "item_completed":
            # Codex exposes aggregate command output at completion, not the
            # first byte from the child. Keep only the timing and output flag.
            op = item["item"]
            if op.get("type") == "CommandExecution":
                category = "shell"
            elif op.get("type") == "McpToolCall" and op.get("server") == "brc":
                category = "brc_mcp"
            else:
                continue
            start, end = item.get("started_at_ms"), item.get("completed_at_ms")
            if isinstance(start, int) and isinstance(end, int) and end >= start:
                current["operations"].append(dict(
                    kind=category, start_ms=start, end_ms=end,
                    has_output=bool(op.get("aggregated_output") if category == "shell" else op.get("result")),
                ))
        elif event["type"] == "response_item":
            if kind in ("custom_tool_call", "function_call"):
                when = datetime.fromisoformat(event["timestamp"])
                if current["first_tool_seconds"] is None:
                    current["first_tool_seconds"] = round((when - started).total_seconds(), 3)
                if item.get("name") == "exec" and "exec_command" in item.get("input", ""):
                    pending[item["call_id"]] = when
                    current["shell_cells"] += 1
            elif kind in ("custom_tool_call_output", "function_call_output"):
                when = pending.pop(item["call_id"], None)
                if when is None:
                    continue
                elapsed = (datetime.fromisoformat(event["timestamp"]) - when).total_seconds()
                output = item["output"]
                if isinstance(output, list):
                    output = next((v.get("text") for v in output if v.get("text")), None)
                if not isinstance(output, str):
                    current = None
                    turns.append(None)
                    continue
                if elapsed >= 30 and output.startswith("Script running with cell ID"):
                    current["shell_waits"] += 1
    if current is not None:
        turns.append(None)
    return turns


def session_timings(case, sessions):
    """Use only the exact session named by the run, and verify its original cwd."""
    if sessions is None:
        return []
    thread = json.loads((case / "1.stats.json").read_bytes())["thread"]
    if not re.fullmatch(r"[a-fA-F0-9-]{36}", thread):
        raise ValueError("Invalid local session identifier")
    matches = list(sessions.glob(f"*/*/*/rollout-*-{thread}.jsonl"))
    if len(matches) != 1:
        return []
    with matches[0].open("rb") as stream:
        meta = json.loads(stream.readline())["payload"]
        if meta.get("id") != thread or Path(meta["cwd"]).resolve() != (case / "project").resolve():
            return []
        return shell_timings(map(json.loads, stream))
