"""A command for one control of the window in front, which is found by the name that was said."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from ..controls import SAID, Control

KIND_OF = {word: kind for kind, words in SAID.items() for word in words}
_SUFFIX = "|".join(("(?<= )" if word.isascii() else "") + re.escape(word) for word in KIND_OF)
KIND = rf"(?: ?(?P<kind>{_SUFFIX}))?"
NAME = r"(?P<name>[^?？]+?)"
# Words that point at something or count, which only the screen can tell.
_NO_NAMES = frozenset({
    "here", "there", "it", "this", "that", "them", "the", "first", "second", "third", "fourth", "fifth", "last", "other", "same",
    "button", "link", "tab", "checkbox", "这里", "那里", "这个", "那个", "它",
})


@dataclass(frozen=True)
class Aimed:
    """``step`` and ``done`` are codes in messages.json, each with the control's name in it."""

    retitles = False
    may_mean_the_answer = False
    action: str
    words: re.Pattern[str]  # with a group ``name``, and ``kind`` where one may be said
    find: Callable[[str, str, str | None], Control | None]  # in the driver's tree, by the name and the kind; None: for the agent
    step: str
    step_zh: str
    done: str
    done_zh: str
    satisfied: Callable[[Control], bool] | None = None
    already: str = ""
    already_zh: str = ""
    unless: Callable[[re.Match[str]], bool] = lambda heard: False  # words that fit and mean something else
    only_browsers: bool = False

    def kind(self, heard: re.Match[str]) -> str | None:
        return heard.groupdict().get("suffix") or KIND_OF.get(heard.groupdict().get("kind") or "")

    def heard(self, sentence: str) -> re.Match[str] | None:
        """The sentence, if it asks for this and names something."""
        found = self.words.fullmatch(sentence)
        return None if found is None or found["name"].strip() in _NO_NAMES or self.unless(found) else found
