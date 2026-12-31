#!/usr/bin/env bash
# Installs a built openSkydive .deb with apt, or unpacks the archive, as a user does, checks what the installed app runs,
# and removes it.
# Usage: scripts/check-linux-install.sh path/to/openSkydive.deb|path/to/openSkydive.tar.xz
# Needs an X display (DISPLAY; xvfb-run in CI), and for the .deb sudo (asks for your password twice: install, remove).
# It installs and then removes the .deb: if openSkydive was already installed, it is removed afterwards.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
download="$(realpath "$1")"
step() { printf '\n== %s\n' "$*"; }

install_deb() {
  pkg="$(dpkg-deb -f "$download" Package)"
  step "Install $pkg $(dpkg-deb -f "$download" Version) ($(dpkg-deb -f "$download" Architecture)) with apt"
  dpkg-deb -f "$download" Depends
  sudo apt-get install -y "$download"
  dpkg -s "$pkg" | grep -E '^(Status|Version):'
  bridge="$(dpkg -L "$pkg" | grep -E '^/usr/lib/[^/]+/bridge$' | head -n 1)"
  app="$(dpkg -L "$pkg" | grep -E '^/usr/bin/[^/]+$' | head -n 1)"
}

unpack_archive() {
  step "Unpack $(basename "$download")"
  folder="$(mktemp -d)"
  tar -xf "$download" -C "$folder"
  bridge="$folder/openSkydive/lib/openSkydive/bridge"
  app="$folder/openSkydive/bin/openskydive"
}

remove_deb() {
  step "Remove $pkg with apt"
  sudo apt-get remove -y "$pkg"
  for path in "$helper" "$app" "$bridge/openskydive_bridge"; do
    [ ! -e "$path" ] || { echo "still there after removal: $path" >&2; exit 1; }
  done
  dpkg -s "$pkg" 2>/dev/null | grep -E '^Status:' || echo "Status: not installed"
}

case "$download" in
  *.deb) install_deb ;;
  *.tar.xz) unpack_archive ;;
  *) echo "Not a .deb or a .tar.xz: $download" >&2; exit 2 ;;
esac
helper="$bridge/screen-stream-linux/openskydive-screen-stream"
echo "app: $app"
echo "bridge: $bridge"

step "The screen stream helper is installed as a program"
test -x "$helper" || { echo "missing or not executable: $helper" >&2; exit 1; }
ls -l "$helper"
ldd "$helper" | grep -E 'not found' && { echo "the helper misses a library" >&2; exit 1; }

step "The installed runtime is complete, and its bridge runs the installed helper"
PYTHONPATH="$bridge" OPENSKYDIVE_CHECK_SCREEN_STREAM=1 "$bridge/runtime/bin/python3" -B -s "$ROOT/scripts/check_runtime.py"

step "The agent's desktop driver loads on the system python3 ($(/usr/bin/python3 -V 2>&1))"
driver="$(echo "$bridge"/runtime/lib/python3.*/site-packages/computer_use/_resources/os_adapter/linux/.build/runtime)"
/usr/bin/python3 -I "$ROOT/scripts/linux_driver_pythons.py" check "$driver"

step "The installed bridge streams a window and gets its first frame"
"$bridge/runtime/bin/python3" -B -s -E "$ROOT/scripts/check_linux_install.py" "$bridge"

step "The installed app's setup check reaches the bridge ($app --doctor; no model key here)"
report="$("$app" --doctor 2>&1)" || true
echo "$report"
grep -q "Agent runtime: ready" <<<"$report" || { echo "the app's setup check did not find the runtime ready" >&2; exit 1; }
checks="$("$app" --doctor --json 2>/dev/null)" || true
grep -q '"agent_runtime"' <<<"$checks" || { echo "the setup check printed no JSON" >&2; exit 1; }
if grep -q '"linux_packages"' <<<"$checks"; then echo "something that the agent needs of this system is missing" >&2; exit 1; fi

step "The installed app starts and keeps running for 15 s"
log="$(mktemp)"
"$app" >"$log" 2>&1 &
started=$!
sleep 15
if kill -0 "$started" 2>/dev/null; then
  echo "still running after 15 s (pid $started)"
  pgrep -a -P "$started" || true
  kill "$started"
  wait "$started" 2>/dev/null || true
  tail -n 20 "$log"
else
  wait "$started" && code=0 || code=$?
  tail -n 40 "$log"
  echo "the app exited within 15 s (exit $code)" >&2
  exit 1
fi

case "$download" in
  *.deb) remove_deb ;;
  *) rm -rf "$folder" ;;
esac
echo
echo "Installed, checked and removed: $download"
