#!/usr/bin/env bash
# Makes a Mac signing certificate for a test, valid for two days, and prints its SHA-1. A release is signed with the maintainers' own
# (docs/building.md).
# Usage: MAC_CERT_PASSWORD=... scripts/throwaway-mac-certificate.sh <new certificate.p12>
set -euo pipefail
: "${MAC_CERT_PASSWORD:?is not set: the password to give the certificate}"
export MAC_CERT_PASSWORD
folder="$(mktemp -d)"
trap 'rm -rf "$folder"' EXIT
/usr/bin/openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 2 -subj "/CN=openSkydive test, not a release" \
  -addext "basicConstraints=critical,CA:false" -addext "keyUsage=critical,digitalSignature" \
  -addext "extendedKeyUsage=critical,codeSigning" -keyout "$folder/key.pem" -out "$folder/cert.pem" 2>/dev/null
/usr/bin/openssl pkcs12 -export -passout env:MAC_CERT_PASSWORD -inkey "$folder/key.pem" -in "$folder/cert.pem" -out "$1"
/usr/bin/openssl x509 -in "$folder/cert.pem" -noout -fingerprint -sha1 | sed 's/.*=//; s/://g'
