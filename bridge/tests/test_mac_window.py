import ast
import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from openskydive_bridge import instant, mac_frames, mac_window, session
from openskydive_bridge.driver import Driving
from openskydive_bridge.local_agent import CommandPreview, LocalAccess
from openskydive_bridge.mac_frames import Box
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import EveryApp, OneApp
from tests.test_instant import FakeDesktop
from tests.test_local_answers import Told, _wait_for

SCREEN, SECOND = (0, 0, 1024, 768), (1024, 0, 2048, 768)
START, LEFT, RIGHT, FILLED = (79, 56, 752, 495), (0, 31, 513, 708), (512, 31, 1024, 708), (0, 31, 1024, 708)
ENGLISH = ("menu item", "Window", "Move & Resize", "View")
CHINESE = ("菜单项", "窗口", "移动与调整大小", "显示")
WORDS = {"Left": "左侧", "Right": "右侧", "Fill": "填充", "Minimize": "最小化", "Return to Previous Size": "恢复上一个大小",
         "Enter Full Screen": "进入全屏幕", "Exit Full Screen": "退出全屏幕", "Move & Resize": "移动与调整大小"}


@dataclass
class Mac(FakeDesktop):
    """The driver on a Mac that places windows as macOS 26 does. It runs the code that it is sent."""

    box: Box = START
    chinese: bool = False
    visible: bool = True
    full: bool = False
    window: int = 34
    app: str = "TextEdit"
    previous: Box | None = None
    tiles: bool = True
    headings: tuple[str, ...] = ('Window 0: "note.txt" (main, current, reports input, not expanded); window=0',)
    covered: bool = False
    displays: tuple[Box, ...] = (SCREEN,)
    disabled: set[str] = field(default_factory=set)
    refused: set[str] = field(default_factory=set)
    more: list[str] = field(default_factory=list)
    listed: tuple[str, ...] = ("note.txt",)
    pressed: list[str] = field(default_factory=list)
    obeys: bool = True
    broken: bool = False
    before_press: Callable[[], None] = lambda: None

    def __post_init__(self) -> None:
        super().__init__()

    def items(self, path: list[str]) -> list[str]:
        role, window, tile, view = CHINESE if self.chinese else ENGLISH
        halves = ["Left", "Right", "Left & Right"] + ["Return to Previous Size"] * (self.previous is not None)
        names = {(window,): ["Fill", "Move & Resize", *halves] if self.tiles else ["Zoom"], (window, tile): halves,
                 (view,): ["Exit Full Screen" if self.full else "Enter Full Screen"]}.get(tuple(path))
        if names is None:
            raise LookupError("no such menu")
        shown = [f"{role} " + ("(disabled) " if name in self.disabled else "") + (WORDS.get(name, name) if self.chinese else name)
                 for name in names + self.more]
        minimize = WORDS["Minimize"] if self.chinese else "Minimize"
        windows = [f"{role} (disabled)", *(f"{role} {title}" for title in self.listed)] if tuple(path) == (window,) else []
        return [*shown, f"{role} {minimize}, Shortcut: ⌘M", *windows]

    def read(self, view: str, menu_path: list[str], full: bool) -> SimpleNamespace:
        self.rows = self.items(menu_path)
        return SimpleNamespace(text="\n".join(self.headings) + "\nScope: application menu.\n0 menu\n" + "\n".join(f"\t{n + 1} {row}" for n, row in enumerate(self.rows)))

    def element(self, key: int) -> SimpleNamespace:
        name = self.rows[key - 1].partition(", ")[0].split(" ", 1 if self.chinese else 2)[-1]
        name = next((english for english, word in WORDS.items() if word == name), name)
        return SimpleNamespace(perform_action=lambda action: self.press(name, action))

    def press(self, name: str, action: str) -> None:
        assert action == "AXPress"
        self.pressed.append(name)
        if not self.obeys:
            return
        match name:
            case "Left" | "Right" | "Fill":
                self.previous = self.previous or self.box
                self.box = {"Left": LEFT, "Right": RIGHT, "Fill": FILLED}[name]
            case "Return to Previous Size":
                assert self.previous
                self.box, self.previous = self.previous, None
            case "Minimize":
                self.visible = False
            case "Enter Full Screen":
                self.previous, self.box, self.full = self.box, SCREEN, True
            case "Exit Full Screen":
                assert self.previous
                self.box, self.previous, self.full = self.previous, None, False

    async def call(self, title: str, code: str, **_: object) -> dict:
        self.calls.append((title, code))
        if title == mac_window.PRESS_TITLE:
            self.before_press()
        said: list[str] = []
        computer = SimpleNamespace(app=lambda name: self if name == self.app else pytest.fail(f"another app: {name}"))
        exec(code, {"computer": computer, "print": lambda *words: said.append(" ".join(map(str, words)))})  # noqa: S102
        return {"content": [{"type": "text", "text": "\n".join(said)}], "isError": self.broken}


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> Mac:
    mac = Mac()
    monkeypatch.setattr(mac_window.instant, "desktop_target_reader", lambda platform: lambda: instant.Target(mac.app, mac.window))
    monkeypatch.setattr(mac_frames, "frame", lambda window: mac.box if window == mac.window and mac.visible else None)
    monkeypatch.setattr(mac_frames, "on_screen", lambda window: mac.visible)
    monkeypatch.setattr(mac_frames, "displays", lambda: mac.displays)
    monkeypatch.setattr(mac_frames, "covered", lambda window: mac.covered, raising=False)
    monkeypatch.setattr(mac_window, "_LOOK_S", 0.0)
    return mac


