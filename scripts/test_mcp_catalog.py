"""Check and time serial tools/list calls. Pass one release brc or two to compare."""
import json
import statistics
import subprocess
import sys
import time

CALLS = 800


def request(method, ident=7, **params):
    obj = {"jsonrpc": "2.0", "method": method, "id": ident}
    if params:
        obj["params"] = params
    return json.dumps(obj, separators=(",", ":")).encode() + b"\n"


def sample(exe, expected):
    with subprocess.Popen(
        [exe, "mcp", "--root", "."], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as server:

        def ask(line):
            server.stdin.write(line)
            server.stdin.flush()
            return server.stdout.readline()

        listing = request("tools/list")
        rejected = json.loads(ask(listing))
        assert rejected["error"]["code"] == -32002
        init = request("initialize", protocolVersion="2025-06-18")
        initialized = json.loads(ask(init))
        assert initialized["result"]["protocolVersion"] == "2025-06-18"
        rejected = json.loads(ask(listing))
        assert rejected["error"]["code"] == -32002
        server.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        server.stdin.write(b'{"jsonrpc":"2.0","method":"tools/list"}\n')
        invalid = json.loads(ask(request("tools/list", None)))
        assert invalid["error"]["code"] == -32600
        reply = ask(listing)
        if expected is not None:
            assert reply == expected
        decoded = json.loads(reply)
        result = decoded["result"]
        assert result["tools"] and decoded["id"] == 7
        for ident in ['A"\n\\é', 0, -(2**63), 2**64 - 1]:
            actual = ask(request("tools/list", ident))
            envelope = {"jsonrpc": "2.0", "id": ident, "result": result}
            wire = json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            assert actual == wire.encode() + b"\n"

        start = time.perf_counter_ns()
        for _ in range(CALLS):
            if ask(listing) != reply:
                raise RuntimeError("tools/list bytes changed")
        elapsed = (time.perf_counter_ns() - start) / (CALLS * 1000)
        server.stdin.close()
        server.wait(timeout=10)
        assert server.returncode == 0 and not server.stdout.read()
        return reply, elapsed


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Enable assertions for catalog checks")
    if len(sys.argv) not in (2, 3):
        sys.exit("usage: python scripts/test_mcp_catalog.py BRC [OTHER_BRC]")
    runs = {exe: [] for exe in sys.argv[1:]}
    reference = None
    for i in range(7):
        order = reversed(runs) if i % 2 else runs
        for exe in order:
            reference, us = sample(exe, reference)
            runs[exe].append(round(us, 2))
    for exe, samples in runs.items():
        print(exe, len(reference), "bytes", samples, "median us", statistics.median(samples))
