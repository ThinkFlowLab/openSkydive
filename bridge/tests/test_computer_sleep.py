"""The computer sleeps only when the system says that it can, and what was asked of it is told as asked."""

import ctypes
import subprocess
from threading import Event, current_thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openskydive_bridge import computer_sleep
from openskydive_bridge.computer_media import MediaError
from openskydive_bridge.computer_sleep import for_platform

LOGIND = ("busctl", "call", "--system", "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")


@pytest.fixture
def linux(monkeypatch):
    def with_(*answers: str | Exception):
        ask = Mock(side_effect=answers)
        monkeypatch.setattr(computer_sleep, "asked", ask)
        monkeypatch.setattr(computer_sleep.shutil, "which", lambda tool: tool if tool == "busctl" else None)
        return ask, for_platform("linux")["sleep"]
    return with_


def test_linux_asks_logind_again_and_then_to_suspend(linux):
    ask, resolve = linux('s "yes"', 's "yes"', "")
    change = resolve("sleep")
    assert ask.call_count == 1 and change(lambda: True) is True
    assert [call.args for call in ask.call_args_list] == [(*LOGIND, "CanSuspend")] * 2 + [(*LOGIND, "Suspend", "b", "false")]


@pytest.mark.parametrize("answer", ('s "challenge"', 's "no"', 's "na"', 's "inhibited"', "", MediaError("busctl")))
def test_linux_that_wants_a_password_or_cannot_sleep_is_for_the_model(linux, answer):
    assert linux(answer)[1]("sleep") is None


def test_linux_does_not_suspend_without_permission_or_once_it_cannot(linux):
    ask, resolve = linux('s "yes"', 's "yes"', 's "yes"', 's "inhibited"')
    assert resolve("sleep")(lambda: False) is False
    assert resolve("sleep")(lambda: True) is False
    assert ask.call_count == 4


def test_linux_is_unsure_after_an_error(linux):
    with pytest.raises(TimeoutError):
        linux('s "yes"', 's "yes"', MediaError("busctl"))[1]("sleep")(lambda: True)


@pytest.fixture
def mac(monkeypatch):
    def with_(can: int = 1, error: Exception | None = None):
        run = Mock(side_effect=error)
        monkeypatch.setattr(subprocess, "run", run)
        monkeypatch.setattr(ctypes, "CDLL", lambda path: SimpleNamespace(IOPMSleepEnabled=lambda: can))
        return run, for_platform("darwin")["sleep"]
    return with_


def test_mac_asks_pmset(mac):
    run, resolve = mac()
    change = resolve("sleep")
    assert change(lambda: False) is False and not run.called
    assert change(lambda: True) is True
    run.assert_called_once_with(["/usr/bin/pmset", "sleepnow"], check=True, capture_output=True, timeout=2)


def test_mac_that_cannot_sleep_is_for_the_model_and_an_error_is_unsure(mac):
    assert mac(can=0)[1]("sleep") is None
    with pytest.raises(TimeoutError):
        mac(error=subprocess.CalledProcessError(1, "pmset"))[1]("sleep")(lambda: True)


class Windows:
    """The three libraries. ``states``: which of S1 to S3 there are; ``refuses``: the call that fails."""

    def __init__(self, states: tuple[int, ...] = (0, 0, 1), refuses: str = "", awake: Event | None = None) -> None:
        self.calls, self._states, self._refuses, self._awake, self.error = [], states, refuses, awake, 1300 if refuses == "privilege" else 0
        self.powrprof = SimpleNamespace(GetPwrCapabilities=self._capabilities, SetSuspendState=Mock(side_effect=self._suspend))
        self.kernel32 = SimpleNamespace(CloseHandle=lambda token: self.calls.append("closed"))

    def _capabilities(self, said: ctypes.Array) -> int:
        assert len(said) == 76
        said[2], said[3], said[4], said[5], said[6] = 1, *self._states, 1
        return int(self._refuses != "capabilities")

    def _suspend(self, *how: bool) -> int:
        self.calls.append(how)
        self.ends_with_the_bridge = current_thread().daemon
        if self._awake is not None:
            self._awake.wait(2)
        return int(self._refuses != "suspend")

    def OpenProcessToken(self, process, access, token) -> int:
        assert process.value == ctypes.c_void_p(-1).value and access == 0x28
        token._obj.value = 7
        return int(self._refuses != "token")

    def LookupPrivilegeValueW(self, system, name, identity) -> int:
        assert (system, name) == (None, "SeShutdownPrivilege")
        return int(self._refuses != "name")

    def AdjustTokenPrivileges(self, token, all_off, wanted, size, before, needed) -> int:
        assert (token.value, all_off, size, before, needed) == (7, False, 0, None, None)
        assert (wanted._obj.count, wanted._obj.attributes) == (1, 2) and ctypes.sizeof(wanted._obj) == 16
        self.calls.append("enabled")
        return int(self._refuses != "adjust")


@pytest.fixture
def windows(monkeypatch):
    def with_(system: Windows):
        def library(name: str, use_last_error: bool) -> Windows:
            assert name == "advapi32" and use_last_error
            return system

        monkeypatch.setattr(ctypes, "windll", system, raising=False)
        monkeypatch.setattr(ctypes, "WinDLL", library, raising=False)
        monkeypatch.setattr(ctypes, "get_last_error", lambda: system.error, raising=False)
        return for_platform("win32")["sleep"]
    return with_


@pytest.mark.parametrize("states", ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
def test_windows_switches_the_privilege_on_and_suspends(windows, states):
    system = Windows(states)
    change = windows(system)("sleep")
    assert not system.calls and change(lambda: True) is True
    assert system.calls == ["enabled", "closed", (False, False, False)]
    assert system.powrprof.SetSuspendState.argtypes == [ctypes.c_ubyte] * 3 and system.powrprof.SetSuspendState.restype is ctypes.c_ubyte


def test_windows_does_not_wait_for_the_computer_to_be_awake_again(windows, monkeypatch):
    monkeypatch.setattr(computer_sleep, "REFUSED_WITHIN_S", 0.05)
    awake = Event()
    system = Windows(awake=awake)
    assert windows(system)("sleep")(lambda: True) is True and not awake.is_set()
    assert system.ends_with_the_bridge
    awake.set()


@pytest.mark.parametrize("system", (Windows((0, 0, 0)), Windows(refuses="capabilities")))
def test_windows_with_only_modern_standby_is_for_the_model(windows, system):
    assert windows(system)("sleep") is None


@pytest.mark.parametrize("refuses", ("token", "name", "adjust", "privilege", "suspend"))
def test_windows_tells_a_refusal(windows, refuses):
    system = Windows(refuses=refuses)
    assert windows(system)("sleep")(lambda: True) is False
    assert ((False, False, False) in system.calls) is (refuses == "suspend") and ("closed" in system.calls) is (refuses != "token")


def test_windows_does_not_suspend_without_permission_or_once_it_cannot(windows):
    system = Windows()
    change = windows(system)("sleep")
    assert change(lambda: False) is False
    system._states = (0, 0, 0)
    assert change(lambda: True) is False and (False, False, False) not in system.calls


def test_another_system_has_no_way(monkeypatch):
    monkeypatch.setattr(computer_sleep.shutil, "which", lambda tool: None)
    assert for_platform("linux") == for_platform("freebsd") == {}
