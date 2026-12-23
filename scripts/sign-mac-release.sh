#!/usr/bin/env bash
# Signs the app in a built disk image with the release certificate and makes the disk image again.
# Stops when the certificate is not the one MAC_CERT_SHA1 names: with another one every Mac user loses the permissions.
# Usage: MAC_CERT_P12=<base64> MAC_CERT_PASSWORD=... MAC_CERT_SHA1=... scripts/sign-mac-release.sh <built.dmg> <signed.dmg>
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
built="$1"
signed="$2"
: "${MAC_CERT_P12:?is not set: the certificate, base64 (docs/building.md)}"
: "${MAC_CERT_SHA1:?is not set: the SHA-1 of the certificate every release is signed with (docs/building.md)}"
work="$(mktemp -d)"
keychain="$work/sign.keychain-db"
cleanup() {
  hdiutil detach -quiet "$work/image" 2>/dev/null || true
  security delete-keychain "$keychain" 2>/dev/null || true
  rm -rf "$work"
}
trap cleanup EXIT

(umask 077 && printf '%s' "$MAC_CERT_P12" | base64 --decode >"$work/certificate.p12")
MAC_SIGN_IDENTITY="$("$ROOT/scripts/import-mac-certificate.sh" "$work/certificate.p12" "$keychain")"
[ "$MAC_SIGN_IDENTITY" = "$MAC_CERT_SHA1" ] || {
  echo "This is another certificate ($MAC_SIGN_IDENTITY) than releases are signed with ($MAC_CERT_SHA1)." >&2
  exit 1
}

mkdir "$work/image"
hdiutil attach -quiet -nobrowse -readonly -noautoopen -mountpoint "$work/image" "$built"
ditto "$work/image/openSkydive.app" "$work/openSkydive.app"
hdiutil detach -quiet "$work/image"

export MAC_SIGN_IDENTITY MAC_SIGN_KEYCHAIN="$keychain"
"$ROOT/scripts/sign-mac.sh" "$work/openSkydive.app"
"$ROOT/scripts/make-dmg.sh" "$work/openSkydive.app" "$signed"
