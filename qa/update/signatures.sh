#!/usr/bin/env bash
# Signs two stand-in update files with a key made here, as a release does, and checks that minisign accepts them, and
# refuses one with a changed byte.
# Usage: qa/update/signatures.sh. Needs node_modules (npm ci) and minisign.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fail() { echo "FAILED: $*" >&2; exit 1; }
export TAURI_SIGNING_PRIVATE_KEY_PASSWORD=test
"$ROOT/node_modules/.bin/tauri" signer generate --ci -p test -w "$work/key" >/dev/null
TAURI_SIGNING_PRIVATE_KEY="$(cat "$work/key")"
export TAURI_SIGNING_PRIVATE_KEY
base64 -d "$work/key.pub" >"$work/minisign.pub"
mkdir "$work/release"
for file in openSkydive-macOS.app.tar.gz openSkydive-Windows-setup.exe; do head -c 100000 /dev/urandom >"$work/release/$file"; done
"$ROOT/scripts/sign-updates.sh" "v$(node -p "require('$ROOT/src-tauri/tauri.conf.json').version")" "$work/release" "$work/key.pub"
for file in openSkydive-macOS.app.tar.gz openSkydive-Windows-setup.exe; do
  base64 -d "$work/release/$file.sig" >"$work/$file.minisig"
  minisign -Vq -p "$work/minisign.pub" -x "$work/$file.minisig" -m "$work/release/$file" || fail "$file: its signature is refused"
  printf x >>"$work/release/$file"
  if minisign -Vq -p "$work/minisign.pub" -x "$work/$file.minisig" -m "$work/release/$file" 2>/dev/null; then
    fail "$file: a changed file is accepted"
  fi
done
echo "The signatures are accepted, and a changed file is refused."
