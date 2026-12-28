from unittest.mock import Mock

import pytest

from openskydive_bridge import window_size, window_tile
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


AREA = (-1601, 25, 0, 900)
SECOND = (0, 0, 1300, 800)
OLD = (-1400, 40, -700, 440)
FRONT = ("Example", "11:22")


@pytest.fixture
def desktop(monkeypatch: pytest.MonkeyPatch) -> Mock:
    fixture = Mock()
    fixture.active = FRONT
    fixture.box = OLD
    fixture.areas = (AREA, SECOND)
    fixture.eligible = True

    def send(user: object, handle: int, box: window_tile.Box) -> bool:
        assert handle == 22
        fixture.box = box
        return True

    fixture.send.side_effect = send
    monkeypatch.setattr(window_size.foreground, "shortcut_window", lambda: fixture.active)
    monkeypatch.setattr(window_tile, "place", fixture.send)
    monkeypatch.setattr(window_tile, "bounds", lambda user, handle: fixture.box)
    monkeypatch.setattr(window_tile, "workspaces", lambda user: fixture.areas)
    monkeypatch.setattr(window_tile, "settled", lambda read: read())
    monkeypatch.setattr(window_size, "_eligible", lambda user, handle, kind: fixture.eligible)
    fixture.IsZoomed.return_value = False
    return fixture


@pytest.mark.parametrize("kind,wanted", [
    ("left", (-1601, 25, -801, 900)), ("right", (-801, 25, 0, 900)), ("other", (201, 15, 901, 415)),
])
def test_move_and_once_only_undo(desktop: Mock, kind: str, wanted: window_tile.Box) -> None:
    move = window_size.for_user(desktop)
    assert move("back") is None
    assert move(kind)(lambda: True)
    assert desktop.box == wanted
    assert move("back")(lambda: True)
    assert desktop.box == OLD
    assert move("back") is None
    assert desktop.send.call_count == 2


@pytest.mark.parametrize("event", ["other", "resized", "layout", "permission", "maximized", "disabled", "refused", "ignored"])
def test_change_before_move_or_failed_move(desktop: Mock, event: str) -> None:
    move = window_size.for_user(desktop)
    apply = move("left")
    match event:
        case "other":
            desktop.active = ("Example", "11:23")
        case "resized":
            desktop.box = (-1400, 40, -700, 441)
        case "layout":
            desktop.areas = (AREA,)
        case "maximized":
            desktop.IsZoomed.return_value = True
        case "disabled":
            desktop.eligible = False
        case "refused" | "ignored":
            desktop.send.side_effect = None
            desktop.send.return_value = event == "ignored"
    assert not apply(lambda: event != "permission")
    assert desktop.send.call_count == int(event in ("refused", "ignored"))
    assert move("back") is None


@pytest.mark.parametrize("event", ["wrong window", "moved", "screen", "last"])
def test_only_last_observed_move_can_be_undone(desktop: Mock, event: str) -> None:
    move = window_size.for_user(desktop)
    assert move("left")(lambda: True)
    left = desktop.box
    assert move("right")(lambda: True)
    match event:
        case "wrong window":
            desktop.active = ("Example", "12:22")
        case "moved":
            desktop.box = OLD
        case "screen":
            desktop.areas = (AREA,)
        case "last":
            assert move("back")(lambda: True)
            assert desktop.box == left
    assert move("back") is None


@pytest.mark.parametrize("areas", [(), (AREA,), (AREA, SECOND, (2200, 0, 3300, 880)), (AREA, (0, 0, 200, 200))])
def test_other_display_requires_one_sufficient_destination(desktop: Mock, areas: tuple[window_tile.Box, ...]) -> None:
    desktop.areas = areas
    assert window_size.for_user(desktop)("other") is None


def test_windows_bindings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(window_tile.ctypes, "WINFUNCTYPE", window_tile.ctypes.CFUNCTYPE, raising=False)
    user = Mock()
    window_tile.declare(user)
    user.GetWindowRect.side_effect = lambda handle, out: setattr(out._obj, "left", -42) or True
    assert window_tile.bounds(user, 22) == (-42, 0, 0, 0)
    user.GetMonitorInfoW.side_effect = lambda handle, out: setattr(out._obj.work, "right", handle) or True
    user.EnumDisplayMonitors.side_effect = lambda dc, clip, callback, ref: callback(23, dc, clip, ref) and callback(12, dc, clip, ref)
    assert window_tile.workspaces(user) == ((0, 0, 12, 0), (0, 0, 23, 0))
    assert user.EnumDisplayMonitors.call_args.args[-1] == 0
    assert window_tile.place(user, 22, OLD)
    user.SetWindowPos.assert_called_once_with(22, None, -1400, 40, 700, 400, 0x4214)
    user.GetWindowRect.side_effect = user.GetMonitorInfoW.side_effect = None
    user.GetWindowRect.return_value = user.GetMonitorInfoW.return_value = False
    with pytest.raises(OSError):
        window_tile.bounds(user, 22)
    with pytest.raises(OSError):
        window_tile.workspaces(user)


@pytest.mark.parametrize("event", ["before", "after", "permission", "window", "pid", "span", "duplicate", "sent"])
def test_query_failure_and_last_permission_check(desktop: Mock, event: str) -> None:
    move = window_size.for_user(desktop)
    if event == "before":
        desktop.IsZoomed.side_effect = OSError
    if event == "span":
        desktop.box = (-400, 20, 400, 450)
    if event == "duplicate":
        desktop.areas = (AREA, AREA)
    apply = move("left")
    if event in ("before", "span", "duplicate"):
        assert apply is None
        return
    if event == "after":
        desktop.IsZoomed.side_effect = OSError
    if event in ("window", "pid", "sent"):
        active = FRONT if event == "sent" else None
        calls = iter([FRONT, active, ("Example", "99:22")])
        if event == "pid":
            calls = iter([FRONT, ("Example", "99:22")])
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(window_size.foreground, "shortcut_window", lambda: next(calls))
            assert not apply(lambda: True)
    else:
        assert not apply(Mock(side_effect=[True, False]))
    assert desktop.send.call_count == int(event == "sent")
    assert move("back") is None


@pytest.mark.parametrize("old", [(0, 0, 0, 90), (50, 75, 120, 75)])
def test_empty_window_cannot_move(desktop: Mock, old: window_tile.Box) -> None:
    desktop.box = old
    assert window_size.for_user(desktop)("left") is None


@pytest.mark.parametrize("kind,expected", [
    ("other", (-800, -500, -100, -100)), ("left", (0, 0, 650, 800)), ("right", (650, 0, 1300, 800)),
])
def test_window_at_lower_right_of_larger_screen(desktop: Mock, kind: str, expected: window_tile.Box) -> None:
    desktop.areas = ((-900, -600, -100, -100), SECOND)
    desktop.box = (600, 400, 1300, 800)
    assert window_size.for_user(desktop)(kind)(lambda: True)
    assert desktop.box == expected
