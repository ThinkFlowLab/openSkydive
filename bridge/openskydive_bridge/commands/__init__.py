"""The instant commands, which run without a model. Each module holds one group in ``COMMANDS``.

A new command is an entry in its group, or a new module named in ``GROUPS``. It says what it is: it sends nothing by
itself. ``instant.py`` finds the window, and the one path through the Authorizer runs it.

Two kinds need no window: ``QUESTIONS``, which ``answers.py`` answers, and ``CHANGES`` of the computer's sound."""

import re
from collections.abc import Mapping
from typing import TypeVar

from . import answers, pages, scroll, sound, tabs, text, zoom
from .answers import Question
from .shortcut import Shortcut
from .sound import Change

_Kind = TypeVar("_Kind", Question, Change)
GROUPS = (tabs, pages, scroll, text, zoom)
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
    return _whole(QUESTIONS, sentence)


def change(sentence: str) -> tuple[Change, re.Match[str]] | None:
    return _whole(CHANGES, sentence)
