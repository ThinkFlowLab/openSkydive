"""Size Thunar's window and go to the next one in a disposable X11 session. xprop reads the result."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from openskydive_bridge import instant, window_size
from openskydive_bridge.computer_media import settled
from tests.live_desktop import hosted
from tests.live_switch import request_switch
from tests.live_x11_switch import active
from tests.test_local_answers import Told

PLATFORM = sys.platform
MAXIMIZED, FULL, HIDDEN = {"MAXIMIZED_VERT", "MAXIMIZED_HORZ"}, {"FULLSCREEN"}, {"HIDDEN"}
CASES = (("maximize", MAXIMIZED), ("restore this window", set()), ("full screen", FULL), ("exit full screen", set()),
         ("最大化", MAXIMIZED), ("还原窗口", set()), ("全屏", FULL), ("退出全屏", set()))


def states(told: str) -> set[str]:
    return set(re.findall(r"_NET_WM_STATE_(MAXIMIZED_VERT|MAXIMIZED_HORZ|FULLSCREEN|HIDDEN)\b", told))


def shown(window: int) -> set[str]:
    return states(subprocess.check_output(["xprop", "-id", str(window), "_NET_WM_STATE"], text=True, timeout=2))


def on_this_desktop() -> Told:
    trial = Told()
    trial.session.use_window_size(window_size.for_platform(PLATFORM))
    trial.session._instant_target = instant.desktop_target_reader(PLATFORM)
    return trial


async def says(words: str) -> None:
    trial = on_this_desktop()
    await request_switch(trial, words)
    assert not trial.planner.queries and not trial.desktop.calls


async def hands_over(words: str) -> None:
    trial = on_this_desktop()
    await request_switch(trial, words)
    assert len(trial.planner.queries) == 1 and trial.planner.queries[0].endswith(words)
    print("Verified one planner handoff for", words)


@pytest.mark.asyncio
async def test_size_and_next_window(tmp_path: Path) -> None:
    if PLATFORM != "linux" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Linux run")
    opened: list[tuple[int, int]] = []
    for name in ("first", "second"):
        (tmp_path / name).mkdir()
        subprocess.run(["thunar", str(tmp_path / name)], check=True, timeout=5)
        assert settled(lambda: (now := active()) is not None and now not in opened), f"no window for {name}"
        front = active()
        assert front
        opened.append(front)
    first, second = opened
    for words, wanted in CASES:
        await says(words)
        assert active() == second and shown(second[0]) == wanted, (words, shown(second[0]))
        print("Verified", sorted(wanted) or "a normal window", "and zero planner calls for", words)
    await says("full screen")
    for words in ("maximize", "restore this window"):
        await hands_over(words)
        assert shown(second[0]) == FULL
    await says("exit full screen")
    for words, wanted in (("next window", first), ("下一个窗口", second)):
        await says(words)
        assert active() == wanted
        print("Verified the window in front and zero planner calls for", words)
    await says("最小化")
    assert shown(second[0]) == HIDDEN and shown(first[0]) == set()
    print("Verified a minimized window and zero planner calls for 最小化")
    await hands_over("还原窗口")
    assert shown(second[0]) == HIDDEN and shown(first[0]) == set()
