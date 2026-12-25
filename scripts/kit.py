"""Install a verified kit side by side or switch back to a previous digest."""

import argparse
import hashlib
import json
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = "Adamulek123/brc"
WINDOWS = sys.platform == "win32"
EXE = "brc.exe" if WINDOWS else "brc"
LABEL = "windows" if WINDOWS else "linux"
SUFFIX = ".zip" if WINDOWS else ".tar.gz"
# Runtime files shared by all managed kit versions, independent of bundled docs.
BRIDGE_FILES = (
    "blender/scene_export.py",
    "blender/scene_dynamics.py",
    "blender/scene_lamps.py",
    "blender/scene_materials.py",
    "blender/material_audit.py",
    "blender/light_fit.py",
    "blender/cycles_device.py",
)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def download(run_id, folder):
    data = json.loads(
        subprocess.check_output(["gh", "api", f"repos/{REPO}/actions/runs/{run_id}"])
    )
    require(
        data["conclusion"] == "success"
        and data["path"] == ".github/workflows/ci.yml"
        and data["head_repository"]["full_name"] == REPO
        and (
            (data["event"] == "workflow_dispatch" and data["head_branch"] == "main")
            or (
                data["event"] == "push"
                and re.fullmatch(r"v\d+\.\d+\.\d+-alpha", data["head_branch"])
            )
        ),
        "expected a successful BRC kit run on main or an alpha tag",
    )
    subprocess.run(
        [
            "gh",
            "run",
            "download",
            str(run_id),
            "--repo",
            REPO,
            "--name",
            f"brc-{LABEL}-x86_64",
            "--dir",
            folder,
        ],
        check=True,
    )
    kits = list(folder.rglob(f"brc-*-{LABEL}-x86_64{SUFFIX}"))
    require(len(kits) == 1, "expected exactly one kit")
    return kits[0]


def check_bridge(folder):
    for name in BRIDGE_FILES:
        path = folder / name
        require(
            path.is_file() and not path.is_symlink() and path.stat().st_size,
            f"missing or invalid Blender bridge file: {name}",
        )


def activate(home, key, archive=None):
    require(re.fullmatch("[0-9a-f]{64}", key), "expected a SHA-256 digest")
    dest = home / "kits" / key
    launcher = home / "bin" / ("brc.cmd" if WINDOWS else "brc")
    if archive:
        require(
            archive.name.endswith(SUFFIX) and digest(archive) == key,
            "wrong kit format or digest",
        )
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                work = Path(tmp)
                cmd = (
                    ["pwsh", "-NoProfile", "-File", TOOLS / "install.ps1"]
                    if WINDOWS
                    else ["sh", TOOLS / "install.sh"]
                )
                subprocess.run(
                    [*cmd, archive.resolve(), key, "./kit"],
                    cwd=work,
                    stdout=sys.stderr,
                    check=True,
                )
                candidate = work / "kit"
                check_bridge(candidate)
                (candidate / ".binary-sha256").write_text(
                    digest(candidate / EXE), encoding="ascii"
                )
                candidate.rename(dest)
    require(
        (dest / EXE).is_file()
        and (dest / ".binary-sha256").read_text("ascii") == digest(dest / EXE),
        "kit is missing or changed",
    )
    check_bridge(dest)
    version = subprocess.check_output([dest / EXE, "--version"], text=True).strip()
    require(version.startswith("brc "), "unexpected executable")
    launcher.parent.mkdir(parents=True, exist_ok=True)
    marker = "BRC managed launcher"
    if launcher.exists() or launcher.is_symlink():
        header = f"@rem {marker}\n" if WINDOWS else f"#!/bin/sh\n# {marker}\n"
        require(
            not launcher.is_symlink()
            and launcher.read_text("ascii").startswith(header),
            "refusing to replace an unmanaged file",
        )
    script = (
        f'@rem {marker}\n@"%~dp0..\\kits\\{key}\\brc.exe" %*\n'
        if WINDOWS
        else f'#!/bin/sh\n# {marker}\nexec "$(dirname "$0")/../kits/{key}/brc" "$@"\n'
    )
    with tempfile.TemporaryDirectory(dir=launcher.parent) as tmp:
        staged = Path(tmp) / launcher.name
        staged.write_text(script, encoding="ascii")
        staged.chmod(0o755)
        staged.replace(launcher)
    return {
        "version": version,
        "sha256": key,
        "executable": str(dest / EXE),
        "launcher": str(launcher),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--build", action="store_true", help="build and install this source checkout"
    )
    source.add_argument("--archive", type=Path)
    source.add_argument("--run", type=int, help="successful GitHub Actions kit run ID")
    source.add_argument("--use", help="activate a previously installed archive digest")
    source.add_argument("--list", action="store_true", help="show installed digests")
    parser.add_argument("--sha256", help="independently verified archive digest")
    parser.add_argument("--home", type=Path, default=Path.home() / ".brc")
    args = parser.parse_args()
    home = args.home.resolve()
    require(
        (WINDOWS or sys.platform == "linux")
        and platform.machine().lower() in {"amd64", "x86_64"},
        "expected Windows or Linux x64",
    )
    require(
        bool(args.sha256) == (args.run is not None or args.archive is not None),
        "provide --sha256 for installs only",
    )
    if args.build:
        root = TOOLS.parent
        require(
            (TOOLS / "package.py").is_file() and (root / "Cargo.toml").is_file(),
            "--build requires a BRC source checkout",
        )
        subprocess.run(
            ["cargo", "build", "--release", "--locked", "--bin", "brc"],
            cwd=root,
            stdout=sys.stderr,
            check=True,
        )
        built = json.loads(
            subprocess.check_output([sys.executable, TOOLS / "package.py"], cwd=root)
        )
        result = activate(home, built["sha256"], Path(built["archive"]))
    elif args.list:
        result = sorted(p.parent.name for p in (home / "kits").glob("*/.binary-sha256"))
    elif args.use is not None:
        result = activate(home, args.use.lower())
    elif args.archive:
        result = activate(home, args.sha256.lower(), args.archive)
    else:
        home.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            result = activate(home, args.sha256.lower(), download(args.run, Path(tmp)))
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"Kit update failed. {error}")
