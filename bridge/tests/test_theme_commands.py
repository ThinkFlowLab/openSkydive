"""Appearance requests select a desktop setting only on a matching system."""

import asyncio
import subprocess
from threading import Event
from unittest.mock import MagicMock, Mock

import pytest
from tests.test_local_answers import Command, Told, _wait_for

from openskydive_bridge import computer_appearance, local_agent
from openskydive_bridge.computer_appearance import appearance_control
from openskydive_bridge.instant import appearance
from openskydive_bridge.scope import OneApp


@pytest.mark.parametrize("words, dark", [
    ("turn on dark mode", True), ("switch to dark mode", True), ("turn dark mode on", True), ("dark mode", True),
    ("打开深色模式", True), ("切换到暗黑模式", True), ("turn off dark mode", False), ("dark mode off", False),
    ("switch to light mode", False), ("切换到浅色模式", False), ("dark mode in Slack", None), ("dark mode off then open Chrome", None),
    ("open dark mode settings", None), ("don't switch to dark mode", None), ("给浏览器打开深色模式", None),
])
def test_a_whole_desktop_appearance_request(words: str, dark: bool | None) -> None:
    assert appearance(words) is dark


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
async def test_theme_selection_reaches_the_system_only_in_act(mode: str) -> None:
    calls: list[bool] = []
    told = Told(mode=mode)
    told.session.use_appearance(lambda dark, allowed: allowed() and calls.append(dark) is None)
    await told.says("dark mode on", "关闭深色模式")
    assert calls == ([True, False] if mode == "act" else [])
    assert not told.planner.queries and not told.desktop.calls
    if mode == "act":
        assert told.said == ["Dark mode is on.", "深色模式已关闭。"]


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{"scope": OneApp("Notes")}, {"confirm_all": True}, {"instant": False}])
async def test_a_restricted_command_cannot_change_the_theme(options: dict[str, object]) -> None:
    told = Told(**options)
    told.session.use_appearance(lambda dark, allowed: pytest.fail("changed the theme"))
    await told.says("dark mode on")
    assert told.planner.queries


@pytest.mark.asyncio
async def test_a_setting_that_does_not_change_fails_without_replay() -> None:
    told = Told()
    told.session.use_appearance(lambda dark, allowed: False)
    await told.says("dark mode on")
    assert "failed" in told.kinds and not told.planner.queries


@pytest.mark.parametrize("desktop", ["KDE", "GNOME-Classic", "", "GNOMES"])
def test_linux_requires_a_gnome_session(monkeypatch, desktop: str) -> None:
    monkeypatch.setattr(computer_appearance.shutil, "which", lambda name: name)
    assert appearance_control("linux", {"XDG_CURRENT_DESKTOP": desktop}) is None


