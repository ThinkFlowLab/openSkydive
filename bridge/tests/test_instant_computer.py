"""The rules of qa/live/instant_computer.py: what counts as a command that worked on a real computer."""

import io
import json
import queue
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa" / "live"))
import instant_computer  # noqa: E402
from instant_computer import AGENT_ONLY, Check, NotHere, becomes, checks, more_by, shows, sounds, told, tried, verdict  # noqa: E402

from openskydive_bridge.commands import LOCAL  # noqa: E402
from openskydive_bridge.instant import match_local  # noqa: E402

CHECK = Check("dark", "dark mode on", lambda: True, becomes(True))


@pytest.mark.parametrize("after, ending, calls, agent_only, result", (
    (True, "done", 0, False, "pass"), (False, "done", 0, False, "fail"), (True, "failed: x", 0, False, "fail"), (True, "done", 1, False, "fail"),
    (None, "done", 1, True, "agent"), (None, "done", 0, True, "fail"),
))
def test_a_command_passes_only_when_the_system_shows_it_and_no_model_was_asked(after, ending, calls, agent_only, result):
    assert verdict(CHECK, False, after, "", ending, calls, agent_only)[0] == result


@pytest.mark.parametrize("right, before, after, said, fits", (
    (sounds(40, False), None, (41, False), "", True), (sounds(40, False), None, (43, False), "", False), (sounds(40, True), None, (40, False), "", False),
    (more_by(1), 5, 6, "", True), (more_by(1), 5, 5, "", False),
    (shows("Example Domain"), "", "x\nExample Domain - Chrome", "", True),
    (shows("Example Domain"), "", "New Tab", "", False),
    (told, None, 80, "The battery is at 80%.", True), (told, None, None, "The battery is at 80%.", False), (told, None, None, "This computer has no battery.", True),
))
def test_what_the_system_must_show(right, before, after, said, fits):
    assert right(before, after, said) is fits


class NoPlayer:
    def playing(self) -> bool:
        return True

    def track(self) -> int:
        return 5


def test_every_command_that_needs_no_window_is_tried():
    tried = {match_local(check.words, None)[0].action for check in checks(NoPlayer())}
    assert set(LOCAL) - tried <= {"volume", "time", "date", "percent", "convert"}
    assert set().union(*AGENT_ONLY.values()) <= {check.group for check in checks(NoPlayer())}


# What the system shows when the command did it, and when it did not.
SHOWN = {
    "volume 40": ((41, False), (50, False)), "louder": ((50, False), (40, False)), "小声一点": ((40, False), (50, False)), "mute": ((40, True), (40, False)),
    "取消静音": ((40, False), (40, True)), "pause the music": (False, True), "stop the music": (False, True), "播放音乐": (True, False), "next song": (6, 5), "上一首": (4, 5),
    "turn on dark mode": (True, False), "dark mode off": (False, True), "open example.com": ("Example Domain - Chrome", "New Tab"),
    "search Bing for salt & pepper": ("salt & pepper - Search", "Example Domain"), "打开 GitHub": ("GitHub", "Example Domain"), "take a screenshot": (6, 5), "lock the screen": (True, False),
}


def test_each_check_tells_a_change_from_none():
    for check in checks(NoPlayer()):
        if check.words in SHOWN:
            did, did_not = SHOWN[check.words]
            assert check.right(5, did, "") and not check.right(5, did_not, ""), check.words
    (answer,) = [check for check in checks(NoPlayer()) if check.group == "answer"]
    assert answer.right(None, None, "84.") and not answer.right(None, None, "85.")


class Line:
    """A bridge that ends each command as told, and a model that counts what it was asked."""

    def __init__(self, ending: str = "done", model_calls: int = 0) -> None:
        self.q, self.requests, self.sent = queue.Queue(), [], []
        self._ending, self._model_calls = ending, model_calls

    def send(self, line: dict[str, str]) -> None:
        self.sent.append(line)
        if line["type"] in ("start", "follow_up"):
            self.requests += [{}] * self._model_calls
            self.q.put((0.0, json.dumps({"type": self._ending, "summary": "Dark mode is on.", "reason": "x"})))


def attempt(check: Check, line: Line) -> dict:
    return tried(check, line, line, None, io.StringIO())


def test_a_change_may_show_a_moment_later(monkeypatch):
    monkeypatch.setattr(instant_computer.sys, "platform", "win32")
    looks = iter((False, False, True))
    row = attempt(Check("dark", "dark mode on", lambda: next(looks), becomes(True)), Line())
    assert (row["result"], row["before"], row["after"], row["said"], row["model_calls"]) == ("pass", False, True, "Dark mode is on.", 0)
    assert 0 <= row["seconds"] < 5


def test_what_does_not_change_or_ends_badly_or_reaches_the_model_fails(monkeypatch):
    monkeypatch.setattr(instant_computer.sys, "platform", "win32")
    monkeypatch.setattr(instant_computer, "SHOWS_WITHIN_S", 0.0)
    still = Check("dark", "dark mode on", lambda: False, becomes(True))
    assert attempt(still, Line())["result"] == "fail"
    assert attempt(Check("dark", "dark mode on", lambda: True, becomes(True)), Line(model_calls=1))["model_calls"] == 1
    monkeypatch.setattr(instant_computer, "SHOWS_WITHIN_S", 60.0)
    assert attempt(still, Line(ending="failed"))["result"] == "fail"  # and at once


def test_what_is_missing_here_is_not_tried_and_what_only_the_agent_can_do_is_not_read(monkeypatch):
    def missing() -> bool:
        raise NotHere("no audio device")
    line = Line()
    monkeypatch.setattr(instant_computer.sys, "platform", "win32")
    assert attempt(Check("sound", "mute", missing, becomes(True)), line) == {"group": "sound", "words": "mute", "result": "not tried", "why": "no audio device"}
    assert line.sent == []
    monkeypatch.setattr(instant_computer.sys, "platform", "darwin")
    assert attempt(Check("dark", "dark mode on", missing, becomes(True)), Line(model_calls=1))["result"] == "agent"
