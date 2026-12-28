from collections.abc import Callable
from itertools import chain, repeat
from unittest.mock import Mock

import pytest

from openskydive_bridge import foreground, session, window_size, window_tile
from tests.test_local_answers import Told


@pytest.mark.asyncio
@pytest.mark.parametrize("text,kind", [
    ("put this window on the left half", "left"), ("把当前窗口放到左半屏", "left"),
    ("right half", "right"), ("右半屏", "right"), ("put it back", "back"), ("把窗口放回原位", "back"),
    ("move to the other screen", "other"), ("移到另一个屏幕", "other"),
])
async def test_whole_request(text: str, kind: str) -> None:
    trial = Told()
    send = Mock(return_value=True)
    trial.session.use_window_size(lambda key: send if key == kind else None)
    await trial.says(text)
    assert not trial.planner.queries and trial.kinds[-1] == "done"
    send.assert_called_once()


@pytest.mark.parametrize("words", ["right", "go back", "put this on the left half and delete it", "Notes left", "左半屏然后关闭", "take it back"])
def test_other_requests(words: str) -> None:
    assert window_size.requested(words) is None


class TextUndo(session.UndoAgent):
    def __init__(self, *given: object, **named: object) -> None:
        raise RuntimeError("put the text back")


@pytest.mark.asyncio
@pytest.mark.parametrize("before,back", [("left half", True), ("move to the other screen", True), ("minimize", False),
                                         ("Notepad left, Explorer right", True), ("Notepad放左边，Explorer放右边", True)])
async def test_put_it_back_is_about_the_window_when_that_was_moved_last(before: str, back: bool) -> None:
    trial = Told()
    asked: list[str] = []
    trial.session._undo = Mock(typed=[], fields=[])

    def typed_before(key: str) -> bool:
        trial.session._undo.typed = ["a text typed by the task before"]
        return True

    trial.session.use_window_size(lambda key: asked.append(key) or (lambda allowed: typed_before(key)))
    trial.session.use_window_pair(lambda pair: lambda allowed: typed_before(pair[0]))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(session, "UndoAgent", TextUndo)
        if back:
            await trial.says(before, "put it back")
            assert asked[-1] == "back" and trial.said[-1] == "Returned the window to its previous position."
        else:
            with pytest.raises(RuntimeError, match="put the text back"):
                await trial.says(before, "put it back")


AREA = (-1601, 25, 0, 900)
SECOND = (0, 0, 1300, 800)
OLD = (-1400, 40, -700, 440)
FRONT = ("Example", "11:22")
LEFT, RIGHT = (-1601, 25, -801, 900), (-801, 25, 0, 900)


def shared(area: window_tile.Box, box: window_tile.Box) -> int:
    return max(0, min(area[2], box[2]) - max(area[0], box[0])) * max(0, min(area[3], box[3]) - max(area[1], box[1]))


class Desk:
    """Two displays and one window. Its resize border of 7 pixels on three sides is invisible, as on Windows 10 and 11."""

    def __init__(self) -> None:
        self.active: tuple[str, str] | None = FRONT
        self.box, self.areas, self.eligible = OLD, (AREA, SECOND), True
        self.context, self.border = 7, 7
        self.sent: list[window_tile.Box] = []
        self.lands: Callable[[window_tile.Box], window_tile.Box] = lambda box: box
        self.accepts, self.reads = True, True
        self.IsZoomed = Mock(side_effect=lambda handle: self.maximized)
        self.maximized, self.obeys = False, True
        self.normal = OLD
        self.shown: list[int] = []

    def SetThreadDpiAwarenessContext(self, context: int) -> int:
        before, self.context = self.context, context
        return before

    def visible(self, handle: int, number: int, rect: object) -> None:
        assert (number, self.context) == (9, -4), "read in physical pixels"
        if not self.reads:
            raise OSError
        rect.left, rect.top, rect.right, rect.bottom = self.box

    def GetWindowRect(self, handle: int, out: object) -> bool:
        assert (handle, self.context) == (22, -4)
        x, y, right, bottom = self.box
        rect = out._obj
        rect.left, rect.top, rect.right, rect.bottom = x - self.border, y, right + self.border, bottom + self.border
        return self.reads

    def ShowWindowAsync(self, handle: int, how: int) -> bool:
        assert handle == 22
        self.shown.append(how)
        if not self.obeys:
            return True
        if how == 3:  # Windows takes the screen that has most of the window
            self.normal, self.box = self.box, max(self.areas, key=lambda area: shared(area, self.box))
        else:
            assert how == 9
            self.box = self.normal
        self.maximized = how == 3
        return True

    def SetWindowPos(self, handle: int, after: None, x: int, y: int, width: int, height: int, flags: int) -> bool:
        assert (handle, after, flags, self.context) == (22, None, 0x4214, -4)
        box = x + self.border, y, x + width - self.border, y + height - self.border
        self.sent.append(box)
        if self.accepts:
            self.box = self.lands(box)
        return self.accepts


