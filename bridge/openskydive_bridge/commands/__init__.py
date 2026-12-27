"""The instant commands, which run without a model. Each module holds one group in ``COMMANDS``.

A new command is an entry in its group, or a new module named in ``GROUPS``. It says what it is: it sends nothing by
itself. ``instant.py`` finds the window, and the one path through the Authorizer runs it."""

from . import pages, scroll, tabs, text, zoom
from .shortcut import Shortcut

GROUPS = (tabs, pages, scroll, text, zoom)
ALL: dict[str, Shortcut] = {command.action: command for group in GROUPS for command in group.COMMANDS}


def asked(sentence: str) -> Shortcut | None:
    """The one command whose words are the whole sentence. Two that both fit are none: that is for the model."""
    found = [command for command in ALL.values() if command.words.fullmatch(sentence)]
    return found[0] if len(found) == 1 else None
