"""Whether a spoken sentence names an app or a window of this computer.

The ear hears the words and sees no window. "把记事本里叫苹果的那个窗口关掉" it may call vague (``needs_which``), which
only this computer can tell. So before such a sentence is asked about, the apps that run, and up to two window titles of
each (all that the driver's list of apps has), are compared with the user's own words. Here, in this process: no title,
name or word goes to a model or into a log of openSkydive's own. A name that only the ear gave counts for nothing.

It tells which app or window is meant, not which photo or mail in it. So only a sentence that is about the app or window
itself is looked up (``target``): one that closes, opens or switches to it.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from typing import NamedTuple

from .app_switch import switch_name
from .close_app import _KIND_OF, _NO_APP, asked, one_line, plain
from .first_look import OWN_APP, _names, named_apps, running_apps
from .open_first import is_place, open_or_why, running_named, split_listing, typed, with_closed
from .restart import OPENING_LIST, _in_function

TITLE = "List the apps and windows"
_TITLES_MARK = "--- window titles"
_PRINT_TITLES = (f"\nprint({_TITLES_MARK!r})\n"
           "for a in apps:\n"
           "    for title in a.window_titles or ():\n"
           "        print(repr((a.display_name, title)))")
# "苹果.txt - 记事本", "Budget — Excel": the parts of a title, one of which is the document's name.
_PARTS = re.compile(r"\s+[-–—|]\s+")
_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,5}$")


def ear_names(given: object) -> tuple[str, ...]:
    """The names in a field of the ear's: "Notepad / 记事本"."""
    return tuple(name for part in str(given or "")[:80].split("/") if (name := part.strip()))


def code(opens: str = "") -> str:
    """Reads names and titles, and does nothing to any app. ``opens``: an app to look for among the closed ones too."""
    return _in_function((with_closed(OPENING_LIST, opens) if opens else OPENING_LIST) + _PRINT_TITLES)


def in_words(words: str, name: str) -> bool:
    return _names(one_line(words), name, any_case=True)


class Target(NamedTuple):
    """What a sentence closes, opens or switches to."""

    words: str  # where the name must be; "" when only ``given`` can be it
    given: tuple[str, ...] = ()  # the ear's names for it, which count only where the user's words have them
    whole: bool = False  # ``words`` must be the name and nothing more: "照片里那张图" is no app
    opens: str = ""  # an app that may not run yet
    place: bool = False  # a folder or settings page that open_first.py knows


def target(heard: str, ear: Mapping) -> Target | None:
    """The app or window that the whole sentence is about, by what the ear says it orders (``only_close``, ``only_open``)
    or by the commands that the bridge knows already. None for any other sentence, one about something in an app
    included: which one it means no list of windows can tell."""
    words = one_line(heard).rstrip(" .。!")
    if ear.get("only_close") is True and asked(words):
        return Target(words, ear_names(ear.get("close_app")))
    opening = typed(words)
    if opening is not None and is_place(opening.app):
        return Target("", place=True)
    if name := opening.app if opening is not None else switch_name(words):
        name = re.sub(r"^(?:the|my)\s+", "", name, flags=re.IGNORECASE)
        bare = _KIND_OF.sub("", name)
        if plain(name) in _NO_APP or plain(bare) in _NO_APP:
            return None
        # "苹果那个窗口" says itself that it is a window.
        return Target(bare, whole=bare == name, opens=bare if opening is not None else "")
    if ear.get("only_open") is True and (given := ear_names(ear.get("open_app"))):
        return Target("", given, opens=given[0])
    return None


def _titles(printed: str) -> set[str]:
    """The names of the windows: each part of a title, with and without the file's extension."""
    names = set()
    for line in printed.splitlines():
        try:
            app, title = ast.literal_eval(line)
        except (ValueError, SyntaxError, TypeError):
            continue
        if str(app).strip().lower().startswith(OWN_APP):
            continue
        for part in _PARTS.split(one_line(str(title).strip("*● "))):
            # "It" or "我" as a title is a word of any sentence.
            names |= {n for n in (part, _EXTENSION.sub("", part)) if len(plain(n)) >= (3 if n.isascii() else 2)}
    return names


def named(heard: str, meant: Target, result: Mapping) -> bool:
    """Whether what ``code`` printed has the app or window that the user's words name. False when the call failed."""
    if result.get("isError"):
        return False
    text = "\n".join(str(block.get("text") or "") for block in result.get("content") or () if isinstance(block, Mapping))
    listing, _, titles = text.partition(f"\n{_TITLES_MARK}\n")
    heard = one_line(heard)
    shown, closed = split_listing(listing)
    running = running_apps(shown)
    if any(running_named(n, heard, running, closed) for n in meant.given) or (
            meant.opens and open_or_why(meant.opens, heard, running, closed)[0]):
        return True
    if not meant.words:
        return False
    if running_named(meant.words, heard, running, closed):
        return True
    if meant.whole:
        return plain(meant.words) in map(plain, _titles(titles))
    return bool(named_apps(running, meant.words)) or any(in_words(meant.words, name) for name in _titles(titles))
