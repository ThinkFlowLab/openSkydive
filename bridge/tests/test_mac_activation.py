"""Bringing a Mac app forward opens no window in an app that shows one (a faked Launch Services: runs on every OS)."""

import asyncio
import plistlib
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from openskydive_bridge import app_switch, foreground, mac_activation
from openskydive_bridge.app_switch import MacTarget
from openskydive_bridge.arbiter import Action, Signal
from tests.test_local_answers import Told
from tests.test_show_app import LISTING, authorizer_for

PATH = "/System/Applications/Notes.app"
NOTES = MacTarget("Notes", 4242, PATH, "com.apple.Notes")


class Script:
    """An ``osascript`` that is still running, has failed, or has answered."""

    def __init__(self, returncode: int | None, said: str):
        self.returncode, self._said, self.killed = returncode, said, False

    def __enter__(self) -> "Script":
        return self

    def __exit__(self, *raised: object) -> None:
        assert self.returncode is not None or self.killed, "waits for ever"

    def poll(self) -> int | None:
        return self.returncode

    def communicate(self) -> tuple[str, None]:
        return self._said, None

    def kill(self) -> None:
        self.killed = True


class Mac:
    """An app that answers a Dock click with a new window, as Chrome does while it has only app-style windows."""

    def __init__(self, windows: list[str], fault: str | None):
        self.windows, self.fault = windows, fault
        self.in_front, self.reopened, self.refuses, self.waited = False, 0, False, 0.0
        self.brought: Callable[[], None] = lambda: None
        self.scripts: list[Script] = []

    def popen(self, command: list[str], **options: object) -> Script:
        assert command[0] == "/usr/bin/osascript" and command[-2] == PATH
        assert options["stdout"] == subprocess.PIPE and options["stderr"] == subprocess.DEVNULL and options["text"]
        script = self._script(float(command[-1]))
        self.scripts.append(script)
        return script

    def _script(self, window_within: float) -> Script:
        match self.fault:
            case "missing":
                raise FileNotFoundError("osascript")
            case "slow":
                return Script(None, "")
            case "failed":
                return Script(1, "")
            case "refused":
                return Script(0, "not activated\n")
        self.in_front = True
        self.brought()
        if self.windows or not window_within:
            return Script(0, "shown\n")
        self.waited += window_within
        return Script(0, "no window\n")

    def run(self, command: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        assert command == ["/usr/bin/open", "-a", PATH]
        assert options["capture_output"] and options["timeout"]  # nothing reaches the bridge's stdout or waits for ever
        ended = subprocess.CompletedProcess(command, int(self.refuses), b"")
        if options["check"]:
            ended.check_returncode()
        self.in_front, self.reopened = True, self.reopened + 1
        self.windows.append("New Tab")
        return ended


def show(wanted: Callable[[], bool]) -> bool:
    return foreground.MacShow()("Notes", (), wanted)


def bring_back(wanted: Callable[[], bool]) -> bool:
    return foreground.MacForeground().bring_back(4242)


def switch(wanted: Callable[[], bool]) -> bool:
    return app_switch.activate("Notes", NOTES, wanted)


@pytest.fixture
def mac(monkeypatch) -> Callable[[list[str], str | None], Mac]:
    def start(windows: list[str], fault: str | None) -> Mac:
        desk = Mac(windows, fault)

        def lsappinfo(*args: str) -> str:
            if args == ("list",):
                return LISTING
            return f'"LSBundlePath"="{PATH}"\n' if args[0] == "info" else 'ASN:0x0-0x1a01a-"Notes":\n'

        monkeypatch.setattr(foreground, "_lsappinfo", lsappinfo)
        monkeypatch.setattr(app_switch, "lookup", lambda name: NOTES)
        monkeypatch.setattr(foreground.MacForeground, "front", lambda self: 4242 if desk.in_front else 99)
        monkeypatch.setattr(mac_activation.subprocess, "run", desk.run)
        monkeypatch.setattr(mac_activation.subprocess, "Popen", desk.popen)
        monkeypatch.setattr(mac_activation, "FIRST_SCRIPT_S", 0.05)
        monkeypatch.setattr(mac_activation, "_AT_ONCE_S", 0.05)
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
@pytest.mark.parametrize(("fault", "told"), [("slow", "TimeoutExpired"), ("failed", "CalledProcessError"),
                                             ("missing", "FileNotFoundError"), ("refused", "not activated")])
def test_an_app_the_script_does_not_bring_forward_is_opened_and_the_log_says_so(mac, way, fault, told, caplog) -> None:
    caplog.set_level("INFO")
    desk = mac(["osd-demo export"], fault)
    assert way(lambda: True) and desk.in_front and desk.reopened == 1
    assert told in caplog.text


def test_a_slow_script_is_ended_at_its_limit(mac, monkeypatch) -> None:
    desk = mac(["osd-demo export"], "slow")
    clock = iter([0.0, mac_activation._AT_ONCE_S])
    monkeypatch.setattr(mac_activation, "time", SimpleNamespace(monotonic=clock.__next__, sleep=lambda seconds: None))
    assert bring_back(lambda: True)
    assert desk.scripts[0].killed and desk.reopened == 1


async def test_a_switch_succeeds_in_time_when_the_script_does_not_start(mac) -> None:
    """"switch to X" is given up after ``ANSWERS_WITHIN_S``: the app must be opened from the Dock before that."""
    desk, app = mac(["osd-demo export"], "slow"), Told()
    app.session.use_switch(app_switch.resolve)
    await app.says("switch to Notes")
    assert app.kinds[-1] == "done" and desk.in_front and not app.planner.queries


@pytest.mark.parametrize("way", [show, switch])
def test_a_script_that_is_still_starting_when_the_task_stops_is_ended(mac, way, monkeypatch) -> None:
    """The first one after a login takes seconds: it must not bring the app forward after the stop."""
    monkeypatch.setattr(mac_activation, "FIRST_SCRIPT_S", 60.0)
    monkeypatch.setattr(app_switch, "_SCRIPT_WITHIN_S", 60.0)
    desk = mac(["osd-demo export"], "slow")
    way(lambda: not desk.scripts)
    assert desk.scripts[0].killed and desk.reopened == 0


@pytest.mark.parametrize("way", [show, bring_back])
def test_an_app_macos_refuses_to_open_is_not_in_front(mac, way) -> None:
    desk = mac([], "missing")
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
    caplog.set_level("INFO")
    bundle = tmp_path / "Not Running.app"
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "dev.openskydive.test.not-running"}))
    assert not mac_activation._activated(str(bundle), 1.0, 10.0, lambda: True)
    assert "itself: no window" in caplog.text  # the script's own answer