@pytest.mark.parametrize("dark,expected", [(True, "prefer-dark"), (False, "default")])
def test_gnome_reads_the_setting_back(monkeypatch, dark: bool, expected: str) -> None:
    monkeypatch.setattr(computer_appearance.shutil, "which", lambda name: name)
    writes: list[str] = []
    answers = iter([expected, "unknown"])

    def settings(args: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        assert options["check"] is True and options["timeout"] == 2
        assert options["capture_output"] and options["text"]
        assert args[0] == "gsettings" and args[2:4] == ["org.gnome.desktop.interface", "color-scheme"]
        if args[1] == "set":
            writes.append(args[4])
            return subprocess.CompletedProcess(args, 0, stdout="")
        assert args[1] == "get"
        return subprocess.CompletedProcess(args, 0, stdout=repr(next(answers)))

    monkeypatch.setattr(computer_appearance.subprocess, "run", settings)
    control = appearance_control("linux", {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"})
    assert control is not None
    assert not control(dark, lambda: False)
    assert control(dark, lambda: True)
    assert not control(dark, lambda: True)
    assert writes == [expected, expected]


def test_windows_rechecks_both_theme_values_and_notifies_apps(monkeypatch) -> None:
    values = {"AppsUseLightTheme": 1, "SystemUsesLightTheme": 0}
    registry = MagicMock()
    registry.QueryValueEx.side_effect = lambda key, name: (values[name], registry.REG_DWORD)
    registry.SetValueEx.side_effect = lambda key, name, reserved, kind, value: values.update({name: value})
    notify = Mock()
    monkeypatch.setattr(computer_appearance, "winreg", registry, raising=False)
    monkeypatch.setattr(computer_appearance, "notify_windows", notify)
    control = appearance_control("win32", {})
    assert control is not None
    assert not control(True, lambda: False)
    allowed = iter([True, False])
    assert not control(True, lambda: next(allowed))
    assert registry.SetValueEx.call_count == 0
    assert control(True, lambda: True)
    assert set(values.values()) == {0}
    notify.assert_called_once_with()
    registry.SetValueEx.side_effect = None
    assert not control(False, lambda: True)
    assert registry.QueryValueEx.call_count >= 3


def test_windows_restores_the_first_setting_if_the_second_write_fails(monkeypatch) -> None:
    values = {"AppsUseLightTheme": 1, "SystemUsesLightTheme": 1}

    def write(key: object, part: str, reserved: int, kind: int, value: int) -> None:
        assert reserved == 0
        if part == "SystemUsesLightTheme":
            raise PermissionError("locked")
        values[part] = value

    registry = MagicMock()
    registry.QueryValueEx.side_effect = lambda key, name: (values[name], registry.REG_DWORD)
    registry.SetValueEx.side_effect = write
    monkeypatch.setattr(computer_appearance, "winreg", registry, raising=False)
    control = appearance_control("win32", {})
    assert control is not None
    with pytest.raises(PermissionError, match="locked"):
        control(True, lambda: True)
    assert values == {"AppsUseLightTheme": 1, "SystemUsesLightTheme": 1}


@pytest.mark.asyncio
async def test_an_app_specific_theme_command_goes_to_the_planner() -> None:
    told = Told()
    told.session.use_appearance(lambda dark, allowed: pytest.fail("changed the desktop"))
    await told.says("turn on dark mode in the browser")
    assert told.planner.queries


@pytest.mark.parametrize("fail", [False, True])
def test_windows_can_start_from_the_default_theme(monkeypatch, fail: bool) -> None:
    values: dict[str, int] = {}
    registry = MagicMock()

    def read(key: object, part: str) -> tuple[int, int]:
        if part not in values:
            raise FileNotFoundError(part)
        return values[part], registry.REG_DWORD

    def write(key: object, part: str, reserved: int, kind: int, value: int) -> None:
        if fail and part == "SystemUsesLightTheme":
            raise PermissionError("locked")
        values[part] = value

    registry.QueryValueEx.side_effect = read
    registry.SetValueEx.side_effect = write
    registry.DeleteValue.side_effect = lambda key, name: values.pop(name)
    monkeypatch.setattr(computer_appearance, "winreg", registry, raising=False)
    monkeypatch.setattr(computer_appearance, "notify_windows", Mock())
    control = appearance_control("win32", {})
    assert control is not None
    if fail:
        with pytest.raises(PermissionError):
            control(True, lambda: True)
        assert not values
    else:
        assert control(True, lambda: True)
        assert values == {"AppsUseLightTheme": 0, "SystemUsesLightTheme": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize("stalled", ["read", "write"])
async def test_theme_timeout_revokes_pending_writes(monkeypatch, pass_time, stalled: str) -> None:
    stuck, release, finished = Event(), Event(), Event()
    registry = MagicMock()
    changes: list[tuple[str, int]] = []

    def read(key: object, part: str) -> tuple[int, int]:
        if stalled == "read":
            stuck.set()
            assert release.wait(5)
        return (changes[-1][1] if changes else 1), registry.REG_DWORD

    def write(key: object, part: str, reserved: int, kind: int, value: int) -> None:
        changes.append((part, value))
        if stalled == "write":
            stuck.set()
            assert release.wait(5)

    registry.QueryValueEx.side_effect = read
    registry.SetValueEx.side_effect = write
    registry.CreateKeyEx.return_value.__exit__.side_effect = lambda *args: finished.set()
    monkeypatch.setattr(computer_appearance, "winreg", registry, raising=False)
    monkeypatch.setattr(computer_appearance, "notify_windows", Mock())
    told = Told()
    told.session.use_appearance(appearance_control("win32", {}))
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "dark mode on", "mode": "act"}))
        assert await asyncio.to_thread(stuck.wait, 5)
        pass_time(local_agent.ANSWERS_WITHIN_S)
        await _wait_for(told._events, "failed")
        release.set()
        assert await asyncio.to_thread(finished.wait, 2)
        assert changes == ([] if stalled == "read" else [("AppsUseLightTheme", 0), ("AppsUseLightTheme", 1)])
    finally:
        release.set()
        await told.session.close()


def test_windows_rejects_a_retry_until_rollback_finishes(monkeypatch) -> None:
    registry = MagicMock()
    values = {"AppsUseLightTheme": 1, "SystemUsesLightTheme": 1}
    control = appearance_control("win32", {})
    assert control is not None
    retried = False

    def write(key: object, part: str, reserved: int, kind: int, value: int) -> None:
        nonlocal retried
        values[part] = value
        if not retried:
            retried = True
            assert not control(True, lambda: True)

    registry.QueryValueEx.side_effect = lambda key, name: (values[name], registry.REG_DWORD)
    registry.SetValueEx.side_effect = write
    monkeypatch.setattr(computer_appearance, "winreg", registry, raising=False)
    monkeypatch.setattr(computer_appearance, "notify_windows", Mock())
    permission = iter([True, True, False])
    with pytest.raises(InterruptedError):
        control(True, lambda: next(permission))
    assert retried and tuple(values.values()) == (1, 1)
    assert control(True, lambda: True)
    assert tuple(values.values()) == (0, 0)
