"""Verify the mobile GLB corpus offline or fetch missing files from Kenney."""

import argparse
import hashlib
import http.cookiejar
import io
import json
import re
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / ".local/mobile/assets"
MANIFEST = ROOT / "assets/mobile/sources.json"
SITE = "https://kenney.nl"


def check(data, expected, label):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"{label} SHA-256 mismatch")


def download_bytes(source, timeout):
    # The public download button returns an expiring URL tied to the page visit.
    page = source["url"]
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )

    def read(url, limit, timeout=60):
        request = urllib.request.Request(url, headers={"Referer": page})
        with opener.open(request, timeout=timeout) as response:
            data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f"Oversized response for {page}")
        return data

    html = read(page, 1024 * 1024).decode()
    match = re.search(r"""data-download-id=['"]([0-9a-f]+)['"]""", html)
    if not match:
        raise ValueError(f"No download button found on {page}")
    link = json.loads(read(f"{SITE}/download-link/{match[1]}", 16384))["url"]
    if not link.startswith(f"{SITE}/download/"):
        raise ValueError(f"Unexpected download URL for {page}")
    data = read(link, 16 * 1024 * 1024, timeout)
    check(data, source["archive_sha256"], page)
    return data


def download(source):
    return zipfile.ZipFile(io.BytesIO(download_bytes(source, 60)))


def family_files(family, source, models):
    """Validate kit metadata without touching the asset directory."""
    if source["url"] != f"{SITE}/assets/{family}":
        raise ValueError(f"Invalid source for {family}")
    expected = {"License.txt", source["prefix"] + "Textures/colormap.png"}
    if (
        len(source["files"]) != len(expected)
        or {row["member"] for row in source["files"]} != expected
    ):
        raise ValueError(f"Missing or unexpected supporting files for {family}")
    files = []
    for row in source["files"] + models:
        path = ROOT / row["path"]
        member = row.get("member", source["prefix"] + path.name)
        relative = member.removeprefix(source["prefix"])
        destination = ASSETS / family / relative
        if path != destination or not path.is_relative_to(ASSETS) or ".." in path.parts:
            raise ValueError(f"Unexpected asset path {path}")
        digest = row["sha256"]
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError(f"Invalid SHA-256 for {path}")
        files.append((path, member, digest))
    return files


def verify_family(family, source, models, fetch):
    missing = []
    for path, member, digest in family_files(family, source, models):
        if not path.resolve().is_relative_to(ASSETS.resolve()):
            raise ValueError(f"Unexpected asset path {path}")
        if path.exists():
            check(path.read_bytes(), digest, path)
        elif fetch:
            missing.append((path, member, digest))
        else:
            raise FileNotFoundError(f"{path} missing. Run with --fetch.")

    if missing:
        print(f"Fetching {source['title']}...", flush=True)
        with download(source) as archive:
            for path, member, digest in missing:
                data = archive.read(member)
                check(data, digest, member)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as output:
                    output.write(data)


def catalog(manifest):
    sources = manifest["sources"]
    models = manifest["models"]
    if len(models) < 200 or {m["family"] for m in models} != set(sources):
        raise ValueError("Incomplete mobile corpus")
    for key in ("id", "path", "sha256"):
        if len({m[key] for m in models}) != len(models):
            raise ValueError(f"Duplicate model {key}")
    for family, source in sources.items():
        family_files(family, source, [m for m in models if m["family"] == family])
    return sources, models


def verify(sources, models, *, fetch=False):
    for family, source in sources.items():
        rows = [m for m in models if m["family"] == family]
        if rows:
            verify_family(family, source, rows, fetch)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="download missing files")
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_bytes())
    sources, models = catalog(manifest)
    verify(sources, models, fetch=args.fetch)
    print(f"Verified {len(models)} GLBs and supporting files from {len(sources)} kits.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        raise SystemExit(f"mobile_assets: {error}") from error
