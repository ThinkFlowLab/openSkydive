"""Verify the foreground process and window on a disposable Windows desktop."""

import os
import sys
import tempfile
import subprocess
import time
from pathlib import Path

import pytest

from openskydive_bridge import app_switch, driver_patches, foreground
from openskydive_bridge.computer_media import settled
from tests.live_desktop import hosted
from tests.live_switch import request_switch
from tests.test_local_answers import Told

PLATFORM = sys.platform


def active_app(view: foreground.WindowsShow, name: str) -> bool:
    target = view.named_window(name)
    return target is not None and foreground.WindowsFront().identity() == target


def activation_report(view: foreground.WindowsShow, app: str) -> str:
    windows = [(handle, foreground._class_name(view._user32, handle), program) for handle, _, program in view._listed()]
    return f"{app} did not activate. Target {view.named_window(app)}, foreground {view.active()}, windows {windows}"


@pytest.mark.asyncio
async def test_windows_switch(monkeypatch) -> None:
    if PLATFORM != "win32" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Windows session")
    assert driver_patches.offers_bring_forward(), "requires the Windows activation helper"
    original = subprocess.Popen

    class Measured(original):
        def __init__(self, *args, **kwargs):
            self.start = time.monotonic()
            super().__init__(*args, **kwargs)
            print("Startup seconds", time.monotonic()-self.start)

        def kill(self):
            print("Before kill", time.monotonic()-self.start, "exit", self.poll())
            super().kill()

    monkeypatch.setattr(subprocess, "Popen", Measured)
    view = foreground.app_shower(PLATFORM)
    assert isinstance(view, foreground.WindowsShow)
    resolve_windows = app_switch.for_platform(PLATFORM)
    assert resolve_windows
    with tempfile.TemporaryDirectory() as folder:
        note = Path(folder) / "switch.txt"
        note.write_text("test")
        os.startfile(folder)
        assert settled(lambda: active_app(view, "Explorer")), activation_report(view, "Explorer")
        os.startfile(str(note))
        assert settled(lambda: active_app(view, "Notepad")), activation_report(view, "Notepad")
        for words, app, start in (("switch to Explorer", "Explorer", "Notepad"), ("切换到Notepad", "Notepad", "Explorer")):
            assert active_app(view, start)
            target = view.named_window(app)
            assert target is not None and target != view.active()
            trial = Told()
            trial.session.use_switch(resolve_windows)
            before = time.monotonic()
            try:
                await request_switch(trial, words)
            finally:
                print("Switch seconds", words, time.monotonic()-before, activation_report(view, app))
            assert not trial.planner.queries and not trial.desktop.calls
            assert foreground.WindowsFront().identity() == target
            print("Verified foreground process and window for", words)