def ready(mac: Mac, desk: mac_window.Desk | None, **limits: object) -> Told:
    trial = Told(**limits)
    trial.session._driving = Driving(mac, lambda _: None)
    trial.session.use_mac_windows(desk)
    return trial


async def asks(mac: Mac, *words: str, **limits: object) -> Told:
    return await ready(mac, mac_window.for_platform("darwin"), **limits).says(*words)


@pytest.mark.asyncio
@pytest.mark.parametrize("words,item,said", [
    ("left half", "Left", "Moved the window to the left half."), ("右半屏", "Right", "已把窗口移到右半屏。"),
    ("maximize", "Fill", "Maximized the window."), ("minimise this window", "Minimize", "Minimized the window."),
    ("full screen", "Enter Full Screen", "The window is full screen."), ("全屏", "Enter Full Screen", "窗口已全屏显示。"),
])
@pytest.mark.parametrize("chinese", [False, True])
async def test_the_menu_item_of_macos_is_chosen(mac: Mac, words: str, item: str, said: str, chinese: bool) -> None:
    mac.chinese = chinese
    trial = await asks(mac, words)
    assert trial.said == [said] and mac.pressed == [item] and not trial.planner.queries


@pytest.mark.asyncio
async def test_leave_full_screen_and_restore(mac: Mac) -> None:
    trial = await asks(mac, "enter full screen", "exit full screen", "maximize", "restore this window")
    assert mac.pressed == ["Enter Full Screen", "Exit Full Screen", "Fill", "Return to Previous Size"]
    assert trial.said[1::2] == ["Left full screen.", "Restored the window."] and mac.box == START


@pytest.mark.asyncio
@pytest.mark.parametrize("steps,pressed,box", [
    (("left half", "put it back"), ["Left", "Return to Previous Size"], START),
    (("maximize", "put it back"), ["Fill", "Return to Previous Size"], START),
    (("left half", "right half", "put it back"), ["Left", "Right", "Left"], LEFT),
    (("left half", "left half", "put it back"), ["Left", "Left", "Return to Previous Size"], START),
    (("left half", "left half", "right half", "put it back"), ["Left", "Left", "Right", "Left"], LEFT),
])
async def test_put_it_back_undoes_the_last_move(mac: Mac, steps: tuple[str, ...], pressed: list[str], box: Box) -> None:
    trial = await asks(mac, *steps)
    assert mac.pressed == pressed and mac.box == box and not trial.planner.queries
    assert trial.said[-1] == "Returned “TextEdit” to its previous position."


@pytest.mark.asyncio
async def test_put_it_back_names_the_app_in_chinese(mac: Mac) -> None:
    trial = await asks(mac, "左半屏", "把窗口放回原位")
    assert trial.said[-1] == "已把“TextEdit”放回原位。"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["nothing moved", "moved", "window", "display", "twice", "placed before", "minimized", "same place"])
