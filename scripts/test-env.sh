#!/usr/bin/env bash
# Makes what scripts/test.sh needs, inside this checkout only: bridge/.venv, with the pinned computer-use driver in it,
# and node_modules. It opens nothing, builds no native helper and signs nothing, so the driver that openSkydive uses on
# this computer, and the permissions macOS keeps for it, stay as they are. For a git worktree, or a computer where the
# app is not to be set up again; scripts/start.sh sets up a checkout that runs the app.
# Usage: scripts/test-env.sh && scripts/test.sh
# Run it again after a change to the driver's commit, its patches or the bridge's requirements.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.local/opt/node/bin:$HOME/.local/bin:$PATH"
venv="$ROOT/bridge/.venv"
driver="$venv/computer-use"
patches() { python3 "$ROOT/scripts/computer_use_patches.py" "$@"; }

# Never an environment that something else uses: another checkout's, or one that start.sh made to run the app.
if [ -L "$venv" ] || [ -e "$venv/.openskydive-ready" ] || { [ -e "$venv" ] && [ ! -d "$driver" ]; }; then
  echo "bridge/.venv is a link or was not made by scripts/test-env.sh, so it is left as it is." >&2
  echo "Remove bridge/.venv (only the link, if it is one) and run this again for an environment of its own." >&2
  exit 1
fi

[ -d "$venv" ] || uv venv --python 3.12 "$venv"
[ -d "$driver/.git" ] || git init -q "$driver"
ref="$(patches ref)"
if [ "$(git -C "$driver" rev-parse -q --verify HEAD || true)" != "$ref" ]; then
  if git -C "$driver" rev-parse -q --verify HEAD >/dev/null; then patches restore "$driver"; fi
  git -C "$driver" fetch -q --depth 1 "$(sed -n 's/^repo=//p' "$ROOT/scripts/computer-use.ref")" "$ref"
  git -C "$driver" checkout -q FETCH_HEAD
fi
patches apply "$driver"
uv pip install --python "$venv" -e "$ROOT/bridge[dev,mcp,live]" -e "${driver}[agent]" \
  opentelemetry-exporter-otlp-proto-common
cd "$ROOT"
npm ci
echo "Ready for scripts/test.sh. No helper is built, so the test that lists the running apps says that it is skipped."
