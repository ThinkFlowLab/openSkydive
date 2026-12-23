#!/usr/bin/env bash
# Signs openSkydive.app and the two helpers in it with one certificate, so that macOS takes the next release for the
# same app and keeps its permissions and saved keys. Run it on a finished app: it changes nothing but signatures and
# the driver's file lists.
# Usage: MAC_SIGN_IDENTITY=<sha1> MAC_SIGN_KEYCHAIN=<keychain> scripts/sign-mac.sh <openSkydive.app>
#   Both values come from scripts/import-mac-certificate.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
app="$1"
: "${MAC_SIGN_IDENTITY:?is not set: the certificate to sign with (scripts/import-mac-certificate.sh prints it)}"
: "${MAC_SIGN_KEYCHAIN:?is not set: the keychain that has the certificate}"

# No hardened runtime: it would need entitlements for the microphone and for the runtime's own libraries.
sign() { # <bundle> <identifier>
  codesign --force --sign "$MAC_SIGN_IDENTITY" --keychain "$MAC_SIGN_KEYCHAIN" --identifier "$2" "$1"
}

resources="$(echo "$app"/Contents/Resources/bridge/runtime/lib/python3.*/site-packages/computer_use/_resources)"
[ -d "$resources" ] || { echo "$app has no bundled agent: $resources" >&2; exit 1; }
helper="$resources/os_adapter/macos/.build/Jiuwen CUA.app"
stream="$app/Contents/Helpers/OpenSkydiveScreenStream.app"

# Inside out: the app's signature covers the helpers and the lists.
sign "$helper" com.openjiuwen.cua
python3 "$ROOT/scripts/helper_hashes.py" "$resources"
sign "$stream" dev.thinkflowlab.openskydive.capture
sign "$app" dev.thinkflowlab.openskydive

for bundle in "$helper" "$stream" "$app"; do
  codesign --verify --strict "$bundle"
  codesign -d -r- "$bundle" 2>/dev/null
done
