"""Exercise the shipped installer with a restricted PATH, offline and piped."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from package import REPO, TAG, VERSION, bootstrap
from test_first_run import ROOT, first_conversion


def check(dist, work):
    win = os.name == "nt"
    label = "windows-x86_64.zip" if win else "linux-x86_64.tar.gz"
    name = f"brc-{VERSION}-{label}"
    digest = hashlib.sha256((dist / name).read_bytes()).hexdigest()
    repo = os.environ.get("GITHUB_REPOSITORY", REPO)
    installer, expected = bootstrap(name, digest, repo)
    assert (dist / installer).read_bytes() == expected
    # GNU sha256sum escapes filenames containing backslashes on Linux.
    home = work / ("test home" if win else r"test\home with spaces")
    launcher = home / "bin" / ("brc.cmd" if win else "brc")
    stage = work / "download"
    stage.mkdir()
    kit = stage / name
    script = stage / installer
    shutil.copyfile(dist / name, kit)
    shutil.copyfile(dist / installer, script)
    env = dict(
        os.environ,
        BRC_HOME=str(home),
        TEST_KIT=str(kit),
        TEST_URL=f"https://github.com/{repo}/releases/download/{TAG}/{name}",
    )
    env.pop("BRC_ROOT", None)
    if win:
        system = Path(os.environ["SystemRoot"]) / "System32"
        env.pop("PSMODULEPATH", None)
        env["PATH"] = os.pathsep.join(
            [str(system), str(system / "WindowsPowerShell/v1.0")]
        )
        ps = [
            str(system / "WindowsPowerShell/v1.0/powershell.exe"),
            "-NoProfile",
            "-NonInteractive",
        ]
        local = [*ps, "-File", script]
        # Simulate the HTTP response, exercising iex without trusting a live release.
        pipe = [
            *ps,
            "-Command",
            """
            function Invoke-WebRequest {
                param([switch]$UseBasicParsing, $Uri, $OutFile)
                if ($Uri -cne $env:TEST_URL) {throw $Uri}
                [IO.File]::Copy($env:TEST_KIT, $OutFile)
            }
            [Console]::In.ReadToEnd() | Invoke-Expression
            if (-not $?) {exit 1}
            brc --version
        """,
        ]
    else:
        tools = work / "tools"
        tools.mkdir()
        for tool in [
            "sh",
            "uname",
            "dirname",
            "mkdir",
            "mktemp",
            "cp",
            "sha256sum",
            "tar",
            "gzip",
            "rm",
            "chmod",
            "mv",
            "diff",
            "head",
        ]:
            (tools / tool).symlink_to(shutil.which(tool))
        curl = tools / "curl"
        curl.write_text("""#!/bin/sh
set -eu
[ "$6" = "$TEST_URL" ] && [ "$7" = "-o" ] || exit 1
cp "$TEST_KIT" "$8"
""")
        curl.chmod(0o755)
        env["PATH"] = str(tools)
        local = ["sh", script]
        pipe = ["sh"]

    def run(piped=False, error=None):
        proc = subprocess.run(
            pipe if piped else local,
            check=False,
            cwd=work,
            env=env,
            capture_output=True,
            input=expected if piped else None,
            timeout=90,
        )
        if error:
            assert proc.returncode and error in proc.stderr, proc
        else:
            assert not proc.returncode and b"Installed brc " in proc.stdout, proc

    run()
    first_conversion(work, launcher, env)
    original = launcher.read_bytes()
    # A previous installation must survive reactivation for pinned native paths.
    kits = home / "kits"
    prior = kits / ("0" * 64)
    prior.mkdir()
    pinned = prior / ("brc.exe" if win else "brc")
    old_bytes = b"previous executable"
    old_hash = hashlib.sha256(old_bytes).hexdigest().encode()
    pinned.write_bytes(old_bytes)
    (prior / ".binary-sha256").write_bytes(old_hash)
    previous = original.replace(digest.encode(), prior.name.encode())
    launcher.write_bytes(previous)
    if not win:
        installed = kits / digest
        exe = installed / "brc"
        marker = (installed / ".binary-sha256").read_text("ascii")
        assert marker == hashlib.sha256(exe.read_bytes()).hexdigest()
        mode = exe.stat().st_mode
        exe.chmod(mode & ~0o111)
        run(error=b"not executable")
        assert launcher.read_bytes() == previous
        exe.chmod(mode)
    run(piped=True)
    assert launcher.read_bytes() == original
    with kit.open("ab") as archive:
        archive.write(b"changed")
    run(error=b"SHA-256 mismatch")
    assert launcher.read_bytes() == original
    shutil.copyfile(dist / name, kit)
    (kits / digest / "blender/scene_export.py").write_bytes(b"changed")
    run(error=b"Installed kit changed")
    assert launcher.read_bytes() == original
    launcher.write_bytes(b"unmanaged")
    run(error=b"unmanaged launcher")
    assert launcher.read_bytes() == b"unmanaged"
    assert set(kits.iterdir()) == {prior, kits / digest}
    assert pinned.read_bytes() == old_bytes
    assert (prior / ".binary-sha256").read_bytes() == old_hash


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for installer checks")
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        check(Path(sys.argv[1]).resolve(strict=True), Path(folder))
    print("Prebuilt first use, piped update, integrity and launcher safeguards passed")
