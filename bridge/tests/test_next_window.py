from unittest.mock import Mock

import pytest

from openskydive_bridge import app_switch, foreground, window_size
from tests.test_local_answers import Told
from tests.test_show_app import NewProcess
from tests.test_windows_switch import Desktop

EDITOR, NOTES, FOLDER = 11, 21, 33
TOOL, INACTIVE, TOPMOST = 0x80, 0x08000000, 0x8


class Desk(Desktop):
    """The windows from front to back."""

    def __init__(self) -> None:
        super().__init__()
        self.windows = [(EDITOR, "", "Editor"), (NOTES, "", "Notes"), (FOLDER, "", "explorer")]
        self.pids = {EDITOR: 100, NOTES: 101, FOLDER: 102, 44: 103, 9: 90}
        self.front = EDITOR
        self.styles: dict[int, int] = {}
        self.untitled: set[int] = set()
        self.disabled: set[int] = set()
        self.iconic: set[int] = set()
        self.shell: set[int] = set()

    def GetWindowLongW(self, window: int, index: int) -> int:
        assert index == -20
        return self.styles.get(window, 0x100)

    def GetWindowTextLengthW(self, window: int) -> int:
        return int(window not in self.untitled)

    def GetClassNameW(self, window: int, text: object, size: int) -> int:
        text.value = "Shell_TrayWnd" if window in self.shell else "CabinetWClass"
        return size

    def IsWindowEnabled(self, window: int) -> bool:
        return window not in self.disabled

    def IsIconic(self, window: int) -> bool:
        return window in self.iconic


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch) -> Desk:
    desk = Desk()
    view = foreground.WindowsShow(desk, object(), lambda: desk.windows, NewProcess(desk), lambda window: ())
    monkeypatch.setattr(foreground, "is_cloaked", lambda window: window in desk.hidden)
    monkeypatch.setattr(foreground, "app_shower", lambda platform: view if platform == "win32" else None)
    for library in ("_user32", "_kernel32"):
        monkeypatch.setattr(foreground, library, Mock)
    return desk


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["next window", "Switch to the next window", "go to next window", "下一个窗口", "切换到下一个窗口"])
async def test_the_window_behind_comes_forward(desk: Desk, words: str) -> None:
    told = Told()
    told.session.use_window_size(window_size.for_platform("win32"))
    told.session.use_switch(app_switch.for_platform("win32"))
    await told.says(words)
    assert desk.front == NOTES and not desk.calls  # a new process asked
    assert told.said == ["已切换到下一个窗口。" if words[0] > "z" else "Switched to the next window."]
    assert not told.planner.queries


def test_two_windows_are_enough(desk: Desk) -> None:
    del desk.windows[2:]
    show = app_switch.next_window()
    assert show and show(lambda: True) and desk.front == NOTES


@pytest.mark.parametrize("words", ["next window please close", "next", "next tab", "next window in Chrome", "上一个窗口"])
def test_other_words(words: str) -> None:
    assert window_size.requested(words) != "next"


@pytest.mark.parametrize("reason", ["tool", "inactive", "cloaked", "untitled", "taskbar", "own"])
def test_what_alt_tab_leaves_out_is_passed_over(desk: Desk, reason: str) -> None:
    desk.windows.insert(1, (44, "", {"taskbar": "Explorer", "own": "openSkydive"}.get(reason, "Panel")))
    desk.styles[44] = {"tool": TOOL, "inactive": INACTIVE, "own": TOPMOST}.get(reason, 0)
    for where, kind in ((desk.hidden, "cloaked"), (desk.untitled, "untitled"), (desk.shell, "taskbar")):
        if reason == kind:
            where.add(44)
    show = app_switch.next_window()
    assert show and show(lambda: True) and desk.front == NOTES


@pytest.mark.parametrize("reason", ["only one", "not listed", "above", "topmost", "front on top", "dialog", "minimized", "no process", "class"])
def test_no_certain_next_window(desk: Desk, monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    match reason:
        case "only one":
            del desk.windows[1:]
        case "not listed":
            desk.front = 9
        case "above":
            desk.front = NOTES
        case "topmost":
            desk.styles[FOLDER] = TOPMOST
        case "front on top":
            desk.styles[EDITOR] = TOPMOST
        case "dialog":
            desk.disabled.add(NOTES)
        case "minimized":
            desk.iconic.add(NOTES)
        case "no process":
            desk.pids[NOTES] = 0
        case "class":
            monkeypatch.setattr(foreground, "_class_name", lambda user, window: "")
    assert app_switch.next_window() is None


@pytest.mark.parametrize("change", ["permission", "order", "front"])
def test_the_next_window_is_checked_again(desk: Desk, change: str) -> None:
    show = app_switch.next_window()
    assert show
    if change == "order":
        desk.windows[1:] = reversed(desk.windows[1:])
    if change == "front":
        desk.front = FOLDER
    assert not show(lambda: change != "permission")
    assert not desk.calls


def test_no_window_in_front_for_a_moment_is_no_other_window(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    def asks(target: int, front: int, wanted: foreground.Wanted) -> bool:
        desk.front = 0
        if wanted():
            desk.front = target
        return True

    view = foreground.app_shower("win32")
    assert isinstance(view, foreground.WindowsShow)
    monkeypatch.setattr(view, "_ask", asks)
    show = app_switch.next_window()
    assert show and show(lambda: True) and desk.front == NOTES


def test_the_process_behind_the_window_is_the_same_afterwards(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    def replaced(target: int, front: int, wanted: foreground.Wanted) -> bool:
        desk.front, desk.pids[target] = target, 7
        return True

    view = foreground.app_shower("win32")
    assert isinstance(view, foreground.WindowsShow)
    monkeypatch.setattr(view, "_ask", replaced)
    show = app_switch.next_window()
    assert show and not show(lambda: True)


def test_other_systems_have_no_next_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(foreground, "app_shower", lambda platform: None)
    assert app_switch.next_window() is None
