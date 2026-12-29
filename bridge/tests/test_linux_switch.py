import os
import subprocess
from unittest.mock import Mock

import pytest

from openskydive_bridge import app_switch, instant, x11
from tests.test_local_answers import Told


class Desktop:
    root = 1

    def __init__(self) -> None:
        self.active = 10
        self.windows = [10, 20]
        self.pids = {10: 101, 20: 102}
        self.classes = {10: "Mousepad", 20: "Thunar"}
        self.hosts: dict[int, str] = {}
        self.supported = [9]
        self.closed = 0

    def cardinals(self, window: int, name: str) -> list[int]:
        match name:
            case "_NET_ACTIVE_WINDOW":
                return [self.active]
            case "_NET_CLIENT_LIST":
                return self.windows
            case "_NET_WM_PID":
                return [self.pids[window]]
            case "_NET_SUPPORTED":
                return self.supported
        raise AssertionError(name)

    def atom(self, name: str) -> int:
        assert name == "_NET_ACTIVE_WINDOW"
        return 9

    def text(self, window: int, name: str) -> str | None:
        assert name == "WM_CLIENT_MACHINE"
        return self.hosts.get(window)

    def texts(self, window: int, name: str) -> list[str]:
        return ["instance", self.classes[window]] if name == "WM_CLASS" else ["Documents"]

    def close(self) -> None:
        self.closed += 1


@pytest.fixture
def desktop(monkeypatch: pytest.MonkeyPatch) -> Desktop:
    display = Desktop()
    monkeypatch.setattr(x11, "session_problem", lambda: None)
    monkeypatch.setattr(x11, "open_display", lambda: display)
    monkeypatch.setattr(instant, "_linux_program", {101: "mousepad", 102: "thunar", 103: "thunar", 104: "openSkydive"}.get)
    monkeypatch.setattr(os, "access", lambda path, mode: True)
    return display


@pytest.fixture
def activate(monkeypatch: pytest.MonkeyPatch, desktop: Desktop) -> Mock:
    run = Mock(side_effect=lambda args, **kw: setattr(desktop, "active", int(args[-1])))
    monkeypatch.setattr(subprocess, "run", run)
    return run


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["switch to Thunar", "切换到thunar"])
async def test_switch_changes_the_active_window_once(words: str, desktop: Desktop, activate: Mock) -> None:
    trial = Told()
    trial.session.use_switch(app_switch.for_platform("linux"))
    await trial.says(words)
    assert not trial.planner.queries and not trial.desktop.calls
    assert desktop.active == 20 and trial.kinds[-1] == "done"
    activate.assert_called_once_with(["/usr/bin/xdotool", "windowactivate", "20"], check=True, timeout=1, capture_output=True)
    assert activate.call_count == 1 and desktop.closed >= 2


def resolve(name: str) -> app_switch.Switch | None:
    find = app_switch.for_platform("linux")
    assert find
    return find(name)


