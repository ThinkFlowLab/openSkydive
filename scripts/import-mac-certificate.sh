#!/usr/bin/env bash
# Puts the Mac signing certificate into a new keychain that codesign can use, and prints the certificate's SHA-1.
# Usage: MAC_CERT_PASSWORD=... scripts/import-mac-certificate.sh <certificate.p12> <new keychain>
set -euo pipefail
certificate="$1"
keychain="$2"
: "${MAC_CERT_PASSWORD:?is not set: the password of $certificate}"
lock="$(/usr/bin/openssl rand -hex 24)"
security create-keychain -p "$lock" "$keychain"
security set-keychain-settings -t 3600 "$keychain"
security unlock-keychain -p "$lock" "$keychain"
security import "$certificate" -k "$keychain" -P "$MAC_CERT_PASSWORD" -T /usr/bin/codesign >/dev/null
security set-key-partition-list -S apple-tool:,apple: -s -k "$lock" "$keychain" >/dev/null
# On GitHub's Macs codesign found the identity only with its keychain on the search list (2026-12-23). A person's own
# list is left alone.
if [ -n "${GITHUB_ACTIONS:-}" ]; then
  security list-keychains -d user -s "$keychain" "$HOME/Library/Keychains/login.keychain-db"
fi
# Not `find-identity -v`: a certificate its owner made is not one macOS trusts, and signing does not need that.
security find-identity -p codesigning "$keychain" | sed -n 's/^ *1) \([0-9A-F]\{40\}\) .*/\1/p' | head -n 1
