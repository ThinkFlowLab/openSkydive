import ctypes
from unittest.mock import Mock

import pytest

from openskydive_bridge import app_switch, foreground
from tests.test_local_answers import Told
from tests.test_show_app import NewProcess, User32


class Desktop(User32):
    def __init__(self) -> None:
        super().__init__()
        self.windows = [(21, "Notes", "Browser"), (33, "Work", "Notify")]
        self.pids = {21: 101, 33: 102, self.front: 90}
        self.labels = {33: ("Notes", "app.notes")}
        self.hidden: set[int] = set()

    def GetWindowThreadProcessId(self, window: int, pid: object) -> int:
        ctypes.cast(pid, ctypes.POINTER(ctypes.c_ulong))[0] = self.pids[window]
        return 555

    def IsWindowEnabled(self, window: int) -> bool:
        return True


@pytest.fixture
def desktop(monkeypatch: pytest.MonkeyPatch) -> Desktop:
    desk = Desktop()
    view = foreground.WindowsShow(desk, object(), lambda: desk.windows, NewProcess(desk), lambda hwnd: desk.labels.get(hwnd, ()))
    monkeypatch.setattr(foreground, "is_cloaked", lambda hwnd: hwnd in desk.hidden)
    monkeypatch.setattr(foreground, "app_shower", lambda platform: view)
    return desk


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["switch to Notes", "切换到Notify"])
async def test_switch_uses_a_registered_name_or_executable_without_title_fallback(desktop: Desktop, words: str) -> None:
    told = Told()
    told.session.use_switch(app_switch.for_platform("win32"))
    await told.says(words)
    assert desktop.front == 33 and not told.planner.queries and told.kinds[-1] == "done"
    assert desktop.calls == [("SetForegroundWindow", 33)]


@pytest.mark.parametrize("name", ["Work", "Not", "openSkydive", "ApplicationFrameHost", "Missing"])
def test_title_prefix_and_shell_hosts_are_not_app_names(desktop: Desktop, name: str) -> None:
    desktop.windows += [(44, "Tools", "ApplicationFrameHost"), (55, "Help", "openSkydive")]
    resolve = app_switch.for_platform("win32")
    assert resolve and resolve(name) is None and not desktop.calls


@pytest.mark.parametrize("change", ["duplicate", "absent", "new-process", "withdrawn", "cloaked", "disabled", "no-pid"])
def test_switch_rechecks_identity_and_permission(desktop: Desktop, change: str) -> None:
    resolve = app_switch.for_platform("win32")
    assert resolve
    show = resolve("Notes")
    assert show
    if change == "duplicate":
        desktop.windows.append((21, "Other", "Notes"))
    elif change == "absent":
        desktop.windows.clear()
    elif change == "new-process":
        desktop.pids[33] += 1
    elif change == "no-pid":
        desktop.pids[33] = 0
    elif change == "cloaked":
        desktop.hidden.add(33)
    elif change == "disabled":
        desktop.IsWindowEnabled = Mock(return_value=False)
    assert not show(lambda: change != "withdrawn")
    assert not desktop.calls


@pytest.mark.asyncio
async def test_ambiguous_request_goes_to_the_model_once(desktop: Desktop) -> None:
    desktop.labels[21] = ("Notes",)
    told = Told()
    told.session.use_switch(app_switch.for_platform("win32"))
    await told.says("switch to Notes")
    assert not desktop.calls and len(told.planner.queries) == 1


def test_an_app_already_in_front_needs_no_activation(desktop: Desktop) -> None:
    desktop.front = 33
    resolve = app_switch.for_platform("win32")
    assert resolve
    show = resolve("Notes")
    assert show and show(lambda: True)
    assert not desktop.calls


def test_recheck_the_grant_after_listing_windows(desktop: Desktop, monkeypatch: pytest.MonkeyPatch) -> None:
    granted = True
    resolve = app_switch.for_platform("win32")
    assert resolve
    show = resolve("Notes")
    assert show

    def withdrawn(handle: int) -> bool:
        nonlocal granted
        granted = False
        return False

    monkeypatch.setattr(foreground, "is_cloaked", withdrawn)
    assert not show(lambda: granted) and not desktop.calls


def test_replaced_process_during_switch_is_not_success(desktop: Desktop, monkeypatch: pytest.MonkeyPatch) -> None:
    def replace_process(handle: int) -> bool:
        desktop.pids[handle] += 1
        desktop.front = handle
        return True

    monkeypatch.setattr(desktop, "SetForegroundWindow", replace_process)
    resolve = app_switch.for_platform("win32")
    assert resolve
    show = resolve("Notes")
    assert show and not show(lambda: True)


def test_missing_windows_interface_cannot_resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(foreground, "app_shower", lambda platform: None)
    resolve = app_switch.for_platform("win32")
    assert resolve and resolve("Notes") is None


def test_unreadable_process_id_refuses_the_switch(desktop: Desktop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "GetWindowThreadProcessId", lambda window, pointer: 0)
    resolve = app_switch.for_platform("win32")
    assert resolve and resolve("Notes") is None


def test_a_different_app_wins_focus_before_verification(desktop: Desktop, monkeypatch: pytest.MonkeyPatch) -> None:
    desktop.front = 33
    resolve = app_switch.for_platform("win32")
    assert resolve
    show = resolve("Notes")
    assert show
    monkeypatch.setattr(desktop, "GetForegroundWindow", Mock(side_effect=[33, 21]))
    assert not show(lambda: True)
    assert not desktop.calls
