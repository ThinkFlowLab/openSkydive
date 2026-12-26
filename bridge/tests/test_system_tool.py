"""One of the system's own tools: what it printed, or no success at all."""

import sys

import pytest

from openskydive_bridge import system_tool
from openskydive_bridge.commands.local import CannotDo


def test_a_tool_gives_what_it_printed():
    assert system_tool.asked(sys.executable, "-X", "utf8", "-c", "print(' 音量 42 ')") == "音量 42"


@pytest.mark.parametrize("script, within_s", (("print('42'); raise SystemExit(3)", 30.0), ("import time; time.sleep(9)", 0.2)))
def test_a_tool_that_fails_or_does_not_answer_is_no_success(script, within_s):
    with pytest.raises(CannotDo):
        system_tool.asked(sys.executable, "-c", script, within_s=within_s)


@pytest.mark.parametrize("yes_at, looks, right", ((1, 1, True), (3, 3, True), (9, 4, False)))
def test_a_change_is_waited_for_until_its_time_is_over(monkeypatch, yes_at, looks, right):
    now, seen = [100.0], []
    monkeypatch.setattr(system_tool.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(system_tool.time, "sleep", lambda seconds: now.append(now.pop() + seconds))
    assert system_tool.settled(lambda: seen.append(1) or len(seen) >= yes_at, 2 * system_tool.LOOK_AGAIN_S) is right
    assert len(seen) == looks
