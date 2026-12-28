"""An explicit lock request finishes only after the current session reports a lock."""

import ctypes
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tests.test_local_answers import Command, Told, _wait_for

from openskydive_bridge import computer_lock
from openskydive_bridge.computer_lock import lock_for
from openskydive_bridge.instant import lock_request
from openskydive_bridge.scope import OneApp


@pytest.mark.parametrize("words", ["lock the screen", "lock my laptop", "lock pc", "锁屏", "把电脑锁起来", "锁定屏幕"])
def test_a_whole_lock_request(words: str) -> None:
    assert lock_request(words, None) is not None


@pytest.mark.parametrize("words", ["unlock my laptop", "lock my account", "lock this file", "lock the screen after 5 minutes",
                                   "lock screen settings", "don't lock the screen", "不要锁屏", "锁屏然后关机"])
def test_a_different_request_cannot_lock_the_screen(words: str) -> None:
    assert lock_request(words, None) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{"scope": OneApp("Notes")}, {"confirm_all": True}, {"mode": "dry"}, {"mode": "guide"}, {"instant": False}])
async def test_restricted_requests_never_lock(options: dict[str, object]) -> None:
    told = Told(**options)
    told.session.use_lock(lambda allowed: pytest.fail("tried to lock"))
    await told.says("lock the screen")
    assert not told.desktop.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("words,expected", [("lock my pc", "Screen locked."), ("锁屏", "屏幕已锁定。")])
async def test_reports_only_a_confirmed_lock(words: str, expected: str) -> None:
    told = Told()
    lock = Mock(side_effect=lambda allowed: allowed())
    told.session.use_lock(lock)
    await told.says(words)
    assert told.said == [expected] and not told.planner.queries
    lock.assert_called_once()
    assert not lock.call_args.args[0]()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [None, PermissionError("denied"), TimeoutError("busy")])
async def test_an_unconfirmed_lock_never_replays(error: Exception | None) -> None:
    told = Told()
    lock = Mock(side_effect=error, return_value=False)
    told.session.use_lock(lock)
    await told.says("lock the screen")
    lock.assert_called_once()
    assert "failed" in told.kinds and not told.planner.queries


@pytest.mark.parametrize("system,env", [("darwin", {}), ("linux", {}), ("linux", {"XDG_SESSION_TYPE": "tty"})])
def test_local_lock_requires_a_supported_session(system: str, env: dict[str, str]) -> None:
    assert lock_for(system, env) is None


@pytest.mark.parametrize("locked", [True, False])
def test_linux_targets_only_the_calling_session(monkeypatch, locked: bool) -> None:
    monkeypatch.setattr(computer_lock.shutil, "which", lambda tool: tool)
    answers = iter(["", "no", "yes" if locked else "no"])
    calls = []

    def command(args, **kwargs):
        assert kwargs == {"check": True, "timeout": 2, "text": True, "capture_output": True}
        calls.append(args)
        return SimpleNamespace(stdout=next(answers) + "\n")

    monkeypatch.setattr(computer_lock.subprocess, "run", command)
    monkeypatch.setattr(computer_lock, "settled", lambda read: read() or read())
    lock = lock_for("linux", {"XDG_SESSION_TYPE": "wayland", "XDG_SESSION_ID": "malformed"})
    assert lock is not None
    assert not lock(lambda: False) and not calls
    assert lock(lambda: True) is locked
    assert calls == [["loginctl", "lock-session"], *[["loginctl", "show-session", "self", "--property=LockedHint", "--value"]] * 2]


