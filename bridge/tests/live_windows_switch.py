"""Verify the foreground process and window on a disposable Windows desktop."""

import os
import sys
import tempfile
from pathlib import Path

import pytest

from openskydive_bridge import app_switch, driver_patches, foreground, window_size
from openskydive_bridge.computer_media import settled
from tests.live_desktop import hosted
from tests.live_switch import request_switch
from tests.test_local_answers import Told

PLATFORM = sys.platform


def active_app(view: foreground.WindowsShow, name: str) -> bool:
    target = view.named_window(name)
    return target is not None and foreground.WindowsFront().identity() == target


def shown(view: foreground.WindowsShow, name: str) -> bool:
    """Windows can leave a program it has just opened behind the window in front."""
    if settled(lambda: active_app(view, name)):
        return True
    target = view.named_window(name)
    return target is not None and view.bring(target[1], lambda: view.named_window(name) == target)


def activation_report(view: foreground.WindowsShow, app: str) -> str:
    windows = [(handle, foreground._class_name(view._user32, handle), program) for handle, _, program in view._listed()]
    return f"{app} did not activate. Target {view.named_window(app)}, foreground {view.active()}, windows {windows}"


@pytest.mark.asyncio
async def test_windows_switch() -> None:
    if PLATFORM != "win32" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Windows session")
    assert driver_patches.offers_bring_forward(), "requires the Windows activation helper"
    view = foreground.app_shower(PLATFORM)
    assert isinstance(view, foreground.WindowsShow)
    resolve_windows = app_switch.for_platform(PLATFORM)
    assert resolve_windows
    with tempfile.TemporaryDirectory() as folder:
        note = Path(folder) / "switch.txt"
        note.write_text("test")
        os.startfile(folder)
        assert shown(view, "Explorer"), activation_report(view, "Explorer")
        os.startfile(str(note))
        assert shown(view, "Notepad"), activation_report(view, "Notepad")
        for words, app, start in (("switch to Explorer", "Explorer", "Notepad"), ("切换到Notepad", "Notepad", "Explorer")):
            assert active_app(view, start)
            target = view.named_window(app)
            assert target is not None and target != view.active()
            trial = Told()
            trial.session.use_switch(resolve_windows)
            await request_switch(trial, words)
            assert not trial.planner.queries and not trial.desktop.calls
            assert foreground.WindowsFront().identity() == target
            print("Verified foreground process and window for", words)
        resize = window_size.for_platform(PLATFORM)
        for words, app, start in (("next window", "Explorer", "Notepad"), ("下一个窗口", "Notepad", "Explorer")):
            assert active_app(view, start) and settled(lambda: view.next_window() == view.named_window(app)), activation_report(view, app)
            trial = Told()
            trial.session.use_window_size(resize)
            await request_switch(trial, words)
            assert not trial.planner.queries and not trial.desktop.calls
            assert active_app(view, app), activation_report(view, app)
            print("Verified foreground process and window for", words)
