#!/usr/bin/env bash
# Makes the drag-to-Applications disk image from a built openSkydive.app.
# Usage: scripts/make-dmg.sh <openSkydive.app> <image.dmg>
set -euo pipefail
app="$1"
dmg="$2"
stage="$(mktemp -d)"
uncompressed="$(mktemp -d)"
trap 'rm -rf "$stage" "$uncompressed"' EXIT
ditto "$app" "$stage/openSkydive.app"
ln -s /Applications "$stage/Applications"
mkdir -p "$(dirname "$dmg")"
rm -f "$dmg"
# Two steps: hdiutil create leaves hundreds of MB of unused space in a compressed image, and convert does not.
hdiutil create -quiet -volname openSkydive -srcfolder "$stage" -format UDRO "$uncompressed/image.dmg"
hdiutil convert -quiet "$uncompressed/image.dmg" -format ULMO -o "$dmg"
