"""What one instant command is: the words that ask for it, the keys that do it, and what the person reads."""

import re
from collections.abc import Mapping
from dataclasses import dataclass


def sentence(*ways: str) -> re.Pattern[str]:
    """A pattern for the whole sentence, said in any of these ways. Half a match is no match."""
    return re.compile("|".join(f"(?:{way})" for way in ways))


@dataclass(frozen=True)
class Shortcut:
    """A command that is a key press in the browser in front. ``step`` and ``done`` are codes in messages.json."""

    action: str
    words: re.Pattern[str]  # of the sentence in lower case, without please and the like
    keys: Mapping[str, str]  # by system: "darwin", "win32", "linux"
    step: str
    step_zh: str
    done: str
    done_zh: str
    retitles: bool = False  # it shows another page, so a new window title is the proof that it worked
    times: int = 1  # how often the keys are pressed
    may_mean_the_answer: bool = False  # right after the model's turn, "copy that" can mean what it did or said
    only_in: frozenset[str] = frozenset()  # browsers, in lower case, where the keys mean this; empty: in all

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


_WRITTEN = {"pagedown": "Page Down", "pageup": "Page Up", "up": "↑", "down": "↓", "left": "←", "right": "→"}
_ON_A_MACBOOK = {"pagedown": "Fn+↓", "pageup": "Fn+↑", "home": "Fn+←", "end": "Fn+→"}  # it has no key with that name


def shown_keys(keys: str, platform: str) -> str:
    """The keys as a person reads them: Cmd+Shift+T, Page Down (Fn+↓)."""
    written = "+".join(_WRITTEN.get(key, key.capitalize()) for key in keys.split("+"))
    return f"{written} ({_ON_A_MACBOOK[keys]})" if platform == "darwin" and keys in _ON_A_MACBOOK else written


def everywhere(keys: str) -> dict[str, str]:
    return by_system(keys, keys)
