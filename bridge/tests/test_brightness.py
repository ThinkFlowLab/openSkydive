"""The brightness of the screen: which words change it, how far, and when the request is for the model."""

import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openskydive_bridge import computer_brightness, computer_media, session as session_mod
from openskydive_bridge.commands.brightness import target
from openskydive_bridge.computer_brightness import Dimming, for_platform
from openskydive_bridge.instant import brightness_wish
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import EveryApp, OneApp
from tests.test_local_answers import Told, _wait_for


@pytest.mark.parametrize("words, wish", (
    ("Make the screen brighter", "up"), ("make my screen a bit brighter", "up"), ("brighten the display", "up"), ("turn the screen brightness up", "up"),
    ("turn up the screen brightness a little", "up"), ("increase the screen brightness", "up"), ("screen brightness up", "up"), ("raise the brightness of the screen", "up"),
    ("调高屏幕亮度", "up"), ("提高屏幕亮度", "up"), ("屏幕亮度调高一点", "up"), ("把屏幕亮度调高", "up"), ("屏幕亮度高一点", "up"), ("把屏幕调亮", "up"), ("屏幕亮一点", "up"), ("请调亮屏幕", "up"),
    ("dim the screen", "down"), ("make the screen dimmer", "down"), ("turn down the display brightness", "down"), ("turn my screen brightness down a bit", "down"),
    ("lower the screen brightness", "down"), ("screen brightness down", "down"),
    ("调低屏幕亮度", "down"), ("降低屏幕亮度", "down"), ("屏幕亮度调低点", "down"), ("把屏幕亮度调低一些", "down"), ("屏幕亮度低一点", "down"), ("把屏幕调暗一点", "down"), ("屏幕暗一点", "down"), ("调暗屏幕", "down"),
    ("set the screen brightness to 40%", 40), ("screen brightness to forty", 40), ("turn the brightness of my display down to 20", 20), ("set screen brightness 70", 70),
    ("screen brightness 35%", 35), ("screen brightness to max", 100), ("屏幕亮度调到40", 40), ("把屏幕亮度调到百分之三十", 30), ("屏幕的亮度调到一半", 50),
))
def test_what_each_sentence_asks_for(words, wish):
    assert brightness_wish(words) == wish


@pytest.mark.parametrize("words", (
    "increase the brightness", "raise brightness", "turn the brightness up", "turn up the brightness", "brightness up", "lower the brightness", "reduce the brightness",
    "decrease brightness", "turn the brightness down", "brightness down", "set the brightness to 40%", "brightness to 40", "brightness 40%",
    "提高亮度", "调高亮度", "亮度调高一点", "把亮度调高", "亮度高一点", "降低亮度", "调低亮度", "亮度调低点", "把亮度调低", "亮度低一点", "亮度调到40",
    "brighter", "dimmer", "make it brighter", "make the screen darker", "brightness", "screen brightness", "screen brightness 40", "screen brightness to 0", "screen brightness to 101", "屏幕亮度调到零",
    "turn the keyboard brightness up", "make the photo brighter", "how bright is the screen", "don't dim the screen", "dim the screen and lock it",
    "屏幕亮", "屏幕亮度高", "屏幕亮度", "亮度", "不要调暗屏幕", "调高图片亮度", "screen brightness to ②0",
))
def test_what_is_for_the_model(words):
    assert brightness_wish(words) is None


@pytest.mark.parametrize("wish, now, levels, wanted", (
    ("up", 50, range(101), 60), ("up", 95, range(101), 100), ("up", 100, range(101), 100), ("up", 50, (0, 50, 100), 100),
    ("down", 50, range(101), 40), ("down", 5, range(101), 1), ("down", 1, range(101), 1), ("down", 50, (0, 25, 50), 25), ("down", 20, (0, 20), 20),
    (40, 90, range(101), 40), (40, 90, (0, 25, 50, 100), 50), (1, 90, range(101), 1), (3, 90, (0, 10), 10), (40, 70, (), 70)))
def test_the_level_that_is_meant(wish, now, levels, wanted):
    assert target(wish, now, levels) == wanted


@pytest.mark.asyncio
@pytest.mark.parametrize("words, wish, said", (
    ("dim the screen", "down", "The screen brightness is at 40%."), ("屏幕亮度调到40", 40, "屏幕亮度为 40%。")))
async def test_a_change_needs_no_model_and_no_question(words, wish, said):
    told, change = Told(), Mock(side_effect=lambda allowed: allowed())
    dimmer = Mock(return_value=Dimming(40, change))
    told.session.use_dimmer(dimmer)
    await told.says(words)
    assert (told.said, told.planner.queries) == ([said], [])
    dimmer.assert_called_once_with(wish)
    change.assert_called_once()
    assert not {"confirm", "task_model"} & set(told.kinds)


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ("background", "scope", "all", "off", "private", "unsure", "none"))
async def test_what_may_not_or_cannot_be_changed_goes_to_the_model_once(why):
    told = Told(scope=OneApp("Notes") if why == "scope" else EveryApp(), confirm_all=why == "all", instant=why != "off")
    told.session._private = why == "private"
    dimmer = Mock(return_value=None)
    told.session.use_dimmer(None if why == "none" else dimmer)
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "dim the screen", "mode": "act", "background": why == "background"}))
        await _wait_for(told._events, "done", "failed")
    finally:
        await told.session.close()
    assert [query.count("dim the screen") for query in told.planner.queries] == [1]
    assert dimmer.call_count == (why == "unsure")


