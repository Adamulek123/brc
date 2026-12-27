"""Subscription-only Windows Codex CLI access for local agent evals."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / "runs/fleet-eval"
BRC = ROOT / "target/release/brc.exe"


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def snapshot(folder):
    return {f.relative_to(folder).as_posix(): digest(f) for f in folder.rglob("*")
            if f.is_file() and not f.is_symlink()}


def brc(exe, cwd, *args):
    process = subprocess.run([exe, *args, "--json"], cwd=cwd, capture_output=True, timeout=360)
    reply = json.loads(process.stdout)
    if process.returncode != reply["exit"]:
        raise ValueError("BRC exit disagreement")
    return reply


def verify(exe, project, path, expected=None):
    if not path.resolve().is_relative_to(project.resolve()):
        raise ValueError("Artifact outside project")
    args = ["--sha256", expected] if expected else []
    return brc(exe, project, "verify", path.relative_to(project), *args)


def client(model):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", model):
        raise ValueError("Invalid model")
    exe = shutil.which("codex.cmd") or shutil.which("codex.exe")
    if not exe:
        raise RuntimeError("Requires the Windows Codex CLI")
    js = Path(exe).parent / "node_modules/@openai/codex/bin/codex.js"
    command = [shutil.which("node"), str(js)] if js.exists() else [shutil.which("codex.exe")]
    if not command[0]:
        raise RuntimeError("Install Codex with npm and Node, or use codex.exe")
    env = {k: v for k, v in os.environ.items()
           if not k.upper().endswith(("_API_KEY", "_BASE_URL", "_AUTH_TOKEN"))
           and k.upper() not in ("OPENAI_KEY", "OPENAI_API_BASE")}
    login = subprocess.run(command + ["login", "status"], env=env, capture_output=True,
                           text=True, timeout=30)
    if login.returncode or "Logged in using ChatGPT" not in login.stdout + login.stderr:
        raise RuntimeError("Sign in with ChatGPT. No key fallback.")
    version = subprocess.check_output(command + ["--version"], env=env, text=True, timeout=30)
    return command, env, {"auth": "ChatGPT", "model": model, "cli": version.strip()}
