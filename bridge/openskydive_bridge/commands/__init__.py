"""The instant commands, which run without a model. Each module holds one group in ``COMMANDS``.

A new command is an entry in its group, or a new module named in ``GROUPS``. It says what it is: it sends nothing by
itself. ``instant.py`` finds the window, and the one path through the Authorizer runs it."""

import re

from . import pages, press, scroll, tabs, text, tick, titles, zoom
from .aimed import Aimed
from .shortcut import Shortcut

GROUPS = (tabs, pages, scroll, text, zoom)
AIMED = {command.action: command for group in (press, tick, titles) for command in group.COMMANDS}
ALL: dict[str, Shortcut] = {command.action: command for group in GROUPS for command in group.COMMANDS}


def asked(sentence: str) -> Shortcut | None:
    """The one command whose words are the whole sentence. Two that both fit are none: that is for the model."""
    found = [command for command in ALL.values() if command.words.fullmatch(sentence)]
    return found[0] if len(found) == 1 else None


def asked_aimed(sentence: str) -> tuple[Aimed, re.Match[str]] | None:
    found = [(command, heard) for command in AIMED.values() if (heard := command.heard(sentence))]
    return found[0] if len(found) == 1 and not any(c.words.fullmatch(sentence) for c in ALL.values()) else None
