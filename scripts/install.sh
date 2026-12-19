#!/bin/sh
# Usage: sh scripts/install.sh ARCHIVE_OR_HTTPS_URL SHA256 [NEW_DIRECTORY]
set -eu
[ "$#" -eq 2 ] || [ "$#" -eq 3 ] || { echo "expected archive, SHA-256 and optional new directory" >&2; exit 2; }
src=$1
expected=$(printf '%s' "$2" | tr 'A-F' 'a-f')
case "$expected" in *[!0-9a-f]*) echo "invalid SHA-256" >&2; exit 2;; esac
[ "${#expected}" -eq 64 ] || { echo "invalid SHA-256" >&2; exit 2; }
dest=${3-brc-kit}
case "$dest" in ""|-*) echo "invalid destination" >&2; exit 2;; esac
[ ! -e "$dest" ] && [ ! -L "$dest" ] || { echo "choose a new directory" >&2; exit 2; }
tmp=$(mktemp -d "./.brc-install.XXXXXXXX")
trap 'rm -f "$tmp/kit.tar.gz"; rmdir "$tmp"' EXIT
case "$src" in
  https://*) curl --proto '=https' --proto-redir '=https' -fsSL "$src" -o "$tmp/kit.tar.gz";;
  *://*) echo "only HTTPS downloads are supported" >&2; exit 2;;
  *) cat < "$src" > "$tmp/kit.tar.gz";;
esac
if command -v sha256sum >/dev/null 2>&1; then
  actual=$(sha256sum "$tmp/kit.tar.gz")
else
  actual=$(shasum -a 256 "$tmp/kit.tar.gz")
fi
[ "${actual%% *}" = "$expected" ] || { echo "SHA-256 mismatch" >&2; exit 1; }
mkdir "$dest"
tar -xzf "$tmp/kit.tar.gz" -C "$dest"
"$dest/brc" --version
printf 'Open %s/START.md to get started.\n' "$dest"
