#!/usr/bin/env bash
# The installed Windows app updates itself to the new build (Git Bash).
# Usage: qa/update/in-app-windows.sh <new build setup.exe> <key folder of build-test-app.sh>. Installs the app: CI only.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
[ -n "${GITHUB_ACTIONS:-}" ] || { echo "qa/update/in-app-windows.sh installs the app: run it in CI only." >&2; exit 2; }
work="$(mktemp -d)"
program="$(cygpath "$LOCALAPPDATA")/openSkydive/openskydive.exe"
export TAURI_SIGNING_PRIVATE_KEY_PASSWORD=test
TAURI_SIGNING_PRIVATE_KEY="$(cat "$2/key")"
export TAURI_SIGNING_PRIVATE_KEY

mkdir "$work/release"
cp "$1" "$work/release/openSkydive-Windows-setup.exe"
echo "not used on Windows" >"$work/release/openSkydive-macOS.app.tar.gz"
"$ROOT/scripts/sign-updates.sh" "v$(node -p "require('./src-tauri/tauri.conf.json').version")" "$work/release"

# Git Bash would turn /S into a path.
MSYS_NO_PATHCONV=1 "$work/release/openSkydive-Windows-setup.exe" /S
other="$(dirname "$program")/bridge/openskydive_bridge/doctor.py"
cp "$other" "$work/doctor-release.py"
echo "# an older version" >>"$other"
cp "$program" "$work/openskydive-release.exe"
cp "$ROOT/src-tauri/target/release/openskydive.exe" "$program"
python3 "$ROOT/qa/update/in_app.py" "$(cygpath -w "$program")" "$(cygpath -w "$work/release")" "$(cygpath -w "$work/openskydive-release.exe")" \
  "$(cygpath -w "$other")" "$(cygpath -w "$work/doctor-release.py")"
