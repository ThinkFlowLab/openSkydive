#!/usr/bin/env bash
# Checks that macOS keeps openSkydive's permissions and saved keys when a new build replaces the last release, both
# signed with one certificate, and that it does not when the certificate changes (else the check proves nothing).
# Usage: qa/update/macos.sh <last release.dmg> <new build.dmg>
# For GitHub's Macs only: it writes permissions into the system's own list, which a person's Mac does not allow, and
# replaces /Applications/openSkydive.app.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
[ -n "${GITHUB_ACTIONS:-}" ] || { echo "qa/update/macos.sh changes the Mac's permissions: run it in CI only." >&2; exit 2; }
work="$(mktemp -d)"
export MAC_CERT_PASSWORD=test
INSTALLED=/Applications/openSkydive.app
HELPER="Contents/Resources/bridge/runtime/lib/python3.12/site-packages/computer_use/_resources/os_adapter/macos/.build/Jiuwen CUA.app"
LIST="/Library/Application Support/com.apple.TCC/TCC.db"

fail() { echo "FAILED: $*" >&2; exit 1; }
requirement() { codesign -d -r- "$1" 2>/dev/null | sed -n 's/^#* *designated => //p'; }

install_app() { # <signed folder>
  rm -rf "$INSTALLED"
  hdiutil attach -quiet -nobrowse -readonly -noautoopen -mountpoint "$work/image" "$1/openSkydive-macOS.dmg"
  ditto "$work/image/openSkydive.app" "$INSTALLED"
  hdiutil detach -quiet "$work/image"
}

# What turning on Jiuwen CUA in System Settings stores for the installed app's helper.
grant() {
  local code service
  csreq -r="$(requirement "$INSTALLED/$HELPER")" -b "$work/requirement"
  code="$(xxd -p "$work/requirement" | tr -d '\n')"
  for service in kTCCServiceAccessibility kTCCServicePostEvent kTCCServiceScreenCapture; do
    sudo sqlite3 "$LIST" "DELETE FROM access WHERE service = '$service' AND client = 'com.openjiuwen.cua';
      INSERT INTO access (service, client, client_type, auth_value, auth_reason, auth_version, csreq,
                          indirect_object_identifier_type, indirect_object_identifier, flags, last_modified)
      VALUES ('$service', 'com.openjiuwen.cua', 0, 2, 4, 1, X'$code', 0, 'UNUSED', 0, strftime('%s', 'now'));"
  done
  sudo killall tccd || true
  killall tccd || true
}

permissions() { # <on|off> <when>
  local report
  report="$(perl -e 'alarm 180; exec @ARGV' "$INSTALLED/Contents/MacOS/openskydive" --doctor 2>&1 || true)"
  grep -E "^(ok|missing) +(Accessibility|Screen Recording):" <<<"$report" || fail "$2: no permission in the setup check: $report"
  [ "$(grep -cE "(Accessibility|Screen Recording): $1 for the agent's helper" <<<"$report")" = 2 ] ||
    fail "$2: both permissions should be $1"
}

mkdir "$work/image"
if [ "$1" = --install-only ]; then
  [ "${RUNNER_ENVIRONMENT:-}" = github-hosted ] || fail "Release tests require a GitHub-hosted Mac"
  install_app "$2"
  grant
  permissions on "installed release"
  exit 0
fi
for name in kept other; do
  "$ROOT/scripts/throwaway-mac-certificate.sh" "$work/$name.p12" >"$work/$name.sha1"
done
sign() { # <certificate> <dmg> <signed folder>
  MAC_CERT_P12="$(base64 -i "$work/$1.p12")" MAC_CERT_SHA1="$(cat "$work/$1.sha1")" "$ROOT/scripts/sign-mac-release.sh" "$2" "$work/$3" >/dev/null
}
sign kept "$1" old
sign kept "$2" new
sign other "$2" changed

echo "== The last release, with both permissions turned on"
install_app "$work/old"
grant
permissions on "before the update"
released="$(requirement "$INSTALLED")"
echo "== The new build, signed with another certificate"
install_app "$work/changed"
permissions off "after an update with another certificate"
echo "== The new build, signed with the same certificate"
install_app "$work/new"
permissions on "after the update"
# The microphone, speech recognition and saved keys go by the app's own identity.
[ "$(requirement "$INSTALLED")" = "$released" ] || fail "the new app is another app to macOS than the released one"

echo "== A key the last release saved"
items="$work/items.keychain-db"
security create-keychain -p test "$items"
security unlock-keychain -p test "$items"
stand_in() { # <certificate> <name>: a program with the app's identity, and other bytes than the next one
  local keychain="$work/$2.keychain-db" identity
  identity="$("$ROOT/scripts/import-mac-certificate.sh" "$work/$1.p12" "$keychain")"
  clang -Wno-deprecated-declarations -DBUILD="\"$2\"" -framework Security -framework CoreFoundation \
    -o "$work/$2" "$ROOT/qa/update/keychain.c"
  codesign --force --sign "$identity" --keychain "$keychain" --identifier dev.thinkflowlab.openskydive "$work/$2"
}
stand_in kept saved_by
stand_in kept next
stand_in other stranger
"$work/saved_by" save "$items" || fail "the key was not saved"
"$work/next" read "$items" || fail "the new build cannot read the key the last release saved"
if "$work/stranger" read "$items"; then fail "an app with another certificate read the key"; fi
echo "Permissions and saved keys outlive an update."
