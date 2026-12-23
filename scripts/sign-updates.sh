#!/usr/bin/env bash
# Signs the files an installed app updates itself with, and writes latest.json for them.
# Usage: TAURI_SIGNING_PRIVATE_KEY=... TAURI_SIGNING_PRIVATE_KEY_PASSWORD=... scripts/sign-updates.sh <tag> <folder> [public key file]
#   The folder has openSkydive-macOS.app.tar.gz and openSkydive-Windows-setup.exe. Needs node_modules (npm ci).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
tag="$1"
folder="$2"
: "${TAURI_SIGNING_PRIVATE_KEY:?is not set: the update key (docs/building.md)}"
for file in openSkydive-macOS.app.tar.gz openSkydive-Windows-setup.exe; do
  "$ROOT/node_modules/.bin/tauri" signer sign --app-version "${tag#v}" "$folder/$file" >/dev/null
done
python3 "$ROOT/scripts/update_manifest.py" "$tag" "$folder" --key "${3:-$ROOT/src-tauri/update-key.pub}"
