"""Check foreground window and process IDs in a disposable X11 session."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from openskydive_bridge.app_switch import for_platform
from openskydive_bridge.computer_media import settled
from tests.live_desktop import hosted
from tests.live_switch import request_switch
from tests.test_local_answers import Told

PLATFORM = sys.platform
Identity = tuple[int, int]


def active() -> Identity | None:
    try:
        window = subprocess.check_output(["xdotool", "getactivewindow"], text=True, timeout=2).strip()
        pid = subprocess.check_output(["xdotool", "getwindowpid", window], text=True, timeout=2)
        return int(window), int(pid)
    except subprocess.CalledProcessError:
        return None


def current(program: str) -> bool:
    selected = active()
    return selected is not None and Path(f"/proc/{selected[1]}/exe").readlink().name.casefold() == program


async def check(words: str, initial: Identity, expected: Identity) -> None:
    assert active() == initial and initial != expected
    trial = Told()
    trial.session.use_switch(for_platform(PLATFORM))
    await request_switch(trial, words)
    assert not trial.planner.queries and not trial.desktop.calls
    assert active() == expected
    print("Verified foreground process and window for", words)


@pytest.mark.asyncio
async def test_switch_between_x11_apps() -> None:
    if PLATFORM != "linux" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Linux run")
    subprocess.run(["thunar", str(Path.home())], check=True, timeout=5)
    assert settled(lambda: current("thunar"))
    folder = active()
    with subprocess.Popen(["zenity", "--info", "--text=Switch trial"]) as message:
        try:
            assert settled(lambda: current("zenity"))
            dialog = active()
            assert folder and dialog
            await check("switch to Thunar", dialog, folder)
            await check("切换到Zenity", folder, dialog)
        finally:
            message.kill()