def looks(read: Callable[[], bool]) -> bool:
    return any(read() for _ in range(9))


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch) -> Desk:
    desk = Desk()
    monkeypatch.setattr(window_size.foreground, "shortcut_window", lambda: desk.active)
    monkeypatch.setattr(window_size.foreground, "window_attribute", desk.visible)
    monkeypatch.setattr(window_tile, "workspaces", lambda user: desk.areas)
    monkeypatch.setattr(window_tile, "settled", looks)
    monkeypatch.setattr(window_size, "_eligible", lambda user, handle, kind: desk.eligible)
    return desk


@pytest.mark.parametrize("kind,wanted", [("left", LEFT), ("right", RIGHT), ("other", (163, 13, 731, 379))])
def test_move_and_once_only_undo(desk: Desk, kind: str, wanted: window_tile.Box) -> None:
    move = window_size.for_user(desk)
    assert move("back") is None
    assert move(kind)(lambda: True)
    assert desk.box == wanted
    assert move("back")(lambda: True)
    assert desk.box == OLD
    assert move("back") is None
    assert len(desk.sent) == 2 and desk.context == 7


@pytest.mark.parametrize("start,area,kind,wanted", [
    (LEFT, (0, 0, 1300, 800), "other", (0, 0, 649, 800)),
    ((0, 0, 1300, 800), (-1601, 25, 0, 900), "other", (-1601, 25, 0, 900)),
    ((600, 400, 1300, 800), AREA, "left", (0, 0, 650, 800)),
    ((600, 400, 1400, 1000), AREA, "right", (650, 0, 1300, 800)),
    ((-300, -30, 1000, 400), AREA, "left", (0, 0, 650, 800)),
])
def test_the_screen_is_the_one_with_the_middle_of_the_window(desk: Desk, start: window_tile.Box, area: window_tile.Box,
                                                            kind: str, wanted: window_tile.Box) -> None:
    desk.box = start
    assert window_size.for_user(desk)(kind)(lambda: True)
    assert desk.box == wanted


@pytest.mark.parametrize("middle,wanted", [((0, 0), (0, 0, 650, 800)), ((-1, 25), LEFT), ((-1601, 25), LEFT),
                                           ((1299, 799), (0, 0, 650, 800)), ((1300, 9), None), ((9, 800), None),
                                           ((-1602, 25), None), ((-1601, 24), None), ((9, 55), (0, 0, 650, 800))])
def test_the_edges_of_a_screen(desk: Desk, middle: tuple[int, int], wanted: window_tile.Box | None) -> None:
    x, y = middle
    desk.box = x - 100, y - 50, x + 100, y + 50
    apply = window_size.for_user(desk)("left")
    assert (apply is None) == (wanted is None)
    if apply:
        assert apply(lambda: True) and desk.box == wanted


@pytest.mark.parametrize("event", ["other", "resized", "layout", "permission", "maximized", "disabled", "refused", "ignored", "unread"])
def test_change_before_move_or_failed_move(desk: Desk, event: str) -> None:
    move = window_size.for_user(desk)
    apply = move("left")
    match event:
        case "other":
            desk.active = ("Example", "11:23")
        case "resized":
            desk.box = (-1400, 40, -700, 441)
        case "layout":
            desk.areas = (AREA,)
        case "maximized":
            desk.maximized = True
        case "disabled":
            desk.eligible = False
        case "refused":
            desk.accepts = False
        case "ignored":
            desk.lands = lambda box: OLD
        case "unread":
            desk.reads = False
    assert not apply(lambda: event != "permission")
    assert len(desk.sent) == int(event in ("refused", "ignored"))
    assert desk.context == 7
    desk.reads = True
    assert move("back") is None


@pytest.mark.parametrize("event", ["wrong window", "moved", "screen", "last"])
def test_only_last_observed_move_can_be_undone(desk: Desk, event: str) -> None:
    move = window_size.for_user(desk)
    assert move("left")(lambda: True)
    assert move("right")(lambda: True)
    match event:
        case "wrong window":
            desk.active = ("Example", "12:22")
        case "moved":
            desk.box = OLD
        case "screen":
            desk.areas = (AREA,)
        case "last":
            assert move("back")(lambda: True)
            assert desk.box == LEFT
    assert move("back") is None


