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
# Split the path in the shell so a parent's trailing newlines survive.
path=$dest
while [ "${path%/}" != "$path" ]; do path=${path%/}; done
case "$path" in
  */*) parent=${path%/*};;
  *) parent=.;;
esac
tmp=$(mktemp -d "$parent/.brc-install.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
case "$src" in
  https://*) curl --proto '=https' --proto-redir '=https' -fsSL "$src" -o "$tmp/kit.tar.gz";;
  *://*) echo "only HTTPS downloads are supported" >&2; exit 2;;
  *) cat < "$src" > "$tmp/kit.tar.gz";;
esac
if command -v sha256sum >/dev/null 2>&1; then
  actual=$(sha256sum < "$tmp/kit.tar.gz")
else
  actual=$(shasum -a 256 < "$tmp/kit.tar.gz")
fi
[ "${actual%% *}" = "$expected" ] || { echo "SHA-256 mismatch" >&2; exit 1; }
mkdir "$tmp/kit"
tar -xzf - -C "$tmp/kit" < "$tmp/kit.tar.gz"
if ! version=$("$tmp/kit/brc" --version) ||
   ! printf '%s\n' "$version" | awk 'NR != 1 || !/^brc [0-9]+\.[0-9]+\.[0-9]+$/ { exit 1 }'; then
    echo "brc failed its version check" >&2
    exit 1
fi
# Publish on the same filesystem. GNU mv -n may silently skip a racing destination.
mv -Tn -- "$tmp/kit" "$dest"
[ ! -d "$tmp/kit" ] || { echo "choose a new directory" >&2; exit 2; }
printf '%s\n' "$version"
printf 'Open %s/START.md to get started.\n' "$dest"