async def test_put_it_back_goes_to_the_model_when_it_is_not_certain(mac: Mac, change: str) -> None:
    desk = mac_window.for_platform("darwin")
    if change == "placed before":
        mac.box, mac.previous = RIGHT, START
    if change == "same place":
        mac.box = LEFT
    if change != "nothing moved":
        await ready(mac, desk).says("minimize" if change == "minimized" else "left half")
    if change == "twice":
        await ready(mac, desk).says("put it back")
    match change:
        case "moved":
            mac.box = (5, 31, 518, 708)
        case "window":
            mac.window = 35
        case "display":
            mac.displays = (SCREEN, SECOND)
    pressed = list(mac.pressed)
    trial = await ready(mac, desk).says("put it back")
    assert len(trial.planner.queries) == 1 and mac.pressed == pressed


@pytest.mark.asyncio
async def test_a_window_that_is_there_already(mac: Mac) -> None:
    trial = await asks(mac, "left half", "left half", "最大化", "最大化")
    assert trial.said[1] == "The window is already on the left half." and trial.said[3] == "窗口已经是最大化状态。"


@pytest.mark.asyncio
async def test_restore_after_minimize_leaves_the_window_behind_alone(mac: Mac) -> None:
    """The window behind is a tiled one, so macOS offers to give it its previous size."""
    mac.box, mac.previous = LEFT, START
    trial = await asks(mac, "minimize", "What is 12 times 7?", "restore the window")
    assert mac.pressed == ["Minimize"] and len(trial.planner.queries) == 1


@pytest.mark.asyncio
async def test_restore_after_a_handoff_can_mean_a_window_the_model_minimized(mac: Mac) -> None:
    mac.box, mac.previous, mac.disabled = LEFT, START, {"Right"}
    trial = ready(mac, mac_window.for_platform("darwin"))
    for task, words in (("a", "right half"), ("b", "restore the window")):
        trial._events.clear()
        await trial.session.handle(Command("start", {"task": task, "text": words, "mode": "act"}))
        await _wait_for(trial._events, "done", "failed")
    await trial.session.close()
    assert not mac.pressed and len(trial.planner.queries) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("chinese", [False, True])
@pytest.mark.parametrize("words,title", [("maximize", "Fill"), ("minimize", "Minimize")])
async def test_a_document_with_the_name_of_the_item_is_not_chosen(mac: Mac, words: str, title: str, chinese: bool) -> None:
    """The Window menu also lists the open documents. Before macOS 15 it has no Fill."""
    mac.tiles, mac.chinese, mac.more = False, chinese, [title]
    trial = await asks(mac, words)
    assert not mac.pressed and len(trial.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["left half", "maximize", "minimize", "full screen", "restore this window"])
async def test_a_dialog_in_front_is_for_the_model(mac: Mac, words: str) -> None:
    mac.covered, mac.box, mac.previous = True, LEFT, START
    trial = await asks(mac, words)
    assert not mac.calls and len(trial.planner.queries) == 1


