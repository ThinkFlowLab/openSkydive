#!/usr/bin/env bash
# The installed Mac app updates itself to the new build. Both are signed with one certificate made here.
# Usage: qa/update/in-app-macos.sh <new build.dmg> <key folder of build-test-app.sh>. Replaces the installed app: CI only.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
[ -n "${GITHUB_ACTIONS:-}" ] || { echo "qa/update/in-app-macos.sh replaces the installed app: run it in CI only." >&2; exit 2; }
work="$(mktemp -d)"
app=/Applications/openSkydive.app
program="$app/Contents/MacOS/openskydive"
export MAC_CERT_PASSWORD=test TAURI_SIGNING_PRIVATE_KEY_PASSWORD=test
MAC_CERT_SHA1="$("$ROOT/scripts/throwaway-mac-certificate.sh" "$work/cert.p12")"
MAC_CERT_P12="$(base64 -i "$work/cert.p12")"
TAURI_SIGNING_PRIVATE_KEY="$(cat "$2/key")"
export MAC_CERT_SHA1 MAC_CERT_P12 TAURI_SIGNING_PRIVATE_KEY

mkdir "$work/release" "$work/new"
"$ROOT/scripts/sign-mac-release.sh" "$1" "$work/release"
echo "not used on a Mac" >"$work/release/openSkydive-Windows-setup.exe"
"$ROOT/scripts/sign-updates.sh" "v$(node -p "require('$ROOT/src-tauri/tauri.conf.json').version")" "$work/release"
tar -xzf "$work/release/openSkydive-macOS.app.tar.gz" -C "$work/new"

rm -rf "$app"
ditto "$work/new/openSkydive.app" "$app"
cp "$ROOT/src-tauri/target/release/openskydive" "$program"
other=Contents/Resources/bridge/openskydive_bridge/doctor.py
echo "# an older version" >>"$app/$other"
MAC_SIGN_KEYCHAIN="$work/sign.keychain-db"
MAC_SIGN_IDENTITY="$("$ROOT/scripts/import-mac-certificate.sh" "$work/cert.p12" "$MAC_SIGN_KEYCHAIN")"
export MAC_SIGN_IDENTITY MAC_SIGN_KEYCHAIN
"$ROOT/scripts/sign-mac.sh" "$app"

python3 "$ROOT/qa/update/in_app.py" "$program" "$work/release" "$work/new/openSkydive.app/Contents/MacOS/openskydive" \
  "$app/$other" "$work/new/openSkydive.app/$other"
codesign --verify --strict "$app"
