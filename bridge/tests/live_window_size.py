"""Check the size of the Notepad window from the hosted switching trial."""

import os
import sys

import pytest

from openskydive_bridge import foreground, window_size
from openskydive_bridge.computer_media import settled
from tests.live_desktop import hosted
from tests.live_switch import request_switch
from tests.test_local_answers import Told

CASES = (
    ("maximize", "maximize this window", "最大化当前窗口"),
    ("restore", "restore this window", "还原窗口"),
    ("minimize", "minimize this", "最小化"),
)


def verified(view: foreground.WindowsShow, target: tuple[int, int], kind: str) -> bool:
    if view.named_window("Notepad") != target:
        return False
    user = view._user32
    return (bool(user.IsIconic(target[1])) == (kind == "minimize")
            and bool(user.IsZoomed(target[1])) == (kind == "maximize"))


@pytest.mark.asyncio
async def test_window_size() -> None:
    if not hosted(os.environ) or sys.platform != "win32":
        raise RuntimeError("requires a manual hosted Windows login")
    view = foreground.app_shower(sys.platform)
    assert isinstance(view, foreground.WindowsShow)
    target = view.named_window("Notepad")
    assert target is not None
    resize = window_size.for_platform(sys.platform)
    assert resize is not None
    for language in (1, 2):
        assert view.bring(target[1], lambda: view.named_window("Notepad") == target)
        assert settled(lambda: view.active() == target)
        if view._user32.IsZoomed(target[1]):
            view._user32.ShowWindow(target[1], foreground.SW_RESTORE)
        assert settled(lambda: verified(view, target, "restore"))
        for case in CASES:
            assert view.active() == target
            trial = Told()
            trial.session.use_window_size(resize)
            await request_switch(trial, case[language])
            assert not trial.planner.queries and not trial.desktop.calls
            assert verified(view, target, case[0])
            print("Verified window, process, size and zero planner calls for", case[language])
        restore = ("restore the window", "还原窗口")[language - 1]
        trial = Told()
        trial.session.use_window_size(resize)
        await request_switch(trial, restore)
        assert len(trial.planner.queries) == 1 and trial.planner.queries[0].endswith(restore)
        assert view._user32.IsIconic(target[1])
        print("Verified one planner handoff for a minimized window and", restore)
