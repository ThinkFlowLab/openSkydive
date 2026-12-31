#!/usr/bin/env bash
# Checks the archive on a distribution without apt, with only the packages that docs/linux.md tells its users to install.
# Usage, as root in a throwaway container: scripts/check-linux-archive.sh dnf|pacman|zypper path/to/openSkydive.tar.xz
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
manager="$1"
archive="$2"
read -ra install <<<"$(grep -m 1 "^sudo $manager " "$ROOT/docs/linux.md" | cut -d ' ' -f 2-)"
# The last package is the test's own: a virtual display.
case "$manager" in
  dnf) dnf -y "${install[@]:1}" xorg-x11-server-Xvfb ;;
  zypper) zypper --non-interactive "${install[@]:1}" xorg-x11-server-Xvfb ;;
  pacman) "${install[@]}" --noconfirm xorg-server-xvfb ;;
esac
Xvfb :99 -screen 0 1920x1080x24 &
trap 'kill %1' EXIT
export DISPLAY=:99
for _ in {1..50}; do [ ! -e /tmp/.X11-unix/X99 ] || break; sleep 0.1; done
"$ROOT/scripts/check-linux-install.sh" "$archive"