@pytest.mark.asyncio
async def test_right_after_the_models_turn_it_is_for_the_model():
    told = Told()
    told.session.use_dimmer(lambda wish: pytest.fail("changed the brightness"))
    await told.says("how do I save battery?", "dim the screen")
    assert len(told.planner.queries) == 2


@pytest.mark.asyncio
async def test_other_words_go_on_to_the_other_commands():
    told = Told()
    told.session.use_dimmer(lambda wish: pytest.fail("changed the brightness"))
    await told.says("brighter")
    assert len(told.planner.queries) == 1


@pytest.mark.asyncio
async def test_a_screen_that_does_not_answer_leaves_it_to_the_model(monkeypatch):
    monkeypatch.setattr(session_mod, "SETTING_READ_TIMEOUT_S", 0.05)
    told, goes = Told(), threading.Event()
    told.session.use_dimmer(lambda wish: goes.wait(2))
    await told.says("dim the screen")
    goes.set()
    assert len(told.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, words, said", (
    ("dry", "dim the screen", "Dry run: Turn the screen brightness down (nothing clicked or pressed)."),
    ("guide", "make the screen brighter", "Turn the screen brightness up"), ("guide", "屏幕亮度调到40", "调整屏幕亮度")))
async def test_a_preview_reads_and_changes_nothing(mode, words, said):
    told, dimmer = Told(mode=mode), Mock()
    told.session.use_dimmer(dimmer)
    await told.says(words)
    assert told.said == [said] and not told.planner.queries
    dimmer.assert_not_called()


@pytest.mark.asyncio
async def test_a_screen_that_did_not_take_it_is_a_failure():
    told = Told()
    told.session.use_dimmer(lambda wish: Dimming(40, lambda allowed: False))
    await told.says("dim the screen")
    assert told.kinds[-1] == "failed" and "40%" not in told.said[0] and not told.planner.queries


class Backlight:
    """A light under /sys/class/backlight, and logind that sets it. ``ignores``: it answers and changes nothing."""

    def __init__(self, folder: Path, now: int, most: int, ignores: bool) -> None:
        self.light, self.calls, self._ignores = folder / "intel_backlight", [], ignores
        self.light.mkdir()
        (self.light / "max_brightness").write_text(f"{most}\n")
        (self.light / "brightness").write_text(f"{now}\n")

    def run(self, *command: str) -> str:
        assert command[:-2] == ("busctl", "call", "--system", "org.freedesktop.login1", "/org/freedesktop/login1/session/auto",
                                "org.freedesktop.login1.Session", "SetBrightness", "ssu", "backlight") and command[-2] == self.light.name
        self.calls.append(int(command[-1]))
        if not self._ignores:
            (self.light / "brightness").write_text(command[-1])
        return ""


@pytest.fixture
def linux(monkeypatch, tmp_path):
    def with_(now: int = 500, most: int = 1000, ignores: bool = False):
        light = Backlight(tmp_path, now, most, ignores)
        monkeypatch.setattr(computer_brightness, "_BACKLIGHTS", tmp_path)
        monkeypatch.setattr(computer_brightness, "asked", light.run)
        monkeypatch.setattr(computer_brightness, "settled", lambda look: look())
        monkeypatch.setattr(computer_brightness.shutil, "which", lambda tool: tool if tool == "busctl" else None)
        return light, for_platform("linux")
    return with_


@pytest.mark.parametrize("now, most, wish, percent, raw", (
    (500, 1000, "up", 60, 600), (500, 1000, "down", 40, 400), (500, 1000, 1, 1, 10), (4, 7, "up", 71, 5), (4, 7, "down", 43, 3), (1, 7, "down", 14, 1),
    (50, 100, "up", 60, 60), (3, 1, 40, 100, 1), (120000, 120000, "up", 100, 120000), (1, 99, 1, 1, 1)))
def test_linux_sets_the_level_and_reads_it_back(linux, now, most, wish, percent, raw):
    light, dimmer = linux(now, most)
    dimming = dimmer(wish)
    assert dimming.percent == percent and not light.calls
    assert dimming.change(lambda: True) is True and light.calls == [raw]


def test_linux_is_unsure_of_a_change_that_nothing_confirms(linux):
    light, dimmer = linux(ignores=True)
    with pytest.raises(TimeoutError):
        dimmer("up").change(lambda: True)
    assert light.calls == [600]


def test_linux_asks_for_permission_before_the_change(linux):
    light, dimmer = linux()
    assert dimmer("up").change(lambda: False) is False and not light.calls


