"""Commands that need no window: what they say, what they do to the computer, and when they are for the agent."""

import re
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from tests.test_instant import FakeDesktop, RecordingPlanner, _auto_ack_keys, _wait_for

from openskydive_bridge import commands, computer_sound
from openskydive_bridge.commands.answers import converted, written
from openskydive_bridge.commands.local import CannotDo, Computer, System
from openskydive_bridge.commands.sound import number
from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import match, match_local
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.session import Session


class FakeSound:
    def __init__(self, level: int = 50, stuck: bool = False) -> None:
        self.level, self.muted, self.stuck = level, False, stuck

    def volume(self) -> int:
        return self.level

    def set_volume(self, percent: int) -> None:
        self.level = self.level if self.stuck else percent

    def set_muted(self, muted: bool) -> None:
        self.muted = muted


def computer(sound: FakeSound, pages: list[str] | None = None) -> Computer:
    """``pages`` gets each address that is opened; without it there is no browser."""
    def open_page(address: str) -> bool:
        if pages is not None:
            pages.append(address)
        return pages is not None
    return Computer(sound=sound, now=lambda: datetime(2026, 12, 6, 16, 4), open_page=open_page, media=None,
                    system=System(lock=None, set_dark=None, dark_needs=None, screenshot=None))


def said(words: str, sound: FakeSound | None = None) -> str | None:
    found = match_local(words, None)
    if found is None:
        return None
    command, heard, zh = found
    reply = command.do(heard, computer(sound or FakeSound()))
    return None if reply is None else str(reply.spoken(zh))


@pytest.mark.parametrize("words, answer", (
    ("What time is it?", "It is 16:04."), ("what's the time now", "It is 16:04."), ("现在几点了？", "现在是 16:04。"),
    ("what day is it today?", "Today is Sunday, 6 December 2026."), ("今天星期几", "今天是 2026 年 12 月 6 日，星期日。"),
    ("What is 12 times 7?", "84."), ("12*7", "84."), ("3 - 5 =", "-2."), ("10 divided by 4", "2.5."), ("1 / 3", "0.333333333333."),
    ("0.1 + 0.2", "0.3."), ("12乘以7等于多少？", "84。"), ("7 / 0", None),
    ("15 % of 80", "12."), ("what's 7.5 percent of 200?", "15."), ("80的百分之15是多少", "12。"), ("80的15%", "12。"),
    ("convert 5 miles to km", "8.04672 km."), ("how much is 100 fahrenheit in celsius?", "37.777778 °C."), ("5公里是多少英里", "3.106856 mi。"),
    ("2 hours in minutes", "120 min."), ("5 miles in kilos", None),
    ("what time is it in Tokyo", None), ("what is the meaning of life", None), ("12 times", None), ("1 2 3", None),
))
def test_answers(words, answer):
    assert said(words) == answer


def test_a_date_with_two_digits_and_a_weekday():
    command, heard, zh = match_local("what's today's date", None)
    now = replace(computer(FakeSound()), now=lambda: datetime(2026, 12, 25))
    assert str(command.do(heard, now).spoken(zh)) == "Today is Friday, 25 December 2026."


@pytest.mark.parametrize("value, text", (("12.500000", "12.5"), ("100", "100"), ("0", "0"), ("0.0000001", "0.0000001"), ("1.23456789", "1.234568")))
def test_a_number_is_written_short(value, text):
    assert written(Decimal(value)) == text


def test_temperatures_have_other_zeros():
    assert converted(Decimal(20), "°C", "°F") == 68 and converted(Decimal(68), "°F", "°C") == 20
    assert converted(Decimal(1), "°C", "m") is None and converted(Decimal(1), "m", "kg") is None


@pytest.mark.parametrize("words, level, muted", (
    ("louder", 60, False), ("turn the volume up", 60, False), ("volume up", 60, False), ("大声点", 60, False), ("调大音量", 60, False),
    ("quieter please", 40, False), ("turn it down", 40, False), ("小声一点", 40, False),
    ("volume to thirty", 30, False), ("set the volume to 35%", 35, False), ("volume 100", 100, False), ("volume to half", 50, False),
    ("音量调到百分之20", 20, False), ("音量调到 40", 40, False), ("把声音调到最大", 100, False), ("volume twenty-five", 25, False),
    ("mute", 50, True), ("turn off the sound", 50, True), ("静音", 50, True), ("unmute", 50, False), ("取消静音", 50, False),
))
def test_sound(words, level, muted):
    sound = FakeSound()
    assert said(words, sound) is not None
    assert (sound.level, sound.muted) == (level, muted)


@pytest.mark.parametrize("start, words, end", ((95, "louder", 100), (5, "quieter", 0)))
def test_the_volume_stays_between_none_and_all(start, words, end):
    sound = FakeSound(start)
    assert said(words, sound) == f"The volume is at {end}%."


