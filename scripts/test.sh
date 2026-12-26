#!/usr/bin/env bash
# Runs every test suite: overlay (TypeScript), core (Rust), bridge (Python), build scripts (Python).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.cargo/bin:$HOME/.local/opt/node/bin:$HOME/.local/bin:$PATH"
# generate_context! fails to compile when tauri.conf.json's frontendDist is missing; the tests never load it.
mkdir -p "$ROOT/dist"
# One command a line: set -e ignores a failure before the last && of a list.
cd "$ROOT"
npx tsc --noEmit
npx vitest run
cd "$ROOT/src-tauri"
cargo test --lib --test mcp_mode --test update --test install --test doctor --test one_copy --test chatgpt --quiet
cargo clippy --quiet -- -D warnings
cd "$ROOT/bridge"
PYTHON="$ROOT/bridge/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="$ROOT/bridge/.venv/Scripts/python.exe"  # where Windows has it
"$PYTHON" -m pytest -q
# The bridge's Python: the system's may be too old for the bridge code these tests import.
cd "$ROOT"
"$PYTHON" -m unittest discover -s scripts/tests
