#!/usr/bin/env bash
# Signs the app in a built disk image with the release certificate. Writes the disk image again, and the archive an
# installed app updates itself with, as openSkydive-macOS.dmg and openSkydive-macOS.app.tar.gz.
# Usage: MAC_CERT_P12=<base64> MAC_CERT_PASSWORD=... scripts/sign-mac-release.sh <built.dmg> <out folder>
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
built="$1"
out="$2"
: "${MAC_CERT_P12:?is not set: the certificate, base64 (docs/building.md)}"
work="$(mktemp -d)"
keychain="$work/sign.keychain-db"
cleanup() {
  hdiutil detach -quiet "$work/image" 2>/dev/null || true
  security delete-keychain "$keychain" 2>/dev/null || true
  rm -rf "$work"
}
trap cleanup EXIT

mkdir "$work/image"
hdiutil attach -quiet -nobrowse -readonly -noautoopen -mountpoint "$work/image" "$built"
ditto "$work/image/openSkydive.app" "$work/openSkydive.app"
hdiutil detach -quiet "$work/image"

(umask 077 && printf '%s' "$MAC_CERT_P12" | base64 --decode >"$work/certificate.p12")
MAC_SIGN_IDENTITY="$("$ROOT/scripts/import-mac-certificate.sh" "$work/certificate.p12" "$keychain")"
export MAC_SIGN_IDENTITY MAC_SIGN_KEYCHAIN="$keychain"
"$ROOT/scripts/sign-mac.sh" "$work/openSkydive.app"
"$ROOT/scripts/make-dmg.sh" "$work/openSkydive.app" "$out/openSkydive-macOS.dmg"
# Without COPYFILE_DISABLE tar adds ._ files, which the app's signature does not cover.
COPYFILE_DISABLE=1 tar -czf "$out/openSkydive-macOS.app.tar.gz" -C "$work" openSkydive.app