def test_a_volume_that_does_not_change_is_not_called_changed():
    with pytest.raises(CannotDo):
        said("volume 80", FakeSound(20, stuck=True))


@pytest.mark.parametrize("words", ("volume to 300", "volume to banana", "make it", "mute me", "don't mute", "louder music on Spotify", "up the hill"))
def test_what_is_not_a_volume_is_for_the_agent(words):
    assert said(words) is None


@pytest.mark.parametrize("words, value", (("thirty", 30), ("ninety nine", 99), ("twenty ten", None), ("a hundred", 100), ("101", None), ("7", 7), ("thirty zero", None)))
def test_numbers(words, value):
    assert number(words) == value


def test_no_sentence_is_both_a_key_and_a_local_command():
    for words in ("next tab", "scroll down", "undo"):
        assert match(words) is not None and match_local(words, None) is None
    for words in ("louder", "what time is it?"):
        assert match(words) is None and match_local(words, None) is not None
    assert not commands.ALL.keys() & commands.LOCAL.keys()


async def run(words: str, sound: FakeSound, *, mode: str = "act", scope=None, confirm_all: bool = False, computer_=computer):
    events: list[Event] = []
    planner, desktop = RecordingPlanner(), FakeDesktop()
    session = Session(planner, lambda _: None, confirm=True, confirm_all=confirm_all, driving=Driving(desktop, lambda _: None),
                      scope=scope or EveryApp(), instant=True, instant_target=lambda: None, computer=computer_(sound))
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t", "text": words, "mode": mode}))
    await _wait_for(events, "done")
    await session.close()
    assert desktop.calls == []
    return next(event.fields["summary"] for event in events if event.type == "done"), planner.queries


@pytest.mark.asyncio
async def test_a_local_command_needs_no_window_and_no_model():
    sound = FakeSound()
    assert await run("volume 30", sound) == ("The volume is at 30%.", [])
    assert sound.level == 30


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ("dry", "guide"))
async def test_only_act_mode_changes_the_computer(mode):
    sound = FakeSound()
    summary, asked = await run("mute", sound, mode=mode)
    assert (summary, asked, sound.muted) == ("Dry run: Mute the sound (nothing clicked or pressed).", [], False)
    assert (await run("12 * 7", sound, mode=mode))[0] == "84."


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ({"scope": OneApp("Notes")}, {"confirm_all": True}))
async def test_a_change_is_for_the_agent_in_private_mode_and_where_every_step_is_asked_about(held):
    sound = FakeSound()
    _, asked = await run("volume 30", sound, **held)
    assert len(asked) == 1 and sound.level == 50
    assert (await run("12 * 7", sound, **held)) == ("84.", [])


@pytest.mark.asyncio
async def test_a_computer_that_cannot_do_it_says_so():
    assert await run("volume 80", FakeSound(20, stuck=True)) == ("This computer could not do it: Set the volume.", [])


@pytest.mark.asyncio
async def test_words_that_turn_out_to_be_for_the_agent_reach_it():
    _, asked = await run("7 / 0", FakeSound())
    assert len(asked) == 1 and "7 / 0" in asked[0]


@pytest.mark.parametrize("platform, kind", (("darwin", "MacSound"), ("win32", "WindowsSound"), ("linux", "LinuxSound")))
def test_each_system_has_its_own_sound(platform, kind):
    assert type(computer_sound.computer_sound(platform)).__name__ == kind


@pytest.mark.parametrize("sound, answer, level", (
    (computer_sound.MacSound(), "42", 42),
    (computer_sound.LinuxSound(), "Volume: front-left: 27525 /  42% / -22.61 dB,   front-right: 27525 /  42%", 42),
))
def test_the_volume_is_read_from_the_systems_own_tool(monkeypatch, sound, answer, level):
    monkeypatch.setattr(computer_sound, "asked", lambda *command: answer)
    assert sound.volume() == level


@pytest.mark.parametrize("sound", (computer_sound.MacSound(), computer_sound.LinuxSound()))
def test_an_output_without_a_volume_is_no_volume(monkeypatch, sound):
    monkeypatch.setattr(computer_sound, "asked", lambda *command: "missing value")
    with pytest.raises(CannotDo):
        sound.volume()


def test_a_tool_that_is_missing_or_fails_is_named():
    with pytest.raises(CannotDo, match="openskydive-no-such-tool"):
        computer_sound.asked("openskydive-no-such-tool")


def test_no_file_has_a_broken_letter():
    for path in Path(commands.__file__).parent.glob("*.py"):
        assert not re.search("�", path.read_text(encoding="utf-8")), path.name
