"""Place a TextEdit window on a disposable Mac through the menus of macOS, in English and Chinese."""

import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread

import pytest

from openskydive_bridge import foreground, mac_frames, mac_pair, mac_window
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
           ("exit full screen", "a window"), ("minimize this window", "minimized")),
    "zh": (("左半屏", "left"), ("把窗口放回原位", "start"), ("最大化", "filled"), ("还原窗口", "start"), ("全屏", "full"),
           ("退出全屏", "a window"), ("最小化", "minimized")),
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


def is_window(box: mac_frames.Box, display: mac_frames.Box) -> bool:
    """Neither full screen nor as wide as the screen."""
    return display[0] < box[0] < box[2] < display[2]


@contextmanager
def text_edit(note: Path, language: str) -> Iterator[mac_window.Front]:
    subprocess.run(["/usr/bin/open", "-n", "-a", "TextEdit", str(note), "--args", "-AppleLanguages",
                    {"en": "(en)", "zh": "(zh-Hans)"}[language]], check=True, timeout=5)
    desk, name = mac_window.Desk(), {"en": "TextEdit", "zh": "文本编辑"}[language]
    found: list[mac_window.Front] = []

    def in_front() -> bool:
        front = desk.front("left")
        if front and front.app == name:
            found.append(front)
        return bool(found)

    try:
        assert settled(in_front) or settled(in_front), f"{name} is not in front: {desk.front("left")}"
        time.sleep(1)  # its window opens with an animation
        yield found[-1]
    finally:
        pid = foreground.MacForeground().front()
        subprocess.run(["/usr/bin/pkill", "-x", "TextEdit"], check=False, timeout=5)
        print("Closed TextEdit, process", pid)


@contextmanager
def path_of(window: int) -> Iterator[list[str]]:
    """Every new place of the window while a request runs, with the second it was first seen."""
    path: list[str] = []
    ended, began = Event(), time.monotonic()

    def look() -> None:
        last = ""
        while not ended.wait(0.1):
            now = f"{mac_frames.frame(window)}{'' if mac_frames.on_screen(window) else ' off screen'}"
            if now != last:
                path.append(f"{time.monotonic() - began:.1f}: {now}")
            last = now

    watcher = Thread(target=look)
    watcher.start()
    try:
        yield path
    finally:
        ended.set()
        watcher.join()


async def asks(desk: mac_window.Desk, driver: ComputerUseDesktop, words: str) -> Told:
    trial = Told()
    trial.session._driving = Driving(driver, lambda _: None)
    trial.session.use_mac_windows(desk)
    await request_switch(trial, words)
    return trial


async def problem_with(desk: mac_window.Desk, driver: ComputerUseDesktop, start: mac_window.Front, words: str, wanted: str) -> str:
    """Empty when the request put the window there without the model."""
    began = time.monotonic()
    with path_of(start.window) as path:
        try:
            trial = await asks(desk, driver, words)
        except AssertionError as error:
            return f"{words}: {error}, path {path}"
    took, box = time.monotonic() - began, mac_frames.frame(start.window)
    shown = mac_frames.on_screen(start.window)
    place = ("minimized" if not shown else place_of(box, start.box, start.display)) if box else "closed"
    # macOS can give a window back a little smaller than it was before full screen.
    fits = shown and box is not None and is_window(box, start.display) if wanted == "a window" else place == wanted
    if trial.planner.queries or not fits:
        return f"{words}: {place}, {len(trial.planner.queries)} planner calls, said {trial._events[-1].fields.get('summary')}, path {path}"
    print(f"Verified {wanted} at {box} and zero planner calls for {words} in {took:.1f} s:", trial._events[-1].fields.get("summary"))
    return ""


OPEN_A_SHEET = """menu = app.read(view='tree', menu_path=['File'], full=True).text
rows = [line.strip().partition(' ') for line in menu.split(chr(10))]
keys = [int(key) for key, _, item in rows if key.isdecimal() and item.startswith('menu item Export as PDF')]
print('chooses', keys)
app.element(keys[0]).perform_action('AXPress')
"""


def text_of(told: dict) -> str:
    return "\n".join(str(block.get("text") or "") for block in told.get("content") or ())


