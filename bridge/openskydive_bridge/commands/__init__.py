"""Match complete requests against the browser shortcuts and local questions."""

import re

from . import answers, pages, scroll, tabs, text, zoom
from .answers import Question
from .shortcut import Shortcut

GROUPS = (tabs, pages, scroll, text, zoom)
ALL: dict[str, Shortcut] = {command.action: command for group in GROUPS for command in group.COMMANDS}
QUESTIONS: dict[str, Question] = {question.action: question for question in answers.QUESTIONS}


def asked(sentence: str) -> Shortcut | None:
    """The one command whose words are the whole sentence. Two that both fit are none: that is for the model."""
    found = [command for command in ALL.values() if command.words.fullmatch(sentence)]
    return found[0] if len(found) == 1 else None


def question(sentence: str) -> tuple[Question, re.Match[str]] | None:
    """The question that is the whole sentence, with what was heard in it."""
    if re.search(r"(?<![A-Za-z])M[mMlL](?![A-Za-z])", sentence):  # M means mega and m means milli.
        return None
    sentence = sentence.casefold()
    return next(((asked, heard) for asked in QUESTIONS.values() if (heard := asked.words.fullmatch(sentence))), None)
