"""Move one hosted Notepad window and check its actual screen rectangle."""

import os
import sys

import pytest

from openskydive_bridge import foreground, window_size, window_tile
from openskydive_bridge.app_switch import Resolver
from openskydive_bridge.computer_media import settled
from tests.live_desktop import hosted
from tests.live_switch import request_switch
from tests.test_local_answers import Told


def observed(view: foreground.WindowsShow, target: tuple[int, int], box: window_tile.Box) -> bool:
    with window_tile.physical_pixels(view._user32):
        return (view.active() == target and view.named_window("Notepad") == target
                and window_tile.bounds(target[1]) == box)


def halves(area: window_tile.Box) -> tuple[window_tile.Box, window_tile.Box]:
    x, y, right, bottom = area
    middle = x + (right - x) // 2
    return (x, y, middle, bottom), (middle, y, right, bottom)


async def answer(move: Resolver, words: str) -> Told:
    trial = Told()
    trial.session.use_window_size(move)
    await request_switch(trial, words)
    assert not trial.desktop.calls
    return trial


@pytest.mark.asyncio
async def test_move_notepad() -> None:
    if not hosted(os.environ) or sys.platform != "win32":
        raise RuntimeError("requires a manual hosted Windows login")
    view = foreground.app_shower(sys.platform)
    assert isinstance(view, foreground.WindowsShow)
    target = view.named_window("Notepad")
    move = window_size.for_platform(sys.platform)
    assert target is not None and move is not None
    assert view.bring(target[1], lambda: view.named_window("Notepad") == target)
    assert settled(lambda: view.active() == target)
    user = view._user32
    window_tile.declare(user)
    user.ShowWindow(target[1], foreground.SW_RESTORE)
    with window_tile.physical_pixels(user):
        area, = window_tile.workspaces(user)
        start = area[0] + 30, area[1] + 30, area[2] - 30, area[3] - 30
        window_tile.place(user, target[1], start)
        outer = window_tile.wintypes.RECT()
        assert settled(lambda: observed(view, target, start))
        user.GetWindowRect(target[1], outer)
        print("Work area", area, "visible frame", start, "with invisible borders", window_tile._box(outer),
              "window DPI", user.GetDpiForWindow(target[1]))
    left, right = halves(area)
    for words, expected in (("left half", left), ("左半屏", left), ("put it back", start),
                            ("右半屏", right), ("right half", right), ("把窗口放回原位", start)):
        trial = await answer(move, words)
        assert not trial.planner.queries
        assert observed(view, target, expected), (words, expected)
        print("Verified position, window, process and zero planner calls for", words, trial._events[-1].fields.get("summary"))
    user.ShowWindow(target[1], window_tile.SW_MAXIMIZE)
    assert settled(lambda: bool(user.IsZoomed(target[1])))
    for words, expected in (("左半屏", left), ("put it back", None), ("right half", right), ("把窗口放回原位", None)):
        trial = await answer(move, words)
        assert not trial.planner.queries and bool(user.IsZoomed(target[1])) == (expected is None)
        assert expected is None or observed(view, target, expected), (words, expected)
        print("Verified the maximized window for", words)
    user.ShowWindow(target[1], foreground.SW_RESTORE)
    assert settled(lambda: observed(view, target, start)), "the restored place is kept"
    for words in ("move to the other screen", "移到另一个屏幕", "put it back"):
        trial = await answer(move, words)
        assert len(trial.planner.queries) == 1 and trial.planner.queries[0].endswith(words)
        assert observed(view, target, start)
        print("Verified one planner handoff for", words)
