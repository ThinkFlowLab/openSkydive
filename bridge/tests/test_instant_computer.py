"""The rules of qa/live/instant_computer.py: what counts as a command that worked on a real computer."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa" / "live"))
from instant_computer import AGENT_ONLY, Check, becomes, checks, more_by, shows, sounds, told, verdict  # noqa: E402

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
    (shows("Example Domain", "https://example.com/"), "", "x\nExample Domain - Chrome", "", True),
    (shows("Example Domain", "https://example.com/"), "", "https://example.com/", "", True), (shows("Example Domain", "https://example.com/"), "", "New Tab", "", False),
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
