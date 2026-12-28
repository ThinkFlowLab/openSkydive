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
    direction: Literal["up", "down", "left", "right"]
    pages: float


Way = str | Wheel


def chord_of(way: Way) -> str | None:
    return way if isinstance(way, str) else None


@dataclass(frozen=True)
class Shortcut:
    """A command that is one input to the browser or the app in front. ``step`` and ``done`` are codes in messages.json."""

    action: str
    words: re.Pattern[str]  # of the sentence in lower case, without please and the like
    keys: Mapping[str, Way]  # by system: "darwin", "win32", "linux"
    step: str
    step_zh: str
    done: str
    done_zh: str
    retitles: bool = False  # it shows another page, so a new window title is the proof that it worked
    may_mean_the_answer: bool = False  # right after the model's turn, "copy that" can mean what it did or said
    only_in: frozenset[str] = frozenset()  # browsers, in lower case, where the keys mean this; empty: in all
    place: Literal["browsers", "apps", "anywhere"] = "browsers"  # "apps": every known app but a browser
    asks: bool = False  # in both modes: it can write over something
    begins_lines: bool = False  # Enter, which in most places sends or confirms
    needs: Literal["editable", "selection", "text"] = "editable"  # what has to have the keyboard in an app that is no browser

    def runs_in(self, browser: str) -> bool:
        return not self.only_in or browser.casefold() in self.only_in


CHROMIUM = frozenset({
    "chrome", "google chrome", "google chrome beta", "google chrome canary", "google chrome dev", "chromium",
    "msedge", "edge", "microsoft edge", "microsoft edge beta", "microsoft edge dev", "microsoft edge canary",
    "brave", "brave browser", "brave browser beta", "brave browser nightly",
})


def by_system(mac: str, others: str) -> dict[str, str]:
    return {"darwin": mac, "win32": others, "linux": others}


def ctrl_or_cmd(key: str) -> dict[str, str]:
    """The same key with each system's own modifier."""
    return by_system(f"cmd+{key}", f"ctrl+{key}")


_WRITTEN = {"left": "←", "right": "→", "Return": "Enter"}


def shown_keys(keys: str) -> str:
    """The keys as a person reads them: Cmd+Shift+T, Alt+←."""
    return "+".join(_WRITTEN.get(key, key.capitalize()) for key in keys.split("+"))


def everywhere(keys: str) -> dict[str, str]:
    return by_system(keys, keys)
