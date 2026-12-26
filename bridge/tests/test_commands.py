"""Every instant command, whatever its module: its words are its own, it can run on each system, and its texts exist."""

import json
import re
from pathlib import Path

import pytest

from openskydive_bridge import commands
from openskydive_bridge.commands.shortcut import Shortcut, ctrl_or_cmd, everywhere, sentence
from openskydive_bridge.instant import VERIFIED_PLATFORMS
from openskydive_bridge.plan_steps import unreadable_chord

MESSAGES = json.loads(Path(commands.__file__).parents[1].joinpath("messages.json").read_text(encoding="utf-8"))


@pytest.fixture(params=commands.ALL.values(), ids=lambda command: command.action)
def command(request) -> Shortcut:
    return request.param


def test_no_two_commands_have_the_same_name():
    assert len(commands.ALL) == sum(len(group.COMMANDS) for group in commands.GROUPS)


def test_it_has_keys_that_can_be_read_on_every_system(command):
    assert set(command.keys) >= VERIFIED_PLATFORMS
    assert not [keys for keys in command.keys.values() if unreadable_chord(keys)]


def test_its_texts_are_in_the_catalogue(command):
    assert command.step in MESSAGES["step"] and command.done in MESSAGES["done"]
    assert command.step_zh and command.done_zh


def test_only_the_whole_sentence_is_a_command():
    assert commands.asked("next tab") is commands.ALL["next_tab"]
    for words in ("", "tab", "next tab please", "the next table", "zoom in and out", "放大图片"):
        assert commands.asked(words) is None


def test_words_that_fit_two_commands_are_for_the_model(monkeypatch):
    twin = commands.ALL["zoom_in"]
    monkeypatch.setitem(commands.ALL, "twin", twin)
    assert commands.asked("zoom in") is None
    assert commands.asked("zoom out") is commands.ALL["zoom_out"]


def test_a_sentence_matches_as_a_whole_in_any_of_its_ways():
    either = sentence("a|b", "c")
    assert [bool(re.fullmatch(either, words)) for words in ("a", "b", "c", "ab", "a|b", "")] == [True] * 3 + [False] * 3


def test_keys_by_system():
    assert ctrl_or_cmd("r") == {"darwin": "cmd+r", "win32": "ctrl+r"}
    assert everywhere("end") == {"darwin": "end", "win32": "end"}
