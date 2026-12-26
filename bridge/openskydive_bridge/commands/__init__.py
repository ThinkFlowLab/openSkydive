"""The instant commands, which run without a model. Each module holds one group in ``COMMANDS``.

A new command is an entry in its group, or a new module named in ``GROUPS`` (keys for the browser in front) or ``LOCAL_GROUPS``
(no window at all). It says what it is and starts nothing by itself: a key goes through ``instant.py`` and the Authorizer, a
local command through ``local_agent.py``."""

import re

from . import answers, media, pages, scroll, sound, system, tabs, text, websites, zoom
from .local import Local
from .shortcut import Shortcut

GROUPS = (tabs, pages, scroll, text, zoom)
LOCAL_GROUPS = (sound, answers, websites, media, system)
ALL: dict[str, Shortcut] = {command.action: command for group in GROUPS for command in group.COMMANDS}
LOCAL: dict[str, Local] = {command.action: command for group in LOCAL_GROUPS for command in group.COMMANDS}


def _only(sentence: str) -> tuple[Shortcut | Local, re.Match[str]] | None:
    """The one command whose words are the whole sentence. Two that both fit are none: that is for the model."""
    found = [(command, heard) for command in (*ALL.values(), *LOCAL.values()) if (heard := command.words.fullmatch(sentence))]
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
