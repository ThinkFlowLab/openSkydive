"""A command that needs no window: it answers by itself or changes something on this computer, with no driver and no model."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from ..messages import Message


class CannotDo(Exception):
    """This computer has no way to do it, or did not do it. The text is for a log."""


class Sound(Protocol):
    def volume(self) -> int: ...
    def set_volume(self, percent: int) -> None: ...
    def set_muted(self, muted: bool) -> None: ...


Wish = Literal["play", "pause", "next", "previous"]


class Media(Protocol):
    def ask(self, wish: Wish) -> bool: ...  # whether a player did it; False: there is none, or it did not


@dataclass(frozen=True)
class System:
    """``None``: this system has no way to do it."""

    lock: Callable[[], None] | None
    set_dark: Callable[[bool], None] | None
    screenshot: Callable[[str], Path] | None  # saves the screen under this name, where the system saves its own
    battery: Callable[[], int | None] | None  # in percent; None: it has no battery


@dataclass(frozen=True)
class Computer:
    """What a local command gets to work with. ``None``: this system has no way to do it."""

    sound: Sound
    now: Callable[[], datetime]
    open_page: Callable[[str], bool]  # in the default browser; whether one took it
    media: Media | None
    system: System


@dataclass(frozen=True)
class Reply:
    """What is said, as a message for the pages and in Chinese for a request in Chinese."""

    message: Message
    chinese: str

    def spoken(self, zh: bool) -> Message:
        return self.message.worded(self.chinese) if zh else self.message


def everywhere(computer: Computer) -> bool:
    return True


@dataclass(frozen=True)
class Local:
    action: str
    words: re.Pattern[str]
    title: Reply
    do: Callable[[re.Match[str], Computer], Reply | None]  # None: these words are for the model after all
    acts: bool  # it changes or opens something: only in Act mode, and not where every step is asked about
    offered: Callable[[Computer], bool] = everywhere  # where not, the whole request is for the agent