SHEETS = {
    "sheet with the input": ('Window 0: "note.txt" (main, not expanded); window=0', 'Window 1: "Print" (current, reports input, parent=0, not expanded); window=1'),
    "modal": ('Window 0: "note.txt" (main, not expanded); window=0', 'Window 1: "Save" (current, reports input, modal, not expanded); window=1'),
    "modal behind": ('Window 0: "note.txt" (current, reports input, not expanded); window=0', 'Window 1: "Save" (modal, not expanded); window=1'),
    "unclear": ('Window 0: "note.txt" (current, reports input, modal unknown, not expanded); window=0',),
    "popup": ('Window 0: "note.txt" (main, not expanded); window=0', 'Popup source 1: "" (current, reports input, not expanded); window=1'),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("sheet", SHEETS)
@pytest.mark.parametrize("words", ["left half", "minimize"])
async def test_a_large_dialog_is_for_the_model_too(mac: Mac, sheet: str, words: str) -> None:
    """It is a window of its own for the window server. The driver says what it is."""
    mac.headings = SHEETS[sheet]
    trial = await asks(mac, words)
    assert not mac.pressed and len(trial.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("headings", [
    ('Window 0: "a modal (current, parent=1)" (main, current, reports input, not expanded); window=0',),
    ('Window 0: "note.txt" (current, reports input, not expanded); window=0', 'Interface source 4: "" (not expanded); window=4 (unclassified)'),
    ('Window 0: "note.txt" (current, reports input, not expanded); window=0', 'Window 1: "Colors" (parent=0, not expanded); window=1'),
])
async def test_a_title_or_a_palette_makes_no_dialog(mac: Mac, headings: tuple[str, ...]) -> None:
    mac.headings = headings
    trial = await asks(mac, "left half")
    assert mac.pressed == ["Left"] and not trial.planner.queries


@pytest.mark.asyncio
async def test_a_dialog_that_opens_at_the_last_moment_stops_it(mac: Mac) -> None:
    mac.before_press = lambda: setattr(mac, "headings", SHEETS["modal"])
    trial = await asks(mac, "left half")
    assert not mac.pressed and trial.said[0].startswith("Not run") and not trial.planner.queries


@pytest.mark.asyncio
async def test_a_full_screen_window_keeps_its_toolbar_above_it(mac: Mac) -> None:
    mac.covered, mac.box, mac.previous, mac.full, mac.headings = True, SCREEN, START, True, SHEETS["sheet with the input"]
    trial = await asks(mac, "exit full screen")
    assert trial.said == ["Left full screen."]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["another window", "a dialog", "moved"])
async def test_the_window_is_checked_directly_before_the_item_is_chosen(mac: Mac, change: str) -> None:
    trial = ready(mac, mac_window.for_platform("darwin"))
    real = trial.session._ask_driver

    async def waited(title: str, code: str, timeout: float, may: Callable[[], bool]) -> dict | None:
        """The call can wait for another one of this session."""
        if title == mac_window.PRESS_TITLE:
            match change:
                case "another window":
                    mac.window = 35
                case "a dialog":
                    mac.covered = True
                case "moved":
                    mac.box = RIGHT
        return await real(title, code, timeout, may)

    trial.session._ask_driver = waited
    await trial.says("left half")
    assert not mac.pressed and trial.said[0].startswith("Not run") and not trial.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("words,box", [("left half", (3, 40, 500, 700)), ("maximize", (3, 40, 1000, 700)), ("right half", (500, 40, 1020, 700))])
async def test_a_window_that_only_looks_placed_is_not_called_so(mac: Mac, words: str, box: Box) -> None:
    mac.box, mac.obeys = box, False
    trial = await asks(mac, words)
    assert trial.kinds[-1] == "failed" and len(mac.pressed) == 1


@pytest.mark.asyncio
async def test_a_window_put_there_by_hand_is_there_already(mac: Mac) -> None:
    mac.box = LEFT
    trial = await asks(mac, "left half")
    assert trial.said == ["The window is already on the left half."] and mac.pressed == ["Left"]


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["maximize", "left half", "restore this window", "put it back"])
async def test_a_full_screen_window_is_for_the_model(mac: Mac, words: str) -> None:
    mac.box, mac.previous, mac.full = SCREEN, START, True
    trial = await asks(mac, words)
    assert not mac.pressed and len(trial.planner.queries) == 1


class TextUndo(session.UndoAgent):
    def __init__(self, *given: object, **named: object) -> None:
        raise RuntimeError("put the text back")


@pytest.mark.asyncio
@pytest.mark.parametrize("before,back", [("maximize", True), ("left half", True), ("minimize", False)])
async def test_put_it_back_is_about_the_window_that_was_placed_last(mac: Mac, monkeypatch: pytest.MonkeyPatch, before: str, back: bool) -> None:
    monkeypatch.setattr(session, "UndoAgent", TextUndo)
    trial = ready(mac, mac_window.for_platform("darwin"))
    trial.session._undo = Mock(typed=[], fields=[])

    def typed_before() -> None:
        trial.session._undo.typed = ["a text typed by the task before"]

    mac.before_press = typed_before
    if back:
        await trial.says(before, "put it back")
        assert mac.box == START and trial.said[-1] == "Returned “TextEdit” to its previous position."
    else:
        with pytest.raises(RuntimeError, match="put the text back"):
            await trial.says(before, "put it back")


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["disabled", "two items", "no menu", "error", "no window", "no frame", "no display"])
async def test_the_model_gets_what_the_menu_does_not_offer(mac: Mac, monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    match reason:
        case "disabled":
            mac.disabled = {"Left"}
        case "two items":
            mac.more = ["Left"]
        case "no menu":
            monkeypatch.setattr(mac, "read", Mock(side_effect=LookupError))
        case "error":
            mac.broken = True
        case "no window":
            monkeypatch.setattr(mac_window.instant, "desktop_target_reader", lambda platform: None)
        case "no frame":
            monkeypatch.setattr(mac_frames, "frame", lambda window: None)
        case "no display":
            mac.displays = (SECOND,)
    trial = await asks(mac, "left half")
    assert not mac.pressed and len(trial.planner.queries) == 1 and trial.planner.queries[0].endswith("left half")


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["full screen the video", "next window", "move to the other screen", "left", "maximize then save"])
async def test_other_words_go_to_the_model(mac: Mac, words: str) -> None:
    trial = await asks(mac, words)
    assert not mac.calls and len(trial.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [{"confirm_all": True}, {"scope": OneApp("Notes")}, {"instant": False}, "private", "background", "no driver", "no desk"])
