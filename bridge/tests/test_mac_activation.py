"""Bringing a Mac app forward opens no window in an app that shows one (a faked Launch Services: runs on every OS)."""

import plistlib
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from openskydive_bridge import app_switch, foreground, mac_activation
from openskydive_bridge.app_switch import MacTarget
from tests.test_show_app import LISTING

PATH = "/System/Applications/Notes.app"
NOTES = MacTarget("Notes", 4242, PATH, "com.apple.Notes")


class Mac:
    """An app that answers a Dock click with a new window, as Chrome does while it has only app-style windows."""

    def __init__(self, windows: list[str], script_error: Exception | None):
        self.windows, self.script_error = windows, script_error
        self.in_front, self.reopened, self.refuses = False, 0, False

    def run(self, command: list[str], **options: object) -> subprocess.CompletedProcess:
        assert options["capture_output"] and options["timeout"]  # nothing reaches the bridge's stdout or waits for ever
        match command[0]:
            case "/usr/bin/osascript":
                assert command[-1] == PATH
                if isinstance(self.script_error, subprocess.CalledProcessError):
                    return self._ended(command, self.script_error.returncode, "", options)
                if self.script_error is not None:
                    raise self.script_error
                self.in_front = True
                return self._ended(command, 0, "shown\n" if self.windows else "no window\n", options)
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


@WAYS
def test_an_app_that_shows_no_window_is_opened_as_from_the_dock(mac, way) -> None:
    desk = mac([], None)
    assert way(lambda: True)
    assert desk.reopened == 1


@WAYS
@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("osascript", 2), subprocess.CalledProcessError(1, "osascript"),
                                   OSError("no osascript")], ids=["slow", "failed", "missing"])
def test_an_app_is_still_brought_forward_when_the_script_fails(mac, way, error, caplog) -> None:
    desk = mac(["osd-demo export"], error)
    assert way(lambda: True) and desk.in_front
    assert type(error).__name__ in caplog.text  # the failure is told, as the fallback can open a window


@pytest.mark.parametrize("way", [show, bring_back])
def test_an_app_macos_refuses_to_open_is_not_in_front(mac, way) -> None:
    desk = mac([], None)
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
    assert not way(lambda: not desk.in_front)
    assert desk.reopened == 0


@pytest.mark.skipif(sys.platform != "darwin", reason="osascript is macOS only")
def test_the_real_script_runs_and_finds_no_window_of_an_app_that_is_not_running(tmp_path: Path, caplog) -> None:
    bundle = tmp_path / "Not Running.app"
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "dev.openskydive.test.not-running"}))
    assert not mac_activation._activated(str(bundle))
    assert not caplog.records  # the script ended without an error
