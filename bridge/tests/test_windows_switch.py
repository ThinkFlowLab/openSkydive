import ctypes
from unittest.mock import Mock

import pytest

from openskydive_bridge import app_switch, foreground, instant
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


@pytest.mark.parametrize("during", ["read", "restore", "verify"])
def test_withdrawal_during_a_window_call_prevents_more_changes(desktop: Desktop, monkeypatch: pytest.MonkeyPatch, during: str) -> None:
    granted = True
    resolve = app_switch.for_platform("win32")
    assert resolve
    show = resolve("Notes")
    assert show

    def withdraw() -> None:
        nonlocal granted
        granted = False

    def minimized(handle: int) -> bool:
        if during == "read":
            withdraw()
        return during != "verify"

    restore = desktop.ShowWindow

    def restoring(handle: int, state: int) -> None:
        restore(handle, state)
        withdraw()

    monkeypatch.setattr(desktop, "IsIconic", minimized)
    monkeypatch.setattr(desktop, "ShowWindow", restoring)
    if during == "verify":
        desktop.front = 33
        readings = iter([True, False])

        def front() -> int:
            if not next(readings):
                withdraw()
            return desktop.front

        monkeypatch.setattr(desktop, "GetForegroundWindow", front)
    assert not show(lambda: granted)
    assert [call[0] for call in desktop.calls] == (["ShowWindow"] if during == "restore" else [])


def test_permission_expires_during_helper_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    granted = True

    def setup(target: int, front: int) -> list[str]:
        nonlocal granted
        granted = False
        return ["simulated-helper"]

    launch = Mock(side_effect=OSError("unexpected launch"))
    monkeypatch.setattr(foreground, "_helper_command", setup)
    monkeypatch.setattr(foreground.subprocess, "Popen", launch)
    foreground.ask_a_new_process(33, 99, lambda: granted)
    launch.assert_not_called()


def test_a_cancelled_restore_reports_failure(desktop: Desktop) -> None:
    view = foreground.app_shower("win32")
    assert isinstance(view, foreground.WindowsShow)
    granted = iter([True, False])
    assert not view.bring(33, lambda: next(granted))
    assert not desktop.calls


@pytest.mark.parametrize("classes,expected", [
    (["CabinetWClass", "Progman"], 41),
    (["WorkerW", "ExploreWClass", "Shell_TrayWnd"], 42),
    (["Progman"], None),
    (["CabinetWClass", "CabinetWClass", "Progman"], None),
    (["", "WorkerW"], None),
    (["CabinetWClass", ""], None),
    (["", "ExploreWClass"], None),
])
def test_explorer_selects_one_folder_without_the_desktop_or_taskbar(
    desktop: Desktop, monkeypatch: pytest.MonkeyPatch, classes: list[str], expected: int | None
) -> None:
    kinds = dict(enumerate(classes, 41))
    desktop.windows = [(handle, "Desktop", "explorer") for handle in kinds]
    desktop.pids.update({handle: 310 for handle in kinds})
    monkeypatch.setattr(foreground, "_class_name", lambda user32, hwnd: kinds[hwnd])
    resolve = app_switch.for_platform("win32")
    assert resolve
    show = resolve("Explorer")
    if expected is None:
        assert show is None
    else:
        assert show and show(lambda: True) and desktop.front == expected


@pytest.mark.parametrize("stage", ["first", "alias", "restore", "normal", "reused"])
def test_focus_drift_aborts_before_activation(desktop: Desktop, monkeypatch: pytest.MonkeyPatch, stage: str) -> None:
    resolve = app_switch.for_platform("win32")
    assert resolve
    armed = stage == "first"

    def aliases(handle: int) -> bool:
        if armed and stage in {"first", "alias"}:
            desktop.front = 21
        return False

    def minimized(handle: int) -> bool:
        if stage in {"restore", "normal"}:
            desktop.front = 21
        if stage == "reused":
            desktop.pids[desktop.front] += 1
        return stage == "restore"

    monkeypatch.setattr(foreground, "is_cloaked", aliases)
    monkeypatch.setattr(desktop, "IsIconic", minimized)
    show = resolve("Notes")
    armed = True
    assert show and not show(lambda: True)
    assert not desktop.calls


