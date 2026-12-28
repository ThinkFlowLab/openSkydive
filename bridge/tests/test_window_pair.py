from unittest.mock import Mock

import pytest

from openskydive_bridge import app_switch, foreground, window_pair, window_tile
from openskydive_bridge.scope import OneApp
from tests.test_local_answers import Told

EDITOR, FOLDER = (7, 21), (8, 33)
SCREEN, SECOND = (0, 0, 1300, 800), (1300, 0, 2600, 800)


@pytest.mark.parametrize("words,pair", [
    ("Safari left, Notes right", ("Safari", "Notes")), ("Notes right and Safari left", ("Safari", "Notes")),
    ("please put Google Chrome on the left and Notes on the right", ("Google Chrome", "Notes")), ("Safari left, and Notes right", ("Safari", "Notes")),
    ("Safari 放左边，备忘录放右边", ("Safari", "备忘录")), ("把备忘录放在右边，把微信放在左边", ("微信", "备忘录")), ("微信左边,备忘录右边", ("微信", "备忘录")),
    ("Safari left", None), ("Safari left, Notes left", None), ("turn left, then right", None), ("this left, that right", None),
    ("this window left, Notes right", None), ("Safari left, Notes right and save", None), ("左半屏", None), ("don't put Notepad on the left and Explorer on the right", None),
    ("do not put Notepad on the left and Explorer on the right", None), ("never put Notepad left, Explorer right", None),
    ("put Notepad left, not Explorer right", None), ("别把微信放在左边，把备忘录放在右边", None), ("不要把微信放左边，备忘录放右边", None),
    ("微信左边，不要备忘录右边", None), ("Notepad left, Notes right", ("Notepad", "Notes")),
    ("Microsoft To Do left, Notes right", ("Microsoft To Do", "Notes")), ("图片识别左边，备忘录右边", ("图片识别", "备忘录")), ("它放左边，窗口放右边", None),
])
def test_two_names_and_two_sides(words: str, pair: window_pair.Pair | None) -> None:
    assert window_pair.requested(words) == pair


class Desk:
    """Two apps with one window each. It notes what comes forward and what is moved."""

    def __init__(self) -> None:
        self.windows: dict[str, tuple[int, int] | None] = {"Notepad": EDITOR, "Explorer": FOLDER}
        self.done: list[str] = []
        self.refuses, self.there = "", ""
        self.view = foreground.WindowsShow(Mock(), Mock(), lambda: [])

    def switch(self, name: str) -> app_switch.Switch | None:
        return None if self.refuses == f"no {name}" else lambda allowed: self.does(name, allowed())

    def move(self, half: str) -> app_switch.Switch | None:
        if self.refuses == "no place" or (half == self.there) or (half.startswith("already") and half != f"already {self.there}"):
            return None
        return lambda allowed: self.does(half, allowed())

    def does(self, what: str, allowed: bool) -> bool:
        if allowed:
            self.done.append(what)
        return allowed and what != self.refuses


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch) -> Desk:
    desk = Desk()
    monkeypatch.setattr(desk.view, "named_window", lambda name: desk.windows.get(name))
    monkeypatch.setattr(foreground, "app_shower", lambda platform: desk.view if platform == "win32" else None)
    monkeypatch.setattr(app_switch, "for_platform", lambda platform: desk.switch)
    monkeypatch.setattr(window_tile, "on_one_screen", lambda user, handles: handles == (21, 33) and desk.refuses != "screens")
    return desk


async def asks(desk: Desk, words: str) -> Told:
    trial = Told()
    trial.session.use_window_pair(window_pair.for_platform("win32", desk.move))
    return await trial.says(words)


@pytest.mark.asyncio
@pytest.mark.parametrize("words,said", [
    ("Notepad left, Explorer right", "“Notepad” is on the left and “Explorer” on the right."),
    ("Notepad放左边，Explorer放右边", "“Notepad”在左边，“Explorer”在右边。"),
])
async def test_both_windows_are_placed(desk: Desk, words: str, said: str) -> None:
    trial = await asks(desk, words)
    assert desk.done == ["Explorer", "right", "Notepad", "left"]
    assert trial.said == [said] and not trial.planner.queries


@pytest.mark.asyncio
async def test_a_window_that_is_on_its_half_stays(desk: Desk) -> None:
    desk.there = "right"
    trial = await asks(desk, "Notepad left, Explorer right")
    assert desk.done == ["Explorer", "already right", "Notepad", "left"] and trial.kinds[-1] == "done"


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["Notepad", "Explorer", "same", "screens", "no windows"])
async def test_the_model_gets_a_pair_that_is_not_certain(desk: Desk, monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    if reason in desk.windows:
        desk.windows[reason] = None
    if reason == "same":
        desk.windows["Explorer"] = EDITOR
    if reason == "no windows":
        monkeypatch.setattr(foreground, "app_shower", lambda platform: None)
    desk.refuses = reason
    trial = await asks(desk, "Notepad left, Explorer right")
    assert not desk.done and len(trial.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("refuses,done", [
    ("no Explorer", []), ("Explorer", ["Explorer"]), ("no place", ["Explorer"]), ("right", ["Explorer", "right"]),
    ("Notepad", ["Explorer", "right", "Notepad"]), ("left", ["Explorer", "right", "Notepad", "left"]),
])
async def test_it_stops_at_the_first_step_that_fails(desk: Desk, refuses: str, done: list[str]) -> None:
    desk.refuses = refuses
    trial = await asks(desk, "Notepad left, Explorer right")
    assert desk.done == done and trial.kinds[-1] == "failed" and not trial.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("words,limits", [
    ("Notepad left, Explorer right", {"confirm_all": True}), ("Notepad left, Explorer right", {"scope": OneApp("Notepad")}),
    ("Notepad left, Explorer right", {"instant": False}), ("Notepad left", {}),
])
async def test_limits_and_other_words_go_to_the_model(desk: Desk, words: str, limits: dict) -> None:
    trial = Told(**limits)
    trial.session.use_window_pair(window_pair.for_platform("win32", desk.move))
    await trial.says(words)
    assert not desk.done and len(trial.planner.queries) == 1


@pytest.mark.parametrize("system,move", [("linux", True), ("darwin", True), ("win32", False)])
def test_only_windows_with_a_way_to_move(desk: Desk, system: str, move: bool) -> None:
    assert window_pair.for_platform(system, desk.move if move else None) is None


@pytest.mark.parametrize("boxes,same", [
    (((0, 0, 600, 600), (100, 0, 900, 700)), True), (((0, 0, 600, 600), (1400, 0, 2000, 700)), False),
    (((9000, 0, 9100, 600), (9000, 0, 9100, 600)), False), (None, False),
])
def test_on_one_screen(monkeypatch: pytest.MonkeyPatch, boxes: tuple[window_tile.Box, window_tile.Box] | None, same: bool) -> None:
    monkeypatch.setattr(window_tile, "workspaces", lambda user: (SCREEN, SECOND))
    monkeypatch.setattr(window_tile, "bounds", Mock(side_effect=boxes or OSError))
    user = Mock()
    assert window_tile.on_one_screen(user, (21, 33)) == same
    assert user.SetThreadDpiAwarenessContext.argtypes == [window_tile.wintypes.HANDLE]
