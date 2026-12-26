"""What one instant command is: the words that ask for it, the keys that do it, and what the person reads."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal


def sentence(*ways: str) -> re.Pattern[str]:
    """A pattern for the whole sentence, said in any of these ways. Half a match is no match."""
    return re.compile("|".join(f"(?:{way})" for way in ways))


@dataclass(frozen=True)
class Wheel:
    """A turn of the mouse wheel over the page, which moves it whatever has the keyboard. ``pages``: how far, in the driver's pages."""

    direction: Literal["up", "down"]
    pages: float


@dataclass(frozen=True)
class PageKey:
    """A key that scrolls the page, but changes a list or a slider that has the keyboard: pressed only while none has it."""

    key: str


Way = str | Wheel | PageKey  # a string: the keys to press


def chord_of(way: Way) -> str | None:
    """The keys to press, or None where the wheel turns."""
    match way:
        case Wheel():
            return None
        case PageKey(key=chord) | str(chord):
            return chord


@dataclass(frozen=True)
class Shortcut:
    """A command that is one input to the browser in front. ``step`` and ``done`` are codes in messages.json."""

    action: str
    words: re.Pattern[str]  # of the sentence in lower case, without please and the like
    keys: Mapping[str, Way]  # by system: "darwin", "win32"
    step: str
    step_zh: str
    done: str
    done_zh: str
    retitles: bool = False  # it shows another page, so a new window title is the proof that it worked
    may_mean_the_answer: bool = False  # right after the model's turn, "copy that" can mean what it did or said
    only_in: frozenset[str] = frozenset()  # browsers, in lower case, where the keys mean this; empty: in all

    def runs_in(self, browser: str) -> bool:
        return not self.only_in or browser.casefold() in self.only_in


CHROMIUM = frozenset({
    "chrome", "google chrome", "google chrome beta", "google chrome canary", "google chrome dev", "chromium",
    "msedge", "edge", "microsoft edge", "microsoft edge beta", "microsoft edge dev", "microsoft edge canary",
    "brave", "brave browser", "brave browser beta", "brave browser nightly",
})


def ctrl_or_cmd(key: str) -> dict[str, str]:
    """The same key with each system's own modifier."""
    return {"darwin": f"cmd+{key}", "win32": f"ctrl+{key}"}


_WRITTEN = {"left": "←", "right": "→"}


def shown_keys(keys: str) -> str:
    """The keys as a person reads them: Cmd+Shift+T, Alt+←."""
    return "+".join(_WRITTEN.get(key, key.capitalize()) for key in keys.split("+"))


def everywhere(keys: str) -> dict[str, str]:
    return {"darwin": keys, "win32": keys}