async def test_limits_keep_the_command_away(mac: Mac, limit: dict | str) -> None:
    trial = ready(mac, None if limit == "no desk" else mac_window.for_platform("darwin"), **(limit if isinstance(limit, dict) else {}))
    if limit == "private":
        trial.session._private = True
    if limit == "no driver":
        trial.session._driving = None
    if limit == "background":
        await trial.session.handle(Command("start", {"task": "t", "text": "left half", "mode": "act", "background": True}))
        await _wait_for(trial._events, "done", "failed")
        await trial.session.close()
    else:
        await trial.says("left half")
    assert not mac.calls and len(trial.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_a_preview_reads_no_menu(mac: Mac, mode: str) -> None:
    trial = ready(mac, mac_window.for_platform("darwin"))
    trial.mode = mode
    await trial.says("left half")
    assert not mac.calls and "left half" in trial.said[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["ignored", "gone", "error", "moving"])
async def test_never_done_when_it_cannot_be_seen(mac: Mac, monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    def breaks() -> None:
        mac.broken = change == "error"
        mac.obeys = change not in ("ignored", "gone")
        if change == "gone":
            mac.window = 99
        if change == "moving":
            places = iter(range(10 ** 6))
            monkeypatch.setattr(mac_frames, "frame", lambda window: (0, 31, 500 + next(places) % 9, 708))

    mac.before_press = breaks
    monkeypatch.setattr(mac_window.instant, "desktop_target_reader", lambda platform: lambda: instant.Target("TextEdit", 34))
    trial = await asks(mac, "left half")
    assert trial.kinds[-1] == "failed" and mac.pressed == ["Left"] and not trial.planner.queries
    assert ("may or may not" in trial.said[0]) == (change == "error")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["window", "stop", "pause", "private", "app closed"])
async def test_a_change_after_the_menu_was_read_stops_it(mac: Mac, change: str) -> None:
    trial = ready(mac, mac_window.for_platform("darwin"))
    real, waits = mac.call, asyncio.Event()
    read = asyncio.Event()

    async def held(title: str, code: str, **more: object) -> dict:
        came = await real(title, code, **more)
        if title == mac_window.READ_TITLE:
            read.set()
            await waits.wait()
        return came

    mac.call = held
    await trial.session.handle(Command("start", {"task": "t", "text": "left half", "mode": "act"}))
    await asyncio.wait_for(read.wait(), 2)
    match change:
        case "window":
            mac.window = 35
        case "app closed":
            trial.session.input_ended()
        case "private":
            await trial.session.handle(Command("private_mode", {"on": True}))
            await trial.session.handle(Command("private_mode", {"on": False}))
        case _:
            await trial.session.handle(Command(change, {"task": "t"}))
    if change == "pause":
        await trial.session.handle(Command("resume", {"task": "t"}))
    waits.set()
    await asyncio.sleep(0.05)
    await trial.session.close()
    assert not mac.pressed and not trial.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["private", "driver busy"])
