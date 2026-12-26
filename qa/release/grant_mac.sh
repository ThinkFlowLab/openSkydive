#!/usr/bin/env bash
# Turns on Accessibility and Screen Recording for the driver's helper built in a computer-use checkout.
# Usage: qa/release/grant_mac.sh <computer-use checkout>. It writes the system's own permission list: GitHub's Macs only.
set -euo pipefail
[ -n "${GITHUB_ACTIONS:-}" ] || { echo "qa/release/grant_mac.sh changes the Mac's permissions: run it in CI only." >&2; exit 2; }
helper="$1/os_adapter/macos/.build/Jiuwen CUA.app"
list="/Library/Application Support/com.apple.TCC/TCC.db"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

requirement="$(codesign -d -r- "$helper" 2>/dev/null | sed -n 's/^#* *designated => //p')"
[ -n "$requirement" ] || { echo "no signature on $helper" >&2; exit 1; }
csreq -r="$requirement" -b "$work/requirement"
code="$(xxd -p "$work/requirement" | tr -d '\n')"
for service in kTCCServiceAccessibility kTCCServicePostEvent kTCCServiceScreenCapture; do
  sudo sqlite3 "$list" "DELETE FROM access WHERE service = '$service' AND client = 'com.openjiuwen.cua';
    INSERT INTO access (service, client, client_type, auth_value, auth_reason, auth_version, csreq,
                        indirect_object_identifier_type, indirect_object_identifier, flags, last_modified)
    VALUES ('$service', 'com.openjiuwen.cua', 0, 2, 4, 1, X'$code', 0, 'UNUSED', 0, strftime('%s', 'now'));"
done
sudo killall tccd || true
killall tccd || true