def test_an_undo_is_for_the_move_it_was_asked_after(desk: Desk) -> None:
    move = window_size.for_user(desk)
    assert move("left")(lambda: True)
    first = move("back")
    assert move("right")(lambda: True)
    assert move("left")(lambda: True)
    assert not first(lambda: True)
    assert desk.box == LEFT


@pytest.mark.parametrize("areas", [(), (AREA,), (AREA, SECOND, (2200, 0, 3300, 880)), (AREA, AREA)])
def test_other_display_requires_one_destination(desk: Desk, areas: tuple[window_tile.Box, ...]) -> None:
    desk.areas = areas
    assert window_size.for_user(desk)("other") is None


@pytest.mark.parametrize("event", ["scaled", "too small", "stopped", "slow"])
def test_an_app_that_resizes_itself_on_a_screen_with_other_scaling(desk: Desk, event: str) -> None:
    grown = (163, 13, 1015, 562)
    allowed = Mock(return_value=True)

    def lands(box: window_tile.Box) -> window_tile.Box:
        desk.border = 11
        allowed.return_value = event != "stopped"
        return grown if len(desk.sent) == 1 or event == "too small" else box

    desk.lands = lands
    if event == "slow":
        between = iter([(163, 13, 731 + step, 379) for step in (90, 60, 30)])
        desk.lands = lambda box: (163, 13, 851, 379)
        real = desk.visible

        def visible(handle: int, number: int, rect: object) -> None:
            if desk.sent:
                desk.box = next(between, (163, 13, 731, 379))
            real(handle, number, rect)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(window_size.foreground, "window_attribute", visible)
            assert window_size.for_user(desk)("other")(allowed)
        assert len(desk.sent) == 1
        return
    assert window_size.for_user(desk)("other")(allowed) == (event == "scaled")
    assert len(desk.sent) == (1 if event == "stopped" else 2)
    assert desk.box == ((163, 13, 731, 379) if event == "scaled" else grown)


@pytest.mark.parametrize("off,done", [(0, True), (2, True), (-2, True), (3, False), (-3, False)])
def test_rounding_of_an_app_that_does_not_scale_itself(desk: Desk, off: int, done: bool) -> None:
    desk.lands = lambda box: (box[0], box[1], box[2] + off, box[3])
    move = window_size.for_user(desk)
    assert move("left")(lambda: True) == done
    assert (move("back") is not None) == done


@pytest.mark.asyncio
@pytest.mark.parametrize("words,box,said", [
    ("left half", LEFT, "The window is already on the left half."), ("左半屏", LEFT, "窗口已经在左半屏。"),
    ("right half", RIGHT, "The window is already on the right half."), ("右半屏", RIGHT, "窗口已经在右半屏。"),
])
async def test_say_that_the_window_is_there_already(desk: Desk, words: str, box: window_tile.Box, said: str) -> None:
    desk.box = box
    trial = Told()
    trial.session.use_window_size(window_size.for_user(desk))
    await trial.says(words)
    assert trial.said == [said] and not trial.planner.queries and not desk.sent


@pytest.mark.parametrize("change", ["permission", "moved"])
def test_a_window_that_left_its_half_is_not_there_already(desk: Desk, change: str) -> None:
    desk.box = LEFT
    answer = window_size.for_user(desk)("already left")
    if change == "moved":
        desk.box = OLD
    assert not answer(lambda: change != "permission")
    assert desk.context == 7


@pytest.fixture
def maximized(desk: Desk) -> Desk:
    desk.maximized, desk.box = True, AREA
    return desk


@pytest.mark.parametrize("kind,box,normal", [("left", LEFT, LEFT), ("right", RIGHT, RIGHT), ("other", SECOND, (163, 13, 731, 379))])
def test_a_maximized_window_moves_and_goes_back(maximized: Desk, kind: str, box: window_tile.Box, normal: window_tile.Box) -> None:
    move = window_size.for_user(maximized)
    assert move(kind)(lambda: True)
    assert maximized.box == box and maximized.maximized == (kind == "other")
    assert maximized.sent == [normal]
    assert move("back")(lambda: True)
    assert (maximized.box, maximized.normal, maximized.maximized) == (AREA, OLD, True)
    assert move("back") is None


