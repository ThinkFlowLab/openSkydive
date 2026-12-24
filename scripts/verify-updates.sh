#!/usr/bin/env bash
# Verify both files with the signatures the app will read from latest.json, before uploading the manifest.
# Usage: scripts/verify-updates.sh <folder> [public key file]. Needs jq and minisign on Linux.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
folder="$1"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
base64 -d <"${2:-$ROOT/src-tauri/update-key.pub}" >"$work/key.pub"
verify_file() {
  jq -er --arg platform "$1" '.platforms[$platform].signature' "$folder/latest.json" |
    base64 -d >"$work/file.minisig" || return 1
  minisign -Vq -p "$work/key.pub" -x "$work/file.minisig" -m "$folder/$2"
}
verify_file darwin-aarch64 openSkydive-macOS.app.tar.gz || exit 1
verify_file windows-x86_64 openSkydive-Windows-setup.exe || exit 1