async def test_a_call_that_did_not_go_is_not_called_unsure(mac: Mac, why: str) -> None:
    trial = ready(mac, mac_window.for_platform("darwin"))
    real = trial.session._ask_driver

    async def withdrawn(title: str, code: str, timeout: float, may: Callable[[], bool]) -> dict | None:
        if title == mac_window.PRESS_TITLE:
            if why == "driver busy":
                return None
            trial.session._privacy_changes += 1
        return await real(title, code, timeout, may)

    trial.session._ask_driver = withdrawn
    await trial.says("left half")
    assert not mac.pressed and trial.kinds[-1] == "done" and trial.said[0].startswith("Not run")


WIDE = (1000, 0, 2000, 1000)
FRONT = mac_window.Front("TextEdit", 34, (1079, 56, 1752, 495), WIDE, (WIDE,))


@pytest.mark.parametrize("kind,now,done", [
    ("left", (1000, 31, 1500, 960), True), ("left", (1500, 31, 2000, 960), False), ("left", (1000, 31, 2000, 960), False),
    ("left", (1000, 0, 1350, 700), True), ("left", (1000, 0, 1349, 700), False), ("left", (1000, 0, 1350, 699), False),
    ("left", (1000, 0, 1800, 700), True), ("left", (1000, 0, 1801, 700), False), ("left", (1250, 0, 1750, 900), False),
    ("left", (1249, 0, 1750, 900), True), ("right", (1250, 0, 1750, 900), False), ("right", (1251, 0, 1750, 900), True),
    ("right", (1200, 0, 2000, 900), True), ("right", (1000, 0, 1500, 900), False), ("right", (1500, 0, 2000, 699), False),
    ("maximize", (1100, 31, 1900, 731), True), ("maximize", (1100, 31, 1899, 731), False), ("maximize", (1100, 31, 1900, 730), False),
    ("fullScreen", WIDE, True), ("fullScreen", (1000, 38, 2000, 1000), True), ("fullScreen", (1000, 31, 2000, 960), False),
    ("fullScreen", FRONT.box, False), ("fullScreen", (1000, 0, 1990, 1000), False), ("fullScreen", (1010, 0, 2000, 1000), False),
    ("restore", WIDE, True), ("restore", FRONT.box, False), ("leaveFullScreen", FRONT.box, False), ("leaveFullScreen", (1100, 31, 1900, 731), True), ("leaveFullScreen", WIDE, False),
    ("back", (1002, 33, 1498, 958), True), ("back", (1003, 31, 1500, 960), False), ("back", (997, 31, 1500, 960), False),
])
def test_what_counts_as_done(kind: str, now: Box, done: bool) -> None:
    assert mac_window.reached(kind, FRONT, now, (1000, 31, 1500, 960)) == done


@pytest.mark.asyncio
@pytest.mark.parametrize("words,start,said", [
    ("full screen", START, "The window is full screen."), ("exit full screen", SCREEN, "Left full screen."), ("全屏", START, "窗口已全屏显示。"),
])
async def test_the_window_server_has_no_entry_during_the_way_to_full_screen(mac: Mac, monkeypatch: pytest.MonkeyPatch, words: str,
                                                                           start: Box, said: str) -> None:
    mac.box, mac.full, mac.previous = start, start == SCREEN, START if start == SCREEN else None
    away: list[None] = []
    mac.before_press = lambda: away.extend([None] * 20)
    monkeypatch.setattr(mac_frames, "frame", lambda window: away.pop() if away else mac.box)
    trial = await asks(mac, words)
    assert trial.said == [said] and not away and not trial.planner.queries


@pytest.mark.parametrize("looks,done", [([False] * 4, True), ([True, True] + [False] * 4, True), ([False, False, True, False, False, False], False), ([True] * 6, False)])
def test_a_minimized_window_stays_away(mac: Mac, monkeypatch: pytest.MonkeyPatch, looks: list[bool], done: bool) -> None:
    """The window server has no entry for it. A window that comes back was only moving."""
    seen = iter(looks)
    monkeypatch.setattr(mac_window, "_LOOKS", len(looks))
    monkeypatch.setattr(mac_frames, "frame", lambda window: None)
    monkeypatch.setattr(mac_frames, "on_screen", lambda window: next(seen))
    front = mac_window.Front("TextEdit", 34, START, SCREEN, (SCREEN,))
    assert mac_window.Desk().settled("minimize", front, None) == (front if done else None)


