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

# On GitHub's Macs hdiutil sometimes fails, and it can hang. Each try is ended after a time and prints what went wrong.
hdiutil_step() { # <verb> <arguments>
  local try
  for try in 1 2 3; do
    perl -e 'alarm shift; exec @ARGV' "${HDIUTIL_LIMIT_S:-600}" hdiutil "$@" && return
    echo "hdiutil $1: try $try failed" >&2
    sleep "${HDIUTIL_PAUSE_S:-10}"
  done
  echo "hdiutil $1 failed 3 times" >&2
  return 1
}

# Two steps: hdiutil create leaves hundreds of MB of unused space in a compressed image, and convert does not. -ov
# replaces what a failed try left.
hdiutil_step create -ov -volname openSkydive -srcfolder "$stage" -format UDRO "$uncompressed/image.dmg"
hdiutil_step convert -ov "$uncompressed/image.dmg" -format ULMO -o "$dmg"