@pytest.mark.parametrize("change", ["ignored", "permission", "closed", "stays normal"])
def test_a_maximized_window_that_does_not_follow(maximized: Desk, change: str) -> None:
    move = window_size.for_user(maximized)
    apply = move("other" if change == "stays normal" else "left")
    real = maximized.ShowWindowAsync
    allowed = Mock(return_value=True)

    def shows(handle: int, how: int) -> bool:
        maximized.obeys = change != "ignored" and (change, how) != ("stays normal", 3)
        real(handle, how)
        allowed.return_value = change != "permission"
        maximized.eligible = change != "closed"
        return True

    maximized.ShowWindowAsync = shows
    assert not apply(allowed)
    assert len(maximized.sent) == int(change == "stays normal")
    assert move("back") is None


SMALL, LARGE = (0, 0, 1280, 720), (1280, 0, 3200, 1080)


@pytest.mark.parametrize("kind,box,maximized_there", [("other", SMALL, True), ("left", (1280, 0, 2240, 1080), False), ("right", (2240, 0, 3200, 1080), False)])
@pytest.mark.parametrize("normal", [(300, 300, 2200, 1000), (100, 100, 900, 600), (1400, 100, 2000, 600), (5000, 0, 5400, 300)])
def test_the_screen_is_the_one_where_the_window_is_maximized(desk: Desk, kind: str, box: window_tile.Box, maximized_there: bool,
                                                             normal: window_tile.Box) -> None:
    """The restored place can be on another screen or on two."""
    desk.areas, desk.box, desk.normal, desk.maximized = (SMALL, LARGE), LARGE, normal, True
    move = window_size.for_user(desk)
    assert move(kind)(lambda: True)
    assert (desk.box, desk.maximized) == (box, maximized_there)
    assert not maximized_there or shared(SMALL, desk.normal) == (desk.normal[2] - desk.normal[0]) * (desk.normal[3] - desk.normal[1])
    assert move("back")(lambda: True)
    assert (desk.box, desk.maximized) == (LARGE, True)
    if shared(LARGE, normal) > shared(SMALL, normal):
        assert desk.normal == normal


def test_a_window_that_is_maximized_on_the_wrong_screen_is_not_done(maximized: Desk) -> None:
    move = window_size.for_user(maximized)
    apply = move("other")
    real = maximized.ShowWindowAsync

    def shows(handle: int, how: int) -> bool:
        real(handle, how)
        if how == 3:
            maximized.box = AREA
        return True

    maximized.ShowWindowAsync = shows
    assert not apply(lambda: True) and move("back") is None


@pytest.mark.parametrize("change", ["focus", "layout"])
def test_a_change_while_the_window_is_restored_stops_the_move(maximized: Desk, change: str) -> None:
    move = window_size.for_user(maximized)
    apply = move("left")
    real = maximized.ShowWindowAsync

    def shows(handle: int, how: int) -> bool:
        real(handle, how)
        if change == "focus":
            maximized.active = ("Other", "12:23")
        else:
            maximized.areas = (AREA,)
        return True

    maximized.ShowWindowAsync = shows
    assert not apply(lambda: True) and not maximized.sent


@pytest.mark.parametrize("change", ["other window", "no window"])
def test_a_change_while_the_window_is_maximized_again_is_not_done(maximized: Desk, change: str) -> None:
    move = window_size.for_user(maximized)
    apply = move("other")
    real = maximized.ShowWindowAsync

    def shows(handle: int, how: int) -> bool:
        real(handle, how)
        if how == 3:
            maximized.active = ("Other", "12:23") if change == "other window" else None
        return True

    maximized.ShowWindowAsync = shows
    assert not apply(lambda: True)
    maximized.active = FRONT
    assert move("back") is None


@pytest.mark.parametrize("box,wanted", [
    ((120, 230, 300, 400), (120, 230, 300, 400)), ((0, 0, 200, 100), (100, 200, 300, 300)), ((1000, 900, 1300, 1100), (800, 600, 1100, 800)),
    ((0, 0, 5000, 5000), (100, 200, 1100, 800)), ((900, 100, 1200, 900), (800, 200, 1100, 800)),
])
def test_all_of_a_restored_place_on_one_screen(box: window_tile.Box, wanted: window_tile.Box) -> None:
    assert window_tile._inside((100, 200, 1100, 800), box) == wanted