@pytest.mark.parametrize("flag,confirmed", [(0, True), (1, False)])
def test_windows_requires_a_reported_lock_after_the_request(monkeypatch, flag: int, confirmed: bool) -> None:
    record = ctypes.create_string_buffer(struct.pack("<I4xIIi", 1, 23, 0, flag))

    def query(server, session, kind, output, size):
        assert server is None and session == -1 and kind == 25
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(record)
        ctypes.cast(size, ctypes.POINTER(ctypes.c_uint32))[0] = ctypes.sizeof(record) - 1
        return True

    api = SimpleNamespace(WTSQuerySessionInformationW=query, WTSFreeMemory=Mock())
    request = Mock(return_value=1)
    win = SimpleNamespace(user32=SimpleNamespace(LockWorkStation=request), wtsapi32=api)
    monkeypatch.setattr(ctypes, "windll", win, raising=False)
    monkeypatch.setattr(computer_lock, "settled", lambda read: read())
    lock = lock_for("win32", {})
    assert lock is not None
    assert not lock(lambda: False)
    request.assert_not_called()
    assert lock(lambda: True) is confirmed
    request.assert_called_once_with()
    api.WTSFreeMemory.assert_called_once()
    request.return_value = 0
    assert not lock(lambda: True)
    api.WTSFreeMemory.assert_called_once()


@pytest.mark.asyncio
async def test_no_local_lock_in_background() -> None:
    told = Told()
    lock = Mock(return_value=True)
    told.session.use_lock(lock)
    await told.session.handle(Command("start", {"task": "t", "text": "lock screen", "mode": "act", "background": True}))
    await _wait_for(told._events, "done", "failed", "incomplete")
    await told.session.close()
    lock.assert_not_called()
    assert told.planner.queries


@pytest.mark.asyncio
async def test_follow_up_to_a_model_task_stays_with_the_model() -> None:
    told = Told()
    told.session.use_lock(lambda allowed: pytest.fail("locked after model reply"))
    await told.says("what is on my screen?", "lock my laptop")
    assert len(told.planner.queries) == 2


def test_a_failed_windows_query_is_not_a_lock(monkeypatch) -> None:
    api = SimpleNamespace(WTSQuerySessionInformationW=Mock(return_value=0), WTSFreeMemory=Mock())
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(wtsapi32=api), raising=False)
    with pytest.raises(OSError, match="session query failed"):
        computer_lock._windows_locked()
    api.WTSFreeMemory.assert_not_called()
    api.WTSQuerySessionInformationW.return_value = 1
    with pytest.raises(OSError, match="incomplete session record"):
        computer_lock._windows_locked()


@pytest.mark.parametrize("size_bytes,level,flag,reason", [
    (19, 1, 0, "incomplete"), (20, 7, 0, "unknown"), (20, 1, -1, "unknown"), (20, 1, 2, "unknown"),
])
def test_windows_rejects_an_ambiguous_initial_status(monkeypatch, size_bytes: int, level: int, flag: int, reason: str) -> None:
    record = ctypes.create_string_buffer(struct.pack("<I4xIIi", level, 23, 0, flag))

    def query(server, session, kind, output, size):
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(record)
        ctypes.cast(size, ctypes.POINTER(ctypes.c_uint32))[0] = size_bytes
        return True

    api = SimpleNamespace(WTSQuerySessionInformationW=query, WTSFreeMemory=Mock())
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(wtsapi32=api), raising=False)
    with pytest.raises(OSError, match=reason):
        computer_lock._windows_locked()
    api.WTSFreeMemory.assert_called_once()


def test_a_non_linux_session_cannot_use_loginctl(monkeypatch) -> None:
    monkeypatch.setattr(computer_lock.shutil, "which", lambda name: name)
    assert lock_for("darwin", {"XDG_SESSION_TYPE": "x11"}) is None
    assert lock_for("linux", {"XDG_SESSION_TYPE": "tty"}) is None
    monkeypatch.setattr(computer_lock.shutil, "which", lambda name: None)
    assert lock_for("linux", {"XDG_SESSION_TYPE": "x11"}) is None


@pytest.mark.asyncio
async def test_a_pause_before_the_system_call_prevents_locking() -> None:
    told = Told()

    def interrupted(allowed) -> bool:
        assert allowed()
        told.session._arbiter.epoch += 1
        assert not allowed()
        return False

    told.session.use_lock(interrupted)
    await told.says("lock the screen")
    assert "failed" in told.kinds and not told.planner.queries
