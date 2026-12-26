"""The instant commands, which run without a model. Each module holds one group in ``COMMANDS``.

A new command is an entry in its group, or a new module named in ``GROUPS`` (keys for the browser in front), ``AIMED_GROUPS``
(a control of the window in front, by its name) or ``LOCAL_GROUPS`` (no window at all). It says what it is and starts nothing
by itself: a key and a click go through ``instant.py`` and the Authorizer, a local command through ``local_agent.py``."""

import re

from . import answers, pages, press, scroll, sound, tabs, text, tick, titles, zoom
from .aimed import Aimed
from .local import Local
from .shortcut import Shortcut

GROUPS = (tabs, pages, scroll, text, zoom)
AIMED_GROUPS = (press, tick, titles)
LOCAL_GROUPS = (sound, answers)
ALL: dict[str, Shortcut] = {command.action: command for group in GROUPS for command in group.COMMANDS}
AIMED: dict[str, Aimed] = {command.action: command for group in AIMED_GROUPS for command in group.COMMANDS}
LOCAL: dict[str, Local] = {command.action: command for group in LOCAL_GROUPS for command in group.COMMANDS}


def _all(sentence: str) -> list[tuple[Shortcut | Local, re.Match[str]]]:
    return [(command, heard) for command in (*ALL.values(), *LOCAL.values()) if (heard := command.words.fullmatch(sentence))]


def _only(sentence: str) -> tuple[Shortcut | Local, re.Match[str]] | None:
    """The one command whose words are the whole sentence. Two that both fit are none: that is for the model."""
    found = _all(sentence)
    return found[0] if len(found) == 1 else None


def asked(sentence: str) -> Shortcut | None:
    match _only(sentence):
        case (Shortcut() as command, _):
            return command
    return None


def asked_local(sentence: str) -> tuple[Local, re.Match[str]] | None:
    match _only(sentence):
        case (Local() as command, heard):
            return command, heard
    return None


def asked_aimed(sentence: str) -> tuple[Aimed, re.Match[str]] | None:
    """The one command with a name in it. A sentence that is a command as it stands ("go to the next tab") is that one."""
    found = [(command, heard) for command in AIMED.values() if (heard := command.heard(sentence))]
    return found[0] if len(found) == 1 and not _all(sentence) else None
