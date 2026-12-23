#!/usr/bin/env bash
# Upgrades the last released .deb to a new build with apt while the last release runs, as a person does, and checks
# that every file is the new build's and that the app starts.
# Usage: xvfb-run -a qa/update/linux.sh <last release.deb> <new build.deb>. Needs sudo and an X display. CI only.
set -euo pipefail
old="$(realpath "$1")"
new="$(realpath "$2")"
package="$(dpkg-deb -f "$new" Package)"
fail() { echo "FAILED: $*" >&2; exit 1; }

starts() { # <name>: the installed app runs for 15 s; leaves it running as $app
  "$program" >"$1.log" 2>&1 &
  app=$!
  sleep 15
  kill -0 "$app" 2>/dev/null || { tail -n 30 "$1.log"; fail "the $1 app did not keep running"; }
}

sudo apt-get install -y -qq "$old" >/dev/null
program="$(dpkg -L "$package" | grep -E '^/usr/bin/[^/]+$' | head -n 1)"
echo "Installed $(dpkg-query -W "$package")"
starts released
# A nightly build has the last release's version number until the next one is set.
sudo apt-get install -y -qq --reinstall --allow-downgrades "$new" >/dev/null
kill "$app" 2>/dev/null || true
wait "$app" 2>/dev/null || true
echo "Upgraded to $(dpkg-query -W "$package")"

dpkg-deb --ctrl-tarfile "$new" | tar -xO ./md5sums | cmp - "/var/lib/dpkg/info/$package.md5sums" ||
  fail "the installed files are not the new build's"
changed="$(dpkg -V "$package")" || true
[ -z "$changed" ] || fail "files differ from the package: $changed"
report="$("$program" --doctor 2>&1)" || true
grep -q "Agent runtime: ready" <<<"$report" || fail "the setup check did not find the agent ready: $report"
starts new
kill "$app"
echo "The upgrade replaced every file, and the app starts."