async def sheet_problem(desk: mac_window.Desk, driver: ComputerUseDesktop, start: mac_window.Front) -> str:
    """The sheet for a PDF is large enough to be taken for the window in front."""
    app = f"app = computer.app({start.app!r})\n"
    opened = text_of(await driver.call("Open a sheet", app + OPEN_A_SHEET))
    time.sleep(3)
    menu = text_of(await driver.call("Read the menu", f"{app}print(app.read(view='tree', menu_path=['Window'], full=True).text)"))
    headings = [line for line in menu.splitlines() if line.startswith(("Window ", "Interface source", "Popup source"))]
    trial = await asks(desk, driver, "left half")
    calls, place, front = len(trial.planner.queries), mac_frames.frame(start.window), desk.front("left")
    await driver.call("Close the sheet", f"{app}app.press_key('escape')")
    time.sleep(2)
    seen = f"{headings}, in front {front}, covered {mac_frames.covered(start.window)}, opened: {opened[:300]}"
    if calls != 1 or place != start.box or desk.front("left") != start:
        return f"left half with a sheet: {calls} planner calls, {start.box} became {place}, {seen}"
    print("Verified one planner handoff for left half with a sheet in front:", seen)
    return ""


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
                assert desk
                start = desk.front("left")
                assert start and start.window == window.window
                problems = [await sheet_problem(desk, driver, start)] if language == "en" else []
                problems += [await problem_with(desk, driver, start, words, wanted) for words, wanted in CASES[language]]
                words = {"en": "restore the window", "zh": "还原窗口"}[language]
                trial = await asks(desk, driver, words)
                if len(trial.planner.queries) != 1 or mac_frames.on_screen(window.window):
                    problems.append(f"{words} after minimize: {len(trial.planner.queries)} planner calls")
                assert not any(problems), "\n".join(filter(None, problems))
                print("Verified one planner handoff for a minimized window and", words)
    finally:
        await driver.close()


def on_side(box: mac_frames.Box, display: mac_frames.Box, half: str) -> bool:
    """Finder is wider than a half of the hosted screen at its smallest size."""
    edge = 0 if half == "left" else 2
    return abs(box[edge] - display[edge]) <= HALF_SLACK and (box[0], box[2]) != (display[0], display[2])


async def pair_problem(desk: mac_window.Desk, driver: ComputerUseDesktop, words: str, left: str, right: str) -> str:
    began = time.monotonic()
    try:
        trial = await asks(desk, driver, words)
    except AssertionError as error:
        return f"{words}: {error}"
    took, windows = time.monotonic() - began, [desk.only_window(name) for name in (left, right)]
    places, front = [window.box if window else None for window in windows], desk.front("left")
    placed = all(window and on_side(window.box, window.display, half) for window, half in zip(windows, ("left", "right")))
    if trial.planner.queries or front is None or front != windows[0] or not placed:
        return f"{words}: {places}, front {front}, {len(trial.planner.queries)} planner calls"
    print(f"Verified {left} at {places[0]} in front, {right} at {places[1]} and zero planner calls for {words} in {took:.1f} s")
    return ""


async def background_problem(driver: ComputerUseDesktop, app: str) -> str:
    """Its windows can be counted there. Its halves are read for the log only: macOS may not offer them there."""
    offers = [mac_window.came_of(await driver.call("Read a menu in the background", mac_window.menu_code(app, half, False))) for half in ("left", "right")]
    count = mac_window.came_of(await driver.call("Count its windows", mac_pair.count_code(app)))
    if count != "1":
        return f"{app} in the background: {count} windows"
    print(f"Verified one window of {app} while it is in the background. Its halves there: {offers}")
    return ""


async def back_problem(desk: mac_window.Desk, driver: ComputerUseDesktop, start: mac_window.Front) -> str:
    trial = await asks(desk, driver, "put it back")
    said, box = trial._events[-1].fields.get("summary"), mac_frames.frame(start.window)
    if trial.planner.queries or not box or place_of(box, start.box, start.display) != "start" or start.app not in str(said):
        return f"put it back after the pair: {box}, {len(trial.planner.queries)} planner calls, said {said}"
    print(f"Verified {start.app} back at {box}:", said)
    return ""


@pytest.mark.asyncio
async def test_two_apps_side_by_side() -> None:
    if PLATFORM != "darwin" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Mac session")
    driver = ComputerUseDesktop()
    await driver.prepare()
    desk = mac_window.for_platform(PLATFORM)
    assert desk
    try:
        with tempfile.TemporaryDirectory() as folder:
            note = Path(folder) / "pair.txt"
            note.write_text("test")
            subprocess.run(["/usr/bin/open", "-a", "Finder", folder], check=True, timeout=5)
            with text_edit(note, "en"):
                assert settled(lambda: desk.only_window("Finder") is not None), "Finder has no single window"
                start = desk.front("left")
                assert start and start.app == "TextEdit"
                problems = [await background_problem(driver, "Finder"),
                            await pair_problem(desk, driver, "TextEdit left, Finder right", "TextEdit", "Finder"),
                            await back_problem(desk, driver, start),
                            await pair_problem(desk, driver, "TextEdit放右边，Finder放左边", "Finder", "TextEdit")]
                assert not any(problems), "\n".join(filter(None, problems))
    finally:
        await driver.close()
