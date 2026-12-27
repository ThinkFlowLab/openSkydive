#!/usr/bin/env bash
set -euo pipefail

case "$RUNNER_OS" in
  Linux)
    export DEMO_BROWSER_NO_SANDBOX=1
    exec xvfb-run -a -s "-screen 0 1920x1080x24 +extension Composite" dbus-run-session -- sh -ec \
      'openbox & sleep 1; exec "$@"' sh "$@"
    ;;
  macOS)
    # The hosted shell has permission to capture the screen and control apps.
    export COMPUTER_USE_MACOS_DRIVER=parent
    export DEMO_BROWSER="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    exec "$@"
    ;;
  Windows) exec "$@" ;;
  *) echo "Unsupported runner: $RUNNER_OS" >&2; exit 2 ;;
esac
