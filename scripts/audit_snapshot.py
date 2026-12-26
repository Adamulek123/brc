"""Inspect only the tracked tree of a proposed source snapshot. Offline, read-only."""

import hashlib
import json
import re
import subprocess
import sys
import tarfile
from pathlib import PurePosixPath

DENY = {".local", "target", "runs", ".env", ".venv", "__pycache__", "node_modules"}
BINARY = {".png", ".glb", ".bin"}
BLOCK = {".pem", ".key", ".pfx", ".exe", ".dll", ".rbxlx", ".rbxl", ".zip", ".blend"}
RULES = {
    "private key": rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    "credential": rb"(?:gh[pousr]_[\w]{30,}|github_pat_[\w]{40,}|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{32,}|\.ROBLOSECURITY\s*=\s*\S{16,}|https?://[^/\s:]+:[^/\s@]+@)",
    "local path": rb"(?i)(?:\b[a-z]:[\\/]+[\w.-]+[\\/]|/(?:home|Users)/[\w.-]+/)",
    "personal email": rb"(?i)[a-z0-9._+-]+@(?:gmail|hotmail|outlook|icloud|protonmail)\.com\b",
}
RULES = {label: re.compile(pattern) for label, pattern in RULES.items()}


def unexpected_artifact(path):
    return (
        not DENY.isdisjoint(part.lower() for part in path.parts)
        or path.suffix.lower() in BLOCK
        or path.name.lower().startswith(".env.")
    )


def audit(ref):
    tree = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", ref + "^{tree}"], text=True
    ).strip()
    hits = []
    total = 0
    names = set()
    with subprocess.Popen(["git", "archive", tree], stdout=subprocess.PIPE) as git:
        with tarfile.open(fileobj=git.stdout, mode="r|") as archive:
            for entry in archive:
                if entry.isdir():
                    continue
                path = PurePosixPath(entry.name)
                name = str(path).lower()
                if not entry.isfile() or name in names or entry.size > 10 * 1024**2:
                    hits.append([entry.name, "file type, case collision or size"])
                    continue
                total += entry.size
                names.add(name)
                if unexpected_artifact(path):
                    hits.append([entry.name, "unexpected artifact"])
                if path.suffix.lower() in BINARY:
                    continue
                data = archive.extractfile(entry).read()
                if b"\x00" in data:
                    hits.append([entry.name, "unexpected binary"])
                for label, pattern in RULES.items():
                    # Preserve the reviewed upstream author's copyright notice.
                    if label == "personal email":
                        if b"@" not in data:
                            continue
                        if name == "notices/dependencies.txt":
                            data = b"\n".join(
                                line
                                for line in data.splitlines()
                                if hashlib.sha256(line).hexdigest()
                                != "467a7bfea294347410779482ac13be7116356cfbdbadfd996c1c4b2d40c282c8"
                            )
                    if pattern.search(data):
                        hits.append([entry.name, label])
        if git.wait():
            raise RuntimeError("git archive failed")
    for required in (
        "license",
        "third_party_notices.md",
        "notices/dependencies.txt",
        "cargo.lock",
        "security.md",
    ):
        if required not in names:
            hits.append([required, "missing"])
    return {"tree": tree, "files": len(names), "bytes": total, "findings": hits}


if __name__ == "__main__":
    report = audit(sys.argv[1] if len(sys.argv) > 1 else "HEAD")
    print(json.dumps(report, indent=2))
    raise SystemExit(int(bool(report["findings"])))
