"""Place a TextEdit window on a disposable Mac through the menus of macOS, in English and Chinese."""

import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from openskydive_bridge import foreground, mac_frames, mac_window
from openskydive_bridge.computer_media import settled
from openskydive_bridge.driver import Driving
from openskydive_bridge.real_desktop import ComputerUseDesktop
from tests.live_desktop import hosted
from tests.live_switch import request_switch
from tests.test_local_answers import Told

PLATFORM = sys.platform
HALF_SLACK = 12  # points
CASES = {
    "en": (("left half", "left"), ("left half", "left"), ("right half", "right"), ("put it back", "left"), ("maximize", "filled"),
           ("restore this window", "start"), ("right half", "right"), ("put it back", "start"), ("full screen", "full"),
           ("exit full screen", "start"), ("minimize this window", "minimized")),
    "zh": (("左半屏", "left"), ("把窗口放回原位", "start"), ("最大化", "filled"), ("还原窗口", "start"), ("全屏", "full"),
           ("退出全屏", "start"), ("最小化", "minimized")),
}


def place_of(box: mac_frames.Box, start: mac_frames.Box, display: mac_frames.Box) -> str:
    """Which of the places in ``CASES`` this is, by the edges alone."""
    def near(edge: int, wanted: int) -> bool:
        return abs(edge - wanted) <= HALF_SLACK

    middle = (display[0] + display[2]) // 2
    if box == display:
        return "full"
    if all(near(edge, wanted) for edge, wanted in zip(box, start)):
        return "start"
    sides = near(box[0], display[0]), near(box[2], display[2])
    if sides == (True, True):
        return "filled"
    if sides == (True, False) and near(box[2], middle):
        return "left"
    return "right" if sides == (False, True) and near(box[0], middle) else f"elsewhere: {box}"


@contextmanager
def text_edit(note: Path, language: str) -> Iterator[mac_window.Front]:
    subprocess.run(["/usr/bin/open", "-n", "-a", "TextEdit", str(note), "--args", "-AppleLanguages",
                    {"en": "(en)", "zh": "(zh-Hans)"}[language]], check=True, timeout=5)
    desk, name = mac_window.Desk(), {"en": "TextEdit", "zh": "文本编辑"}[language]
    found: list[mac_window.Front] = []

    def in_front() -> bool:
        front = desk.front()
        if front and front.app == name:
            found.append(front)
        return bool(found)

    try:
        assert settled(in_front) or settled(in_front), f"{name} is not in front: {desk.front()}"
        time.sleep(1)  # its window opens with an animation
        yield found[-1]
    finally:
        pid = foreground.MacForeground().front()
        subprocess.run(["/usr/bin/pkill", "-x", "TextEdit"], check=False, timeout=5)
        print("Closed TextEdit, process", pid)


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["en", "zh"])
async def test_place_a_window(language: str) -> None:
    if PLATFORM != "darwin" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Mac session")
    driver = ComputerUseDesktop()
    await driver.prepare()
    try:
        with tempfile.TemporaryDirectory() as folder:
            note = Path(folder) / "place.txt"
            note.write_text("test")
            with text_edit(note, language) as window:
                desk = mac_window.for_platform(PLATFORM)
                start = desk.front()
                assert start and start.window == window.window
                for words, wanted in CASES[language]:
                    began = time.monotonic()
                    trial = Told()
                    trial.session._driving = Driving(driver, lambda _: None)
                    trial.session.use_mac_windows(desk)
                    await request_switch(trial, words)
                    took = time.monotonic() - began
                    box = mac_frames.frame(window.window)
                    assert box and not trial.planner.queries
                    if wanted == "minimized":
                        assert not mac_frames.on_screen(window.window)
                    else:
                        assert mac_frames.on_screen(window.window) and place_of(box, start.box, start.display) == wanted, (words, box)
                    print(f"Verified {wanted} at {box} and zero planner calls for {words} in {took:.1f} s:",
                          trial._events[-1].fields.get("summary"))
    finally:
        await driver.close()