@pytest.mark.parametrize("box,stays", [
    ((1100, 10, 1500, 110), True), ((1000, 10, 1560, 110), False), ((1000, 10, 1561, 110), True), ((1300, 730, 1500, 1200), True),
    ((100, 100, 900, 600), False), ((5000, 0, 5400, 300), False), ((1200, 700, 1300, 800), True), ((1200, 600, 1300, 800), False),
    ((1280, -200, 1281, 100), True), ((1180, 720, 1281, 730), True),
])
def test_where_windows_maximizes_a_window(box: window_tile.Box, stays: bool) -> None:
    """The screen with most of the window. Side by side, 1280 is the edge between them."""
    back = window_tile._maximizes_on(LARGE, box, (SMALL, LARGE))
    assert (back == box) == stays
    assert stays or shared(LARGE, back) == (box[2] - box[0]) * (box[3] - box[1])


def test_a_window_that_is_not_maximized_goes_back_exactly(desk: Desk) -> None:
    """Its middle is on the lower screen, and most of it on the other one."""
    start = (1000, 0, 1600, 700)
    desk.areas, desk.box = (SMALL, (1280, 300, 3200, 1380)), start
    move = window_size.for_user(desk)
    assert move("left")(lambda: True) and desk.box == (1280, 300, 2240, 1380)
    assert move("back")(lambda: True) and desk.box == start


def test_stop_after_the_move_leaves_the_window_as_it_is(maximized: Desk) -> None:
    move = window_size.for_user(maximized)
    assert not move("other")(lambda: not maximized.sent)
    assert maximized.sent and maximized.shown == [9] and not maximized.maximized


def test_a_maximized_window_that_looks_like_a_half_is_moved(maximized: Desk) -> None:
    maximized.box = LEFT
    move = window_size.for_user(maximized)
    assert move("already left") is None and move("left") is not None


def test_windows_bindings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(window_tile.ctypes, "WINFUNCTYPE", window_tile.ctypes.CFUNCTYPE, raising=False)
    user = Mock()
    window_tile.declare(user)
    assert user.SetThreadDpiAwarenessContext.restype == window_tile.wintypes.HANDLE
    user.GetMonitorInfoW.side_effect = lambda handle, out: setattr(out._obj.work, "right", handle) or True
    user.EnumDisplayMonitors.side_effect = lambda dc, clip, callback, ref: callback(23, dc, clip, ref) and callback(12, dc, clip, ref)
    assert window_tile.workspaces(user) == ((0, 0, 12, 0), (0, 0, 23, 0))
    assert user.EnumDisplayMonitors.call_args.args[-1] == 0
    user.GetMonitorInfoW.side_effect = None
    user.GetMonitorInfoW.return_value = user.GetWindowRect.return_value = False
    with pytest.raises(OSError):
        window_tile.workspaces(user)
    with pytest.raises(OSError):
        window_tile.place(user, 22, OLD)
    user.SetThreadDpiAwarenessContext.return_value = None
    with pytest.raises(OSError), window_tile.physical_pixels(user):
        pytest.fail("no physical pixels")


@pytest.mark.parametrize("status", [0, 1, -2147024809])
def test_window_attribute(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    query = Mock(return_value=status)
    monkeypatch.setattr(foreground.ctypes, "windll", Mock(dwmapi=Mock(DwmGetWindowAttribute=query)), raising=False)
    rect = foreground.wintypes.RECT()
    if status:
        with pytest.raises(OSError):
            foreground.window_attribute(22, 9, rect)
    else:
        foreground.window_attribute(22, 9, rect)
    assert query.call_args.args[:2] == (22, 9) and query.call_args.args[3] == foreground.ctypes.sizeof(rect)
    query.side_effect = lambda window, number, out, size: setattr(out._obj, "value", number) or 0
    assert foreground.is_cloaked(22) and query.call_args.args[1] == 14


@pytest.mark.parametrize("event", ["before", "after", "permission", "window", "pid", "duplicate", "sent"])
def test_query_failure_and_last_permission_check(desk: Desk, event: str) -> None:
    move = window_size.for_user(desk)
    if event == "before":
        desk.IsZoomed.side_effect = OSError
    if event == "duplicate":
        desk.areas = (AREA, AREA)
    apply = move("left")
    if event in ("before", "duplicate"):
        assert apply is None
        return
    if event == "after":
        desk.IsZoomed.side_effect = OSError
    if event in ("window", "pid", "sent"):
        active = FRONT if event == "sent" else None
        calls = chain([FRONT, active, active], repeat(("Example", "99:22")))
        if event == "pid":
            calls = iter([FRONT, ("Example", "99:22")])
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(window_size.foreground, "shortcut_window", lambda: next(calls))
            assert not apply(lambda: True)
    else:
        assert not apply(Mock(side_effect=[True, False]))
    assert len(desk.sent) == int(event == "sent")
    assert move("back") is None
