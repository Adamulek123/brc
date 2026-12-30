"""Exercise the shipped installer with a restricted PATH, offline and piped."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from package import REPO, TAG, VERSION, bootstrap
from release import windows_setup
from test_first_run import ROOT, first_conversion


def check_portable(ps, stage, env, digest):
    guide = (ROOT / "docs/distribution.md").read_text(encoding="utf-8")
    section = guide.split("## Portable install on restricted Windows machines\n", 1)[1]
    command = section.split("```powershell\n", 1)[1].split("\n```", 1)[0]
    folder = stage / "brc-portable"

    def run(expected):
        return subprocess.run(
            [*ps, "-ExecutionPolicy", "Restricted", "-Command",
             command.replace("PASTE_TRUSTED_SHA256_HERE", expected)],
            cwd=stage, env=env, capture_output=True, timeout=60,
        )

    extra = stage / "brc-other-windows-x86_64.zip"
    extra.touch()
    ambiguous = run(digest)
    assert ambiguous.returncode and b"Expected one BRC Windows x64 ZIP" in ambiguous.stderr
    assert not folder.exists()
    extra.unlink()
    bad = run("0" * 64)
    assert bad.returncode and b"Unexpected BRC archive" in bad.stderr and not folder.exists(), bad
    ok = run(digest)
    assert ok.returncode == 0 and f"brc {VERSION}".encode() in ok.stdout, ok
    first_conversion(folder, folder / "brc.exe", env)
    # A second paste must stop before tar can replace any existing file.
    guide = folder / "START.md"
    guide.write_bytes(b"keep")
    assert run(digest).returncode and guide.read_bytes() == b"keep"
    return folder / "brc.exe"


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
        portable_exe = check_portable(ps, stage, env, digest)
        local = [*ps, "-File", script]
        standalone = work / "brc-setup.ps1"
        standalone.write_bytes(windows_setup(dist, digest, repo))
        single_home = work / "standalone"
        single_env = dict(env, BRC_HOME=str(single_home))
        setup = subprocess.run(
            [*ps, "-File", standalone], cwd=work, env=single_env,
            check=True, capture_output=True, timeout=90,
        )
        assert (single_home / "archives" / f"{digest}.zip").read_bytes() == kit.read_bytes()
        assert b"brc optimize prop.glb --json" in setup.stdout
        assert b"result.selected.glb" in setup.stdout
        assert b"result.selected.module" in setup.stdout
        assert b"Upload to Roblox unchecked" in setup.stdout
        assert b"brc optimize prop.glb --format module --json" in setup.stdout
        assert b"brc preview PATH --json" in setup.stdout
        first_conversion(single_home, single_home / "bin/brc.cmd", single_env)
        module, = (single_home / "first asset/runs").glob("*/Scene.rbxmx")
        preview = single_home / "bin/brc-studio.ps1"
        subprocess.run(
            [*ps, "-File", preview, module, "-FreezeStatic"],
            cwd=work, env=single_env, check=True, capture_output=True, timeout=90,
        )
        assert b"local freezeStatic = true" in module.with_suffix(".rbxlx").read_bytes()

        # A locked machine has only the ZIP, a trusted digest and native tools.
        # Match the wrapper's output byte for byte without loading any scripts.
        locked = work / "locked preview.rbxlx"
        subprocess.run(
            [
                *ps, "-ExecutionPolicy", "Restricted", "-Command", r"""
                $ErrorActionPreference = 'Stop'
                if ((Get-ExecutionPolicy) -ne 'Restricted') { throw 'Expected Restricted' }
                & $env:TEST_EXE preview $env:TEST_MODULE --output $env:TEST_PLACE --freeze-static --json
                exit $LASTEXITCODE
                """,
            ],
            cwd=work, check=True, capture_output=True, timeout=90,
            env=dict(env, TEST_EXE=str(portable_exe), TEST_MODULE=str(module), TEST_PLACE=str(locked)),
        )
        assert locked.read_bytes() == module.with_suffix(".rbxlx").read_bytes()

        # A digest alone cannot ensure the ZIP can be extracted. Fail cleanly
        # and permit a retry with a valid kit at the same portable destination.
        bad = work / "incomplete.zip"
        bad.write_bytes(b"not a zip")
        dest = work / "portable kit"
        portable = [*ps, "-File", ROOT / "scripts/install.ps1"]
        result = subprocess.run(
            [*portable, bad, hashlib.sha256(bad.read_bytes()).hexdigest(), dest],
            cwd=work, env=env, capture_output=True, timeout=90,
        )
        assert result.returncode and not dest.exists() and not list(work.glob(".brc-*"))
        subprocess.run(
            [*portable, kit, digest, dest],
            cwd=work, env=env, check=True, capture_output=True, timeout=90,
        )
        assert (dest / "brc.exe").is_file() and not list(work.glob(".brc-*"))
        # Simulate the HTTP response, exercising iex without trusting a live release.
        pipe = [
            *ps,
            "-Command",
            """
            function Invoke-WebRequest {
                param([switch]$UseBasicParsing, $Uri, $OutFile)
                if ($Uri -cne $env:TEST_URL) {throw $Uri}
                [IO.File]::Copy($env:TEST_KIT, $OutFile)
                if ($env:TEST_INTERRUPT -eq '1') { throw 'download interrupted' }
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
if [ "$TEST_INTERRUPT" = 1 ]; then
    echo "download interrupted" >&2
    exit 18
fi
""")
        curl.chmod(0o755)
        env["PATH"] = str(tools)
        local = ["sh", script]
        pipe = ["sh"]

    def run(piped=False, error=None, rollback=False, interrupted=False):
        command = pipe if piped else local
        environment = dict(env, TEST_INTERRUPT="1" if interrupted else "0")
        if rollback:
            command = [*ps, "-Command", "$ErrorActionPreference='Stop'; brc-rollback.ps1; brc --version"]
            environment = dict(
                env, PATH=str(home / "bin") + os.pathsep + env["PATH"],
                BRC_HOME=str(work / "different home"),
            )
        proc = subprocess.run(
            command,
            check=False,
            cwd=work,
            env=environment,
            capture_output=True,
            input=expected if piped else None,
            timeout=90,
        )
        if error:
            assert proc.returncode and error in proc.stderr, proc
        else:
            assert not proc.returncode and b"Installed brc " in proc.stdout, proc
        return proc.stdout

    installed = run()
    assert b"optimize prop.glb --json" in installed and b"result.selected.glb" in installed
    assert b"verify PATH --sha256 DIGEST --json" in installed and b"result.selected.glb_sha256" in installed
    assert b"result.selected.module" in installed and b"verify PATH --json" in installed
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
    plugin = kits / digest / "plugins/BRCSync.rbxmx"
    payload = plugin.read_bytes()
    plugin.write_bytes(b"changed")
    run(error=b"Installed kit changed")
    assert launcher.read_bytes() == previous
    plugin.write_bytes(payload)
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
    expected_kits = {prior, kits / digest}
    # A partial response can end with a transport error or a silent short read.
    # Neither may activate the update, leave staging files or poison the cache.
    with kit.open("r+b") as archive:
        archive.truncate(128)
    for interrupted, error in [
        (True, b"download interrupted"),
        (False, b"SHA-256 mismatch"),
    ]:
        run(piped=True, interrupted=interrupted, error=error)
        assert launcher.read_bytes() == previous
        assert set(kits.iterdir()) == expected_kits
        if win:
            cache = home / "archives" / f"{digest}.zip"
            assert cache.read_bytes() == (dist / name).read_bytes()
    shutil.copyfile(dist / name, kit)
    run(piped=True)
    assert launcher.read_bytes() == original
    if win:
        run(rollback=True, error=b"No previous cached kit")
        # A ZIP comment changes the release digest without modifying kit files.
        with zipfile.ZipFile(kit, "a") as archive:
            archive.comment = b"second release"
        second = hashlib.sha256(kit.read_bytes()).hexdigest()
        expected_kits.add(kits / second)
        script.write_bytes(bootstrap(name, second, repo)[1])
        assert b"brc-rollback.ps1" in run()
        updated = launcher.read_bytes()
        assert second.encode() in updated.splitlines()[-1]
        run()
        assert launcher.read_bytes() == updated
        # No download or saved installer is needed to undo or redo.
        kit.unlink()
        script.unlink()
        cache = home / "archives" / f"{digest}.zip"
        cache.unlink()
        run(rollback=True, error=b"Previous archive missing")
        assert launcher.read_bytes() == updated
        cache.write_bytes(b"corrupt")
        run(rollback=True, error=b"SHA-256 mismatch")
        assert launcher.read_bytes() == updated
        shutil.copyfile(dist / name, cache)
        bridge = kits / digest / "blender/scene_export.py"
        source = bridge.read_bytes()
        bridge.write_bytes(b"changed")
        run(rollback=True, error=b"Installed kit changed")
        assert launcher.read_bytes() == updated
        bridge.write_bytes(source)
        assert b"brc preview" not in run(rollback=True)
        assert digest.encode() in launcher.read_bytes().splitlines()[-1]
        run(rollback=True)
        assert launcher.read_bytes() == updated
        assert not (work / "different home").exists()
        outgoing = home / "archives" / f"{second}.zip"
        shutil.copyfile(outgoing, kit)
        script.write_bytes(bootstrap(name, second, repo)[1])
        for damaged in (b"corrupt", None):
            if damaged is None:
                outgoing.unlink()
            else:
                outgoing.write_bytes(damaged)
            output = run(rollback=True)
            assert b"Offline return unavailable" in output and b"switch back offline" not in output
            assert launcher.read_bytes() == original
            run(rollback=True, error=b"No previous cached kit")
            run()  # Reinstall the second release from its intact local ZIP.
            assert launcher.read_bytes() == updated
        shutil.copyfile(dist / name, kit)
        script.write_bytes(expected)
        run(piped=True)
        original = launcher.read_bytes()
        assert digest.encode() in original.splitlines()[-1]
        helper = home / "bin/brc-rollback.ps1"
        owned = helper.read_bytes()
        helper.write_bytes(b"custom")
        run(error=b"unmanaged rollback script")
        assert launcher.read_bytes() == original and helper.read_bytes() == b"custom"
        helper.write_bytes(owned)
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
    assert set(kits.iterdir()) == expected_kits
    assert pinned.read_bytes() == old_bytes
    assert (prior / ".binary-sha256").read_bytes() == old_hash


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for installer checks")
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        check(Path(sys.argv[1]).resolve(strict=True), Path(folder))
    print("Prebuilt first use, piped update, integrity and launcher safeguards passed")