@pytest.mark.parametrize("case", ["untitled", "incomplete", "error", "distinct"])
def test_name_matching_needs_a_complete_list_even_without_titles(desktop: Desktop, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)

    def visit(each, param):
        if not each(21, param) or case == "incomplete":
            return False
        return each(33, param)

    def program(window: int) -> str:
        if window == 33 and case == "error":
            raise OSError("listing failed")
        return "Other" if window == 33 and case == "distinct" else "Notes"

    api = Mock(wraps=desktop)
    api.EnumWindows = Mock(side_effect=visit)
    api.IsWindowVisible = Mock(return_value=True)
    api.GetWindow = Mock(return_value=0)
    api.GetWindowTextLengthW = Mock(side_effect=lambda window: int(window == 21))
    api.GetWindowTextW = Mock(return_value=1)
    view = foreground.WindowsShow(api, object(), names_of=lambda hwnd: ())
    monkeypatch.setattr(view, "_program", program)
    assert view.named_window("Notes") == ((101, 21) if case == "distinct" else None)
    if case == "untitled":
        assert view._windows() == [(21, "", "Notes")]


def test_an_unknown_initial_foreground_cannot_grant_a_switch(desktop: Desktop) -> None:
    desktop.front = 0
    resolve = app_switch.for_platform("win32")
    assert resolve
    show = resolve("Notes")
    assert show and not show(lambda: True) and not desktop.calls


def test_real_window_enumerator_finds_browser_under_command_bar(monkeypatch: pytest.MonkeyPatch) -> None:
    api = Mock()
    api.GetForegroundWindow.return_value = 1
    api.EnumWindows.side_effect = lambda visit, data: visit(1, data) and visit(42, data)
    api.IsWindowVisible.return_value = True
    api.GetWindow.return_value = 0
    titles = {1: "openSkydive", 42: "Docs"}
    api.GetWindowTextLengthW.side_effect = lambda window: len(titles[window])
    api.GetWindowTextW.side_effect = lambda window, text, length: setattr(text, "value", titles[window])
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    monkeypatch.setattr(instant, "_user32", lambda: api)
    monkeypatch.setattr(instant, "_kernel32", object)
    monkeypatch.setattr(instant, "_declare_show", lambda user32, kernel32: None)
    monkeypatch.setattr(instant, "instant_window", lambda user32, window, cloaked: True)
    monkeypatch.setattr(foreground.WindowsShow, "_program", lambda self, hwnd: instant.OWN_PROGRAM if hwnd == 1 else "chrome")
    read = instant._win_target_reader()
    assert read and read() == instant.Target("Google Chrome", window=42, title="Docs", program="chrome")


@pytest.mark.parametrize("failure", ["open", "query"])
@pytest.mark.parametrize("same_pid", [True, False])
def test_unidentified_window_prevents_named_activation(desktop: Desktop, monkeypatch: pytest.MonkeyPatch, failure: str, same_pid: bool) -> None:
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    if same_pid:
        desktop.pids[33] = desktop.pids[21]
    api = Mock()
    api.GetWindowThreadProcessId.side_effect = desktop.GetWindowThreadProcessId
    api.EnumWindows.side_effect = lambda visit, data: visit(21, data) and visit(33, data)
    api.IsWindowVisible.return_value = True
    api.GetWindow.return_value = 0
    api.GetWindowTextLengthW.return_value = 5
    api.GetWindowTextW.side_effect = lambda hwnd, buf, size: setattr(buf, "value", "Notes")
    kernel = Mock()
    kernel.OpenProcess.side_effect = [1, 0 if failure == "open" else 2] * 2

    def query(process: int, flags: int, path: ctypes.Array, size: object) -> bool:
        if process == 2:
            return False
        path.value = "Notes.exe"
        return True

    kernel.QueryFullProcessImageNameW.side_effect = query
    view = foreground.WindowsShow(api, kernel, names_of=lambda hwnd: ())
    assert view.named_window("Notes") is None
    assert view._windows() == [(21, "Notes", "Notes"), (33, "Notes", "")]
    assert not desktop.calls


@pytest.mark.parametrize("between,shown", [(0, True), (77, False)])
def test_no_window_in_front_for_a_moment_is_not_another_window(desktop: Desktop, monkeypatch: pytest.MonkeyPatch, between: int, shown: bool) -> None:
    """Windows has no foreground window while the focus changes hands."""
    desktop.pids[77] = 7

    def slowly(window: int) -> bool:
        desktop.front = between
        return False

    def asks(target: int, front: int, wanted: foreground.Wanted) -> None:
        if wanted():
            desktop.front = target

    monkeypatch.setattr(desktop, "SetForegroundWindow", slowly)
    view = foreground.app_shower("win32")
    assert isinstance(view, foreground.WindowsShow)
    monkeypatch.setattr(view, "_ask", asks)
    show = app_switch.for_platform("win32")("Notes")
    assert show and show(lambda: True) == shown