def test_rest_starts_again_after_the_window_was_away(mac: Mac, monkeypatch: pytest.MonkeyPatch) -> None:
    places = iter([LEFT, LEFT, LEFT, None, LEFT, LEFT, LEFT])
    monkeypatch.setattr(mac_window, "_LOOKS", 7)
    monkeypatch.setattr(mac_frames, "frame", lambda window: next(places))
    front = mac_window.Front("TextEdit", 34, START, SCREEN, (SCREEN,))
    assert mac_window.Desk().settled("left", front, None) is None and next(places, "none") == "none"


@pytest.mark.parametrize("looks,moves,rests", [(4, 0, True), (3, 0, False), (6, 2, True), (6, 3, False)])
def test_a_window_counts_once_it_rests(mac: Mac, monkeypatch: pytest.MonkeyPatch, looks: int, moves: int, rests: bool) -> None:
    places = iter([(0, 31, 500 + step, 708) for step in range(moves)] + [LEFT] * looks)
    monkeypatch.setattr(mac_window, "_LOOKS", looks)
    monkeypatch.setattr(mac_frames, "frame", lambda window: next(places))
    front = mac_window.Front("TextEdit", 34, START, SCREEN, (SCREEN,))
    after = mac_window.Desk().settled("left", front, None)
    assert after == (mac_window.Front("TextEdit", 34, LEFT, SCREEN, (SCREEN,)) if rests else None)


@pytest.mark.parametrize("kind,now", [("left", (0, 0, 500, 900)), ("right", (2500, 0, 3000, 900)), ("maximize", (2000, 0, 3000, 1000)), ("fullScreen", (0, 0, 1000, 1000))])
def test_a_place_on_another_display_does_not_count(kind: str, now: Box) -> None:
    displays = ((0, 0, 1000, 1000), WIDE, (2000, 0, 3000, 1000))
    front = mac_window.Front("TextEdit", 34, (1079, 56, 1752, 495), WIDE, displays)
    assert not mac_window.reached(kind, front, now, None)


def test_a_display_below_another() -> None:
    below = mac_window.Front("TextEdit", 34, START, (0, 1000, 1000, 2000), ((0, 1000, 1000, 2000),))
    assert mac_window.reached("maximize", below, (0, 1031, 1000, 1800), None)
    assert not mac_window.reached("maximize", below, (0, 1031, 1000, 1700), None)


@pytest.mark.asyncio
async def test_what_the_model_answers_after_a_handoff_is_read_aloud(mac: Mac) -> None:
    async def model(conversation: str, on_event: object, authorize: object) -> str:
        return "The model moved it."

    mac.disabled = {"Left"}
    desk = Driving(mac, lambda _: None).desktop

    async def call(title: str, code: str, timeout: float, may: Callable[[], bool]) -> dict | None:
        return await desk.call(title, code) if may() else None

    access = LocalAccess(lambda: 1, model, None, None)
    agent = mac_window.MacWindow("left", False, mac_window.Desk(), access, CommandPreview("act", AsyncMock()), call)
    agent.bind(1)
    said = await agent.run("left half", "c", Mock(), AsyncMock(return_value=None))
    assert said == "The model moved it." and agent.aloud(said, "") == said


def test_back_needs_a_place(mac: Mac) -> None:
    assert not mac_window.reached("back", FRONT, LEFT, None)


@pytest.mark.parametrize("middle,display", [((0, 0), SCREEN), ((1023, 767), SCREEN), ((1024, 0), SECOND), ((-1, 5), None), ((5, 768), None), ((5, -1), None)])
def test_the_display_with_the_middle(middle: tuple[int, int], display: Box | None) -> None:
    x, y = middle
    assert mac_window.display_of((x - 10, y - 20, x + 10, y + 20), (SCREEN, SECOND)) == display


@pytest.mark.parametrize("result", [None, {"isError": True, "content": [{"text": "openskydive-window: ready"}]}, {}, {"content": [{"text": "ready"}, {}]}])
def test_an_answer_that_says_nothing(result: dict | None) -> None:
    assert mac_window.came_of(result) is None


def test_a_strange_app_name_stays_text() -> None:
    code = mac_window.menu_code("It's \"x\"\\", "left", True)
    assert ast.parse(code).body[0].value.args[0].value == "It's \"x\"\\"


def test_only_a_mac_has_these_menus() -> None:
    assert mac_window.for_platform("win32") is None and mac_window.for_platform("linux") is None
