"""Verify hiding a running editor on a disposable Mac."""

import os
import sys
import tempfile
from pathlib import Path

import pytest

from openskydive_bridge.app_hide import for_platform
from openskydive_bridge.app_switch import MacTarget, lookup
from openskydive_bridge.computer_media import settled
from openskydive_bridge.foreground import MacForeground
from tests.live_desktop import hosted
from tests.live_switch import prepare_apps, request_switch
from tests.test_local_answers import Told

PLATFORM = sys.platform


def behind(front: MacForeground, target: MacTarget) -> bool:
    current = front.front()
    return current is not None and current != target.pid and lookup("TextEdit") == target


@pytest.mark.asyncio
async def test_hide_app() -> None:
    if PLATFORM != "darwin" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Mac session")
    with tempfile.TemporaryDirectory() as folder:
        front = MacForeground()
        for words in ("hide TextEdit", "隐藏TextEdit"):
            prepare_apps(Path(folder), front)
            editor = lookup("TextEdit")
            assert editor is not None and front.front() == editor.pid
            trial = Told()
            trial.session.use_hide(for_platform(PLATFORM))
            await request_switch(trial, words)
            assert not trial.planner.queries and not trial.desktop.calls
            assert settled(lambda: behind(front, editor))
            print("Verified the same editor running behind another app for", words)
