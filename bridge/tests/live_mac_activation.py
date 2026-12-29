"""Bring a real Chrome with one app-style window forward on a disposable Mac: it must open no other window."""

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest

from openskydive_bridge.computer_media import settled
from openskydive_bridge.foreground import MacForeground, MacShow
from openskydive_bridge.instant import _mac_front_window
from tests.live_desktop import hosted
from tests.live_switch import prepare_apps

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def shown(pid: int) -> int:
    window = _mac_front_window(pid)
    return 0 if window is None else window[3]


@pytest.mark.parametrize("bring", [lambda pid: MacShow()("Google Chrome"), lambda pid: MacForeground().bring_back(pid)],
                         ids=["show", "bring back"])
def test_chrome_opens_no_window_when_it_comes_forward(bring: Callable[[int], bool], caplog) -> None:
    caplog.set_level("INFO")  # what the script answered
    if sys.platform != "darwin" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Mac session")
    front = MacForeground()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        chrome = subprocess.Popen([CHROME, f"--user-data-dir={folder}/profile", "--no-first-run", "--no-default-browser-check",
                                   "--use-mock-keychain", "--app=data:text/html,hello"], stderr=subprocess.DEVNULL)
        try:
            assert any(settled(lambda: shown(chrome.pid) == 1) for _ in range(10)), "Chrome showed no window"
            for _ in range(5):
                prepare_apps(Path(folder), front)
                assert bring(chrome.pid) and settled(lambda: front.front() == chrome.pid)
                assert not settled(lambda: shown(chrome.pid) != 1), "Chrome opened a window"
        finally:
            chrome.terminate()
            chrome.wait(10)
