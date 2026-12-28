import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ..controls import SAID, Control

KIND_OF = {word: kind for kind, words in SAID.items() for word in words}
_SUFFIX = "|".join(("(?<= )" if word.isascii() else "") + re.escape(word) for word in KIND_OF)
ARTICLE = r"(?P<article>the )?"
KIND = rf"(?: ?(?P<kind>{_SUFFIX}))?"
NAME = r"(?P<name>[^?？]+?)"
# Words that point at something or count, which only the screen can tell.
_NO_NAMES = frozenset({
    "here", "there", "it", "this", "that", "them", "the", "first", "second", "third", "fourth", "fifth", "last", "other", "same",
    "button", "link", "tab", "checkbox", "这里", "那里", "这个", "那个", "它",
})


@dataclass(frozen=True)
class Native:

    action: str
    proves: bool  # the element then tells whether the action worked


@dataclass(frozen=True)
class Aimed:

    retitles = False
    may_mean_the_answer = False
    action: str
    words: re.Pattern[str]  # with a group ``name``, and ``kind`` where one may be said
    find: Callable[[str, str, str | None, str], Control | None]
    step: str
    step_zh: str
    done: str
    done_zh: str
    satisfied: Callable[[Control], bool] | None = None
    already: str = ""
    already_zh: str = ""
    unless: Callable[[re.Match[str]], bool] = lambda heard: False  # words that fit and mean something else
    only_browsers: bool = False
    native: Mapping[str, Native] | None = None  # by system, the element's own action, for a command that clicks nothing
    not_seen: str = "notSeen"
    not_seen_zh: str = "已按下“{name}”，但 openSkydive 没能看到它发生变化。"
    changed: str = "controlChanged"
    unsure: str = "pressUnsure"

    def locate(self, tree: str, heard: re.Match[str]) -> Control | None:
        article = heard.groupdict().get("article") or ""
        return self.find(tree, heard["name"], self.kind(heard), article + heard["name"])

    def kind(self, heard: re.Match[str]) -> str | None:
        return heard.groupdict().get("suffix") or KIND_OF.get(heard.groupdict().get("kind") or "")

    def heard(self, sentence: str) -> re.Match[str] | None:
        found = self.words.fullmatch(sentence)
        return None if found is None or found["name"].strip() in _NO_NAMES or self.unless(found) else found