@pytest.mark.parametrize("kind", ["remote", "missing", "ambiguous", "unsupported", "unavailable", "self", "unknown", "truncated"])
def test_unavailable_or_ambiguous_window_goes_to_the_planner(kind: str, desktop: Desktop, activate: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    match kind:
        case "remote":
            desktop.hosts[20] = "remote-other-system"
        case "missing":
            desktop.pids[20] = 0
        case "ambiguous":
            desktop.pids[10] = 102
        case "unsupported":
            desktop.supported = []
        case "unavailable":
            monkeypatch.setattr(x11, "open_display", lambda: None)
        case "self":
            desktop.pids[20] = 104
        case "unknown":
            desktop.pids[20] = 111
        case "truncated":
            desktop.windows = [10] * 1023 + [20]
    assert resolve("Thunar") is None
    activate.assert_not_called()


@pytest.mark.parametrize("name", ["Documents", "Thun", "openSkydive"])
def test_titles_and_partial_names_do_not_match(name: str, desktop: Desktop, activate: Mock) -> None:
    assert resolve(name) is None
    activate.assert_not_called()


@pytest.mark.parametrize("kind", ["changed", "duplicate", "stopped", "already", "gone", "reused", "refused", "timeout", "lost"])
def test_permission_and_identity_on_both_sides_of_activation(kind: str, desktop: Desktop, activate: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    show = resolve("Thunar")
    assert show
    match kind:
        case "changed":
            desktop.pids[20] = 103
        case "duplicate":
            desktop.pids[10] = 103
        case "already":
            desktop.active = 20
        case "gone":
            desktop.windows = [10]
        case "reused":
            def reuse(*args, **kwargs) -> None:
                desktop.active = 20
                desktop.pids[20] = 103

            activate.side_effect = reuse
        case "refused":
            activate.side_effect = None
            monkeypatch.setattr(app_switch, "settled", lambda check: check())
        case "timeout":
            activate.side_effect = subprocess.TimeoutExpired("xdotool", 1)
        case "lost":
            monkeypatch.setattr(x11, "open_display", lambda: None)
    assert show(lambda: kind != "stopped") is (kind == "already")
    assert activate.call_count == int(kind in {"refused", "timeout", "reused"})


def test_requires_x11_and_the_system_window_tool(monkeypatch: pytest.MonkeyPatch, desktop: Desktop) -> None:
    monkeypatch.setattr(x11, "session_problem", lambda: "Wayland")
    assert app_switch.for_platform("linux") is None
    monkeypatch.setattr(x11, "session_problem", lambda: None)
    monkeypatch.setattr(os, "access", lambda path, mode: False)
    assert app_switch.for_platform("linux") is None


def test_exact_class_and_process_names_both_work(desktop: Desktop, activate: Mock) -> None:
    desktop.classes[20] = "FileManager"
    assert resolve("filemanager") and resolve("Thunar")
    assert not resolve("File")
    activate.assert_not_called()


@pytest.mark.parametrize("cut", [1, 2, 3, 4, 5])
def test_pause_during_recheck_or_after_dispatch(desktop: Desktop, activate: Mock, cut: int) -> None:
    show = resolve("thunar")
    assert show
    allowed = Mock(side_effect=[True] * (cut - 1) + [False] * 8)
    assert not show(allowed)
    assert activate.call_count == int(cut > 2)


def test_refuse_new_request_if_the_display_fails(desktop: Desktop, activate: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    show = resolve("Thunar")
    assert show
    monkeypatch.setattr(desktop, "cardinals", Mock(side_effect=OSError))
    assert resolve("Thunar") is None
    assert not show(lambda: True)
    activate.assert_not_called()


def test_activation_failure_cannot_succeed_on_a_late_focus_change(desktop: Desktop, activate: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    def delayed(check) -> bool:
        assert not check()
        desktop.active = 20
        return False

    monkeypatch.setattr(app_switch, "settled", delayed)
    activate.side_effect = None
    show = resolve("thunar")
    assert show and not show(lambda: True)


def test_stop_while_awaiting_focus_ends_the_wait(desktop: Desktop, activate: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    def stopped(check) -> bool:
        assert check()
        return True

    monkeypatch.setattr(app_switch, "settled", stopped)
    activate.side_effect = None
    show = resolve("thunar")
    assert show and not show(lambda: not activate.called)


def test_focus_arriving_after_an_interruption_cannot_confirm_the_switch(desktop: Desktop, activate: Mock) -> None:
    show = resolve("thunar")
    assert show

    def stop_then_resume() -> bool:
        if desktop.active == 20:
            return True
        desktop.active = 20
        return False

    assert not show(stop_then_resume)
    activate.assert_not_called()


@pytest.mark.parametrize("pid", [0, 111])
@pytest.mark.parametrize("when", ["lookup", "before", "after"])
def test_a_second_window_with_unverified_identity_makes_the_name_ambiguous(desktop: Desktop, activate: Mock, pid: int, when: str) -> None:
    def conflict() -> None:
        desktop.classes[10] = "Thunar"
        desktop.pids[10] = pid

    if when == "lookup":
        conflict()
        assert resolve("Thunar") is None
        return
    show = resolve("Thunar")
    assert show
    if when == "before":
        conflict()
    else:
        def change(*args, **kwargs) -> None:
            desktop.active = 20
            conflict()

        activate.side_effect = change
    assert not show(lambda: True)
    assert activate.call_count == int(when == "after")


@pytest.mark.parametrize("when", ["before", "lookup", "final", "pid", "instance"])
def test_a_changed_identity_cancels_the_switch(desktop: Desktop, activate: Mock, monkeypatch: pytest.MonkeyPatch, when: str) -> None:
    desktop.pids[30] = 103
    texts = desktop.texts
    resolved = False

    def read(window: int, name: str) -> list[str]:
        values = texts(window, name)
        if window == 20:
            if when == "lookup" or (resolved and when == "final"):
                desktop.active = 30
            if resolved and when == "instance":
                values[0] = "changed"
        return values

    monkeypatch.setattr(desktop, "texts", read)
    show = resolve("thunar")
    resolved = True
    if when == "before":
        desktop.active = 30
    if when == "pid":
        desktop.pids[10] = 103
    assert show and not show(lambda: True)
    activate.assert_not_called()


@pytest.mark.parametrize("windows", [[10, 20], [20, 10]])
def test_unknown_window_sharing_a_different_class_blocks_by_program(desktop: Desktop, activate: Mock, windows: list[int]) -> None:
    desktop.classes = {10: "FileManager", 20: "FileManager"}
    desktop.windows = windows
    desktop.pids[10] = 0
    assert resolve("Thunar") is None
    activate.assert_not_called()


def test_cannot_start_without_an_active_window(desktop: Desktop, activate: Mock) -> None:
    desktop.active = 0
    assert resolve("Thunar") is None
    activate.assert_not_called()


def test_target_comes_forward_during_check(desktop: Desktop, activate: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    show = resolve("thunar")
    assert show
    texts = desktop.texts

    def read(window: int, name: str) -> list[str]:
        desktop.active = 20
        return texts(window, name)

    monkeypatch.setattr(desktop, "texts", read)
    assert show(lambda: True)
    activate.assert_not_called()


@pytest.mark.parametrize("unknown", ["Thunar", "FileManager", ""])
def test_a_single_class_value_is_still_checked(desktop: Desktop, activate: Mock, monkeypatch: pytest.MonkeyPatch, unknown: str) -> None:
    desktop.windows.append(30)
    desktop.pids[30] = 0
    desktop.classes.update({20: "FileManager", 30: unknown})
    monkeypatch.setattr(desktop, "texts", lambda window, name: [desktop.classes[window]])
    assert bool(resolve("Thunar")) is (unknown == "")
    activate.assert_not_called()


def test_a_late_switch_cannot_override_a_paused_activation(desktop: Desktop, activate: Mock) -> None:
    show = resolve("thunar")
    assert show
    checks = iter([True, False, True, True])

    def allowed() -> bool:
        ok = next(checks)
        if not ok:
            desktop.active = 20
        return ok

    assert not show(allowed)
    activate.assert_not_called()


@pytest.mark.parametrize("change", ["active", "missing", "other", "lost", "timeout"])
def test_launch_waits_for_a_window_manager_event_before_identification(desktop: Desktop, change: str) -> None:
    desktop.active = 0

    def publish(previous: int, limit: float) -> bool:
        assert previous == 0 and limit > 0
        if change == "lost":
            raise OSError
        desktop.active = 20 if change == "other" else 10
        return change != "timeout"

    desktop.wait_for_switch = Mock(side_effect=publish)
    if change == "missing":
        desktop.windows = []
    if change == "lost":
        with pytest.raises(OSError):
            app_switch.first_focus()
    else:
        ready = app_switch.first_focus()
        assert (ready and app_switch.linux_in_front("Mousepad")) == (change == "active")
    desktop.wait_for_switch.assert_called_once()


def test_wait_requires_a_connected_x11_display(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(x11, "session_problem", lambda: "wayland")
    monkeypatch.setattr(x11, "open_display", lambda: pytest.fail("opened XWayland"))
    assert not app_switch.first_focus()
    monkeypatch.setattr(x11, "session_problem", lambda: None)
    monkeypatch.setattr(x11, "open_display", lambda: None)
    assert not app_switch.first_focus()
