"""The rules of qa/live/instant_computer.py: what counts as a command that worked on a real computer."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa" / "live"))
from instant_checks import (  # noqa: E402
    AGENT_ONLY, CHECKS, Answer, Check, NotHere, State, becomes, line, linux_sound, mac_sound, more_by, says, shows, sounds, tally, tried, verdict,
    whole_screens, windows_dark,
)

from openskydive_bridge.commands import LOCAL  # noqa: E402
from openskydive_bridge.instant import match_local  # noqa: E402

ON = Check("dark", "dark mode on", "dark", becomes(True))
# What the system shows when the command did it, and when it did not.
SHOWN: dict[str, tuple[State, State]] = {
    "volume 40": ((41, False), (50, False)), "louder": ((50, False), (40, False)), "小声一点": ((40, False), (50, False)),
    "mute": ((40, True), (40, False)), "取消静音": ((40, False), (40, True)),
    "pause the music": (False, True), "stop the music": (False, True), "播放音乐": (True, False), "next song": (6, 5), "上一首": (4, 5),
    "turn on dark mode": (True, False), "dark mode off": (False, True), "take a screenshot": (6, 5), "lock the screen": (True, False),
    "open example.com": ("Example Domain - Chrome", "New Tab"), "search Bing for salt & pepper": ("salt & pepper - Search", "Example Domain"),
    "打开 GitHub": ("GitHub", "Example Domain"),
}


@pytest.mark.parametrize("after, answer, result", (
    (True, Answer("done", "", 0), "pass"), (False, Answer("done", "", 0), "fail"),
    (True, Answer("failed: x", "", 0), "fail"), (True, Answer("done", "", 1), "fail"),
))
def test_a_command_passes_only_when_the_system_shows_it_and_no_model_was_asked(after, answer, result):
    assert verdict(ON, False, after, answer, agent_only=False)[0] == result


def test_what_a_system_has_no_way_for_must_reach_the_agent():
    assert verdict(ON, None, None, Answer("done", "", 1), agent_only=True)[0] == "agent"
    assert verdict(ON, None, None, Answer("done", "", 0), agent_only=True)[0] == "fail"
    row = tried(ON, lambda what: pytest.fail("read"), lambda words: Answer("done", "", 2), lambda: False, agent_only=True)
    assert (row["result"], row["model_calls"]) == ("agent", 2)
    assert set().union(*AGENT_ONLY.values()) <= {check.group for check in CHECKS}


@pytest.mark.parametrize("right, after, said, fits", (
    (sounds(40, False), (42, False), "", True), (sounds(40, False), (38, False), "", True), (sounds(40, False), (43, False), "", False),
    (sounds(40, True), (40, False), "", False), (sounds(40, True), None, "", False),
    (shows("Example Domain"), "x\nExample Domain - Chrome", "", True), (shows("Example Domain"), "New Tab", "", False), (shows("x"), None, "", False),
    (says("84."), None, "84.", True), (says("84."), None, "85.", False),
))
def test_what_the_system_must_show(right, after, said, fits):
    assert right(None, after, said) is fits


def test_each_check_tells_a_change_from_none_and_every_kind_of_command_is_tried():
    for check in CHECKS:
        if check.reads:
            did, did_not = SHOWN[check.words]
            assert check.right(5, did, "") and not check.right(5, did_not, ""), check.words
    said = {match_local(check.words, None)[0].action for check in CHECKS}
    assert not more_by(1)(None, 1, "")
    assert set(LOCAL) - said <= {"time", "date", "percent", "convert"}


def attempt(states: list[State], answer: Answer, looks: int) -> tuple[dict[str, State], list[str]]:
    seen, asked, times = iter(states), [], iter(range(looks))

    def ask(words: str) -> Answer:
        asked.append(words)
        return answer
    return tried(ON, lambda what: next(seen), ask, lambda: next(times, None) is not None, agent_only=False), asked


def test_a_change_may_show_a_moment_later():
    row, asked = attempt([False, False, True], Answer("done", "Dark mode is on.", 0), looks=5)
    assert row == {"group": "dark", "words": "dark mode on", "result": "pass", "why": "", "said": "Dark mode is on.", "before": False, "after": True, "model_calls": 0}
    assert asked == ["dark mode on"]


@pytest.mark.parametrize("states, answer, looks, why", (
    ([False, False, False], Answer("done", "", 0), 1, "it was False and is False"),
    ([False, False], Answer("failed: x", "", 0), 5, "it ended with failed: x"),
))
def test_what_does_not_change_or_ends_badly_fails(states, answer, looks, why):
    row, _ = attempt(states, answer, looks)
    assert (row["result"], row["why"]) == ("fail", why)


def test_what_is_missing_here_is_not_tried():
    def missing(what: str) -> State:
        raise NotHere("no audio device")
    row = tried(ON, missing, lambda words: pytest.fail("asked"), lambda: False, agent_only=False)
    assert row == {"group": "dark", "words": "dark mode on", "result": "not tried", "why": "no audio device"}


def test_the_end_counts_each_result_and_fails_on_one_failure():
    rows: list[dict[str, State]] = [{"result": "pass"}, {"result": "pass"}, {"result": "not tried"}]
    assert tally(rows) == ("2 pass, 0 fail, 0 agent, 1 not tried", 0)
    assert tally([*rows, {"result": "fail"}])[1] == 1
    assert line(3, {"result": "pass", "words": "mute", "said": "The sound is muted.", "why": ""}) == "pass       3 'mute': The sound is muted."


def test_the_sound_is_read_from_each_systems_tool():
    assert mac_sound("output volume:40, input volume:75, alert volume:100, output muted:false") == (40, False)
    assert mac_sound("output volume:7, input volume:75, alert volume:100, output muted:true") == (7, True)
    assert linux_sound("Volume: front-left: 27525 /  42% / -22.61 dB", "Mute: no") == (42, False)
    assert linux_sound("Volume: mono: 65536 / 100% / 0.00 dB", "Mute: yes") == (100, True)
    for nothing in (lambda: mac_sound("output volume:missing value, output muted:missing value"), lambda: linux_sound("", "")):
        with pytest.raises(NotHere):
            nothing()


def test_dark_mode_and_a_screenshot_are_read():
    assert windows_dark("AppsUseLightTheme    REG_DWORD    0x0") and not windows_dark("AppsUseLightTheme    REG_DWORD    0x1")
    assert whole_screens([((4, 3), 2), ((4, 3), 1), ((2, 3), 9), ((4, 3), 0)], (4, 3)) == 1
