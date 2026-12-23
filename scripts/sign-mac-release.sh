#!/usr/bin/env bash
# Signs the app in a built disk image with the release certificate and makes the disk image again.
# Usage: MAC_CERT_P12=<base64> MAC_CERT_PASSWORD=... scripts/sign-mac-release.sh <built.dmg> <signed.dmg>
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
built="$1"
signed="$2"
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
"$ROOT/scripts/make-dmg.sh" "$work/openSkydive.app" "$signed"
