"""Match complete requests for browser commands, local answers and output volume."""

import re
from collections.abc import Mapping
from typing import TypeVar

from . import answers, pages, player, press, scroll, site_keys, sound, tabs, text, tick, titles, zoom
from .aimed import Aimed
from .answers import Question
from .shortcut import Shortcut
from .sound import Change

_Kind = TypeVar("_Kind", Question, Change)
GROUPS = (tabs, pages, scroll, text, zoom)
AIMED = {command.action: command for group in (press, tick, titles, player, site_keys) for command in group.COMMANDS}
ALL: dict[str, Shortcut] = {command.action: command for group in GROUPS for command in group.COMMANDS}
QUESTIONS: dict[str, Question] = {question.action: question for question in answers.QUESTIONS}
CHANGES: dict[str, Change] = {change.action: change for change in sound.CHANGES}


def asked(sentence: str) -> Shortcut | None:
    """The one command whose words are the whole sentence. Two that both fit are none: that is for the model."""
    found = [command for command in ALL.values() if command.words.fullmatch(sentence)]
    return found[0] if len(found) == 1 else None


def _whole(kind: Mapping[str, _Kind], sentence: str) -> tuple[_Kind, re.Match[str]] | None:
    """The one of these that is the whole sentence, with what was heard in it."""
    return next(((asked, heard) for asked in kind.values() if (heard := asked.words.fullmatch(sentence))), None)


def question(sentence: str) -> tuple[Question, re.Match[str]] | None:
    """The question that is the whole sentence, with what was heard in it."""
    if re.search(r"(?<![A-Za-z])M[mMlL](?![A-Za-z])", sentence):  # M means mega and m means milli.
        return None
    return _whole(QUESTIONS, sentence.casefold())


def change(sentence: str) -> tuple[Change, re.Match[str]] | None:
    return _whole(CHANGES, sentence)


def asked_aimed(sentence: str) -> tuple[Aimed, re.Match[str]] | None:
    found = [(command, heard) for command in AIMED.values() if (heard := command.heard(sentence))]
    return found[0] if len(found) == 1 and not any(c.words.fullmatch(sentence) for c in ALL.values()) else None
