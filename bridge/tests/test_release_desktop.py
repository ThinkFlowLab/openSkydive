import subprocess
import sys
from pathlib import Path

import pytest

DESKTOP = Path(__file__).resolve().parents[2] / "qa/release/desktop.sh"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Uses POSIX shell stand-ins")


def launch(system: str, folder: Path) -> subprocess.CompletedProcess[str]:
    env = {"RUNNER_OS": system, "PATH": f"{folder}:/usr/bin:/bin"}
    return subprocess.run(
        ["bash", str(DESKTOP), "bash", "-c",
         'echo "$1 $COMPUTER_USE_MACOS_DRIVER $DEMO_BROWSER $DEMO_BROWSER_NO_SANDBOX" ; exit 23', "_", "two words"],
        capture_output=True, text=True, env=env, timeout=5,
    )


def test_mac_uses_the_runner_permissions_and_chrome(tmp_path: Path) -> None:
    result = launch("macOS", tmp_path)
    assert result.returncode == 23
    assert result.stdout.strip() == "two words parent /Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def test_linux_opens_a_private_display_and_returns_the_command_failure(tmp_path: Path) -> None:
    for name, script in {
        "xvfb-run": 'echo "$1 $2 $3"; shift 3; exec "$@"',
        "dbus-run-session": 'test "$1" = -- || exit 1; shift; exec "$@"',
        "openbox": "exit 0",
        "sleep": "exit 0",
    }.items():
        program = tmp_path / name
        program.write_text(f"#!/bin/sh\n{script}\n")
        program.chmod(0o755)
    result = launch("Linux", tmp_path)
    assert result.returncode == 23
    assert result.stdout.splitlines() == ["-a -s -screen 0 1920x1080x24 +extension Composite", "two words   1"]


def test_windows_uses_the_signed_in_desktop(tmp_path: Path) -> None:
    result = launch("Windows", tmp_path)
    assert result.returncode == 23
    assert result.stdout.strip() == "two words"
