"""A command that needs no window: it answers by itself or changes something on this computer, with no driver and no model."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from ..messages import Message


class CannotDo(Exception):
    """This computer has no way to do it, or did not do it. The text is for a log."""


class Sound(Protocol):
    def volume(self) -> int: ...
    def set_volume(self, percent: int) -> None: ...
    def set_muted(self, muted: bool) -> None: ...


@dataclass(frozen=True)
class Computer:
    """What a local command gets to work with."""

    sound: Sound
    now: Callable[[], datetime]
    open_page: Callable[[str], bool]  # in the default browser; whether one took it


@dataclass(frozen=True)
class Reply:
    """What is said, as a message for the pages and in Chinese for a request in Chinese."""

    message: Message
    chinese: str

    def spoken(self, zh: bool) -> Message:
        return self.message.worded(self.chinese) if zh else self.message


@dataclass(frozen=True)
class Local:
    action: str
    words: re.Pattern[str]
    title: Reply
    do: Callable[[re.Match[str], Computer], Reply | None]  # None: these words are for the model after all
    acts: bool  # it changes or opens something: only in Act mode, and not where every step is asked about