@pytest.mark.parametrize("trouble", ("set", "second light", "gone"))
def test_linux_does_not_go_on_from_an_older_level(linux, tmp_path, trouble):
    light, dimmer = linux()
    dimming = dimmer("up")
    match trouble:
        case "set":
            (light.light / "brightness").write_text("900")
        case "second light":
            (tmp_path / "acpi_video0").mkdir()
        case "gone":
            (light.light / "brightness").unlink()
    assert dimming.change(lambda: True) is False and not light.calls


def test_linux_is_unsure_after_a_failure_of_logind(linux, monkeypatch):
    _, dimmer = linux()
    monkeypatch.setattr(computer_brightness, "asked", Mock(side_effect=computer_media.MediaError("busctl")))
    with pytest.raises(TimeoutError):
        dimmer("up").change(lambda: True)


def test_linux_is_unsure_when_the_light_goes_with_the_change(linux, monkeypatch):
    light, dimmer = linux()
    monkeypatch.setattr(computer_brightness, "asked", lambda *command: (light.light / "brightness").unlink())
    with pytest.raises(TimeoutError):
        dimmer("up").change(lambda: True)


@pytest.mark.parametrize("what", ("no folder", "none", "two", "words", "no levels"))
def test_linux_without_the_one_light_leaves_it_to_the_model(linux, tmp_path, monkeypatch, what):
    light, dimmer = linux(most=0 if what == "no levels" else 1000)
    match what:
        case "no folder":
            monkeypatch.setattr(computer_brightness, "_BACKLIGHTS", tmp_path / "missing")
        case "none":
            monkeypatch.setattr(computer_brightness, "_BACKLIGHTS", light.light.parent.joinpath("empty"))
            computer_brightness._BACKLIGHTS.mkdir()
        case "two":
            (tmp_path / "acpi_video0").mkdir()
        case "words":
            (light.light / "brightness").write_text("bright")
    assert dimmer("up") is None


@pytest.fixture
def windows(monkeypatch):
    def with_(said: str = "50:0,25,50,75,100\n", error: Exception | None = None, took: bool | Exception = True, ready: bool = True):
        monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
        read = Mock(return_value=SimpleNamespace(stdout=said), side_effect=error)
        monkeypatch.setattr(subprocess, "run", read)

        def answers(command: list[str], allowed: Callable[[], bool]) -> bool:
            if not ready or not allowed():
                return False
            if isinstance(took, Exception):
                raise took
            return took

        reply = Mock(side_effect=answers)
        monkeypatch.setattr(computer_brightness, "windows_reply", reply)
        return read, reply, for_platform("win32")
    return with_


def test_windows_takes_a_level_of_the_screen(windows):
    read, reply, dimmer = windows()
    dimming = dimmer("up")
    assert dimming.percent == 75 and not reply.called
    assert "WmiMonitorBrightness" in read.call_args.args[0][-1]
    assert read.call_args.kwargs == {"stdin": subprocess.DEVNULL, "capture_output": True, "text": True, "check": True, "timeout": 4.0, "creationflags": 0x08000000}
    assert dimming.change(lambda: True) is True
    command, given = reply.call_args.args
    assert command[-1].startswith("$wanted = 75; $now = 50\n") and "WmiSetBrightness(1, $wanted)" in command[-1] and given() is True


def test_the_window_flag_is_only_for_windows(windows, monkeypatch):
    read, _, dimmer = windows()
    monkeypatch.delattr(subprocess, "CREATE_NO_WINDOW")
    dimmer("up")
    assert read.call_args.kwargs["creationflags"] == 0


@pytest.mark.parametrize("trouble", ({"said": ""}, {"said": "50:"}, {"said": "a:1,2"}, {"error": OSError()},
                                     {"error": subprocess.TimeoutExpired("powershell", 4)}, {"error": subprocess.CalledProcessError(1, "powershell")}))
def test_windows_without_the_one_screen_leaves_it_to_the_model(windows, trouble):
    assert windows(**trouble)[2]("up") is None


@pytest.mark.parametrize("trouble, allowed", (({"ready": False}, True), ({}, False)))
def test_windows_reports_a_change_that_was_not_sent(windows, trouble, allowed):
    assert windows(**trouble)[2]("up").change(lambda: allowed) is False


def test_windows_without_powershell_sends_nothing(windows):
    _, reply, dimmer = windows()
    reply.side_effect = computer_media.MediaError("no such program")
    assert dimmer("up").change(lambda: True) is False


@pytest.mark.parametrize("took", (False, computer_media.MediaError("gone")))
def test_windows_is_unsure_of_a_change_that_nothing_confirms(windows, took):
    with pytest.raises(TimeoutError):
        windows(took=took)[2]("up").change(lambda: True)


def test_a_mac_and_a_linux_without_busctl_have_no_documented_way(monkeypatch):
    monkeypatch.setattr(computer_brightness.shutil, "which", lambda tool: None)
    assert for_platform("darwin") is None and for_platform("linux") is None
