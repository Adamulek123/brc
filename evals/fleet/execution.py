"""Read direct commands and timing evidence from local Codex logs."""
from datetime import datetime
import json
from pathlib import Path
import re
import shlex


def direct_brc(command):
    """Return arguments for a single BRC invocation, optionally wrapped by PowerShell."""
    command = command.strip()
    if re.search(r"[;|\r\n<>$()#\x60]", command):
        return []
    wrapper = re.match(
        r"""(?:(["'])(?:[^"'&]*[\\/])?(?:powershell|pwsh)(?:\.exe)?\1"""
        r"""|(?:[^\s"'&]*[\\/])?(?:powershell|pwsh)(?:\.exe)?)"""
        r"(?:\s+-NoProfile)?\s+-Command\s+", command, re.I)
    if wrapper:
        command = command[wrapper.end():]
        if len(command) >= 2 and command[0] == command[-1] and command[0] in "'\"":
            command = command[1:-1]
    command = command.removeprefix("&").strip()
    if "&" in command:
        return []
    try:
        args = [v.strip("'\"") for v in shlex.split(command, posix=False)]
    except ValueError:
        return []
    if (not args or Path(args[0].replace("\\", "/")).name.lower() not in ("brc", "brc.exe")
            or any(v.lower() in ("--help", "-h") for v in args)):
        return []
    # BRC consumes the global --json before parsing the subcommand.
    args = args[1:]
    options = args[:args.index("--")] if "--" in args else args
    if options.count("--json") > 1:
        return []
    if "--json" in options:
        args.remove("--json")
    return args


def shell_timings(events):
    """Match launched shell cells to their first response, never to a later wait."""
    turns = []
    current = None
    for event in events:
        item = event["payload"]
        if not isinstance(item, dict):
            return []  # Cannot identify a turn boundary.
        kind = item.get("type")
        if event["type"] == "event_msg" and kind == "task_started":
            if current is not None:
                turns.append(None)
            started = datetime.fromisoformat(event["timestamp"])
            current = dict(first_tool_seconds=None, shell_cells=0, shell_waits=0, operations=[])
            pending = {}
        elif event["type"] == "event_msg" and kind == "task_complete":
            # Missing starts and responses leave an unknown turn in its original slot.
            turns.append(current if current is not None and not pending else None)
            current = None
        elif current is None:
            continue
        elif event["type"] == "event_msg" and kind == "item_completed":
            # Codex exposes aggregate command output at completion, not the
            # first byte from the child. Keep only the timing and output flag.
            op = item["item"]
            if not isinstance(op, dict):
                raise ValueError("Invalid rollout operation")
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
                when = pending.get(item["call_id"])
                if when is None:
                    continue
                elapsed = (datetime.fromisoformat(event["timestamp"]) - when).total_seconds()
                output = item.get("output")
                if isinstance(output, list):
                    output = next((v.get("text") for v in output if isinstance(v, dict) and v.get("text")), None)
                if not isinstance(output, str):
                    continue
                del pending[item["call_id"]]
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
        if (not isinstance(meta, dict) or meta.get("id") != thread
                or Path(meta["cwd"]).resolve() != (case / "project").resolve()):
            return []
        return shell_timings(map(json.loads, stream))
