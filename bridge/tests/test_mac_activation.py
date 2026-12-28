"""Bringing a Mac app forward opens no window in an app that shows one (a faked Launch Services: runs on every OS)."""

import asyncio
import plistlib
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from openskydive_bridge import app_switch, foreground, mac_activation
from openskydive_bridge.app_switch import MacTarget
from openskydive_bridge.arbiter import Action, Signal
from tests.test_show_app import LISTING, authorizer_for

PATH = "/System/Applications/Notes.app"
NOTES = MacTarget("Notes", 4242, PATH, "com.apple.Notes")


class Mac:
    """An app that answers a Dock click with a new window, as Chrome does while it has only app-style windows."""

    def __init__(self, windows: list[str], script_error: Exception | None):
        self.windows, self.script_error = windows, script_error
        self.in_front, self.reopened, self.refuses, self.waited = False, 0, False, 0.0
        self.brought: Callable[[], None] = lambda: None
        self.activates = True

    def run(self, command: list[str], **options: object) -> subprocess.CompletedProcess:
        assert options["capture_output"] and options["timeout"]  # nothing reaches the bridge's stdout or waits for ever
        match command[0]:
            case "/usr/bin/osascript":
                path, seconds = command[-2:]
                assert path == PATH
                if isinstance(self.script_error, subprocess.CalledProcessError):
                    return self._ended(command, self.script_error.returncode, "", options)
                if self.script_error is not None:
                    raise self.script_error
                if not self.activates:
                    return self._ended(command, 0, "not activated\n", options)
                self.in_front = True
                self.brought()
                if not self.windows:
                    self.waited += float(seconds)
                return self._ended(command, 0, "shown\n" if self.windows or not float(seconds) else "no window\n", options)
            case "/usr/bin/open":
                assert command[1:] == ["-a", PATH]
                if self.refuses:
                    return self._ended(command, 1, "", options)
                self.in_front, self.reopened = True, self.reopened + 1
                self.windows.append("New Tab")
                return self._ended(command, 0, "", options)
            case _:
                raise AssertionError(command)

    @staticmethod
    def _ended(command: list[str], code: int, said: str, options: dict[str, object]) -> subprocess.CompletedProcess:
        """As ``subprocess.run`` ends: bytes unless text is asked for, and an exit code raises only with ``check``."""
        ended = subprocess.CompletedProcess(command, code, said if options.get("text") else said.encode())
        if options.get("check"):
            ended.check_returncode()
        return ended


def show(wanted: Callable[[], bool]) -> bool:
    return foreground.MacShow()("Notes", (), wanted)


def bring_back(wanted: Callable[[], bool]) -> bool:
    return foreground.MacForeground().bring_back(4242)


def switch(wanted: Callable[[], bool]) -> bool:
    return app_switch.activate("Notes", NOTES, wanted)


@pytest.fixture
def mac(monkeypatch) -> Callable[[list[str], Exception | None], Mac]:
    def start(windows: list[str], script_error: Exception | None) -> Mac:
        desk = Mac(windows, script_error)

        def lsappinfo(*args: str) -> str:
            if args == ("list",):
                return LISTING
            return f'"LSBundlePath"="{PATH}"\n' if args[0] == "info" else 'ASN:0x0-0x1a01a-"Notes":\n'

        monkeypatch.setattr(foreground, "_lsappinfo", lsappinfo)
        monkeypatch.setattr(app_switch, "lookup", lambda name: NOTES)
        monkeypatch.setattr(foreground.MacForeground, "front", lambda self: 4242 if desk.in_front else 99)
        monkeypatch.setattr(mac_activation.subprocess, "run", desk.run)
        return desk

    return start


WAYS = pytest.mark.parametrize("way", [show, bring_back, switch])


@WAYS
def test_an_app_that_shows_a_window_gets_no_new_one(mac, way) -> None:
    desk = mac(["osd-demo export"], None)
    assert way(lambda: True) and desk.in_front
    assert desk.windows == ["osd-demo export"]


@pytest.mark.parametrize("way", [show, switch])
def test_an_app_that_shows_no_window_is_opened_as_from_the_dock(mac, way, caplog) -> None:
    caplog.set_level("INFO")
    desk = mac([], None)
    assert way(lambda: True)
    assert desk.reopened == 1 and "no window" in caplog.text


def test_an_app_without_a_window_comes_back_at_once_and_without_a_new_one(mac) -> None:
    """The bridge hears no Pause while it brings an app back, as before keys: it must not wait for a window then."""
    desk = mac([], None)
    assert bring_back(lambda: True) and desk.in_front
    assert desk.waited == 0 and desk.reopened == 0


@WAYS
@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("osascript", 2), subprocess.CalledProcessError(1, "osascript"),
                                   OSError("no osascript")], ids=["slow", "failed", "missing"])
def test_an_app_is_still_brought_forward_when_the_script_fails(mac, way, error, caplog) -> None:
    desk = mac(["osd-demo export"], error)
    assert way(lambda: True) and desk.in_front
    assert type(error).__name__ in caplog.text  # the failure is told, as the fallback can open a window


@WAYS
def test_an_app_macos_does_not_activate_is_opened_and_the_log_says_so(mac, way, caplog) -> None:
    caplog.set_level("INFO")
    desk = mac(["osd-demo export"], None)
    desk.activates = False
    assert way(lambda: True) and desk.reopened == 1
    assert "not activated" in caplog.text


@pytest.mark.parametrize("way", [show, bring_back])
def test_an_app_macos_refuses_to_open_is_not_in_front(mac, way) -> None:
    desk = mac([], OSError("no osascript"))
    desk.refuses = True
    assert not way(lambda: True)


def test_a_switch_macos_refuses_is_reported(mac) -> None:
    desk = mac([], None)
    desk.refuses = True
    with pytest.raises(OSError):
        switch(lambda: True)


@pytest.mark.parametrize("way", [show, switch])
def test_a_task_stopped_meanwhile_opens_no_window(mac, way) -> None:
    desk = mac([], None)
    way(lambda: not desk.in_front)
    assert desk.reopened == 0


async def test_your_app_comes_back_when_the_task_is_paused_while_its_app_comes_forward(mac, monkeypatch) -> None:
    desk, returned = mac([], None), []
    monkeypatch.setattr(foreground.MacForeground, "bring_back", lambda self, app: returned.append(app) or True)
    authorizer = authorizer_for(foreground.MacShow(), front=foreground.MacForeground())
    loop = asyncio.get_running_loop()

    async def pause() -> None:
        authorizer._arbiter.signal(Signal("button", Action.PAUSE, 1, "Paused"))

    desk.brought = lambda: asyncio.run_coroutine_threadsafe(pause(), loop).result(5)
    await authorizer("Read", 'computer.app("Notes").read()')
    assert returned == [99] and desk.reopened == 0


@pytest.mark.skipif(sys.platform != "darwin", reason="osascript is macOS only")
def test_the_real_script_runs_and_finds_no_window_of_an_app_that_is_not_running(tmp_path: Path, caplog) -> None:
    bundle = tmp_path / "Not Running.app"
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "dev.openskydive.test.not-running"}))
    assert not mac_activation._activated(str(bundle), 1.0)
    assert not caplog.records  # the script ended without an error
