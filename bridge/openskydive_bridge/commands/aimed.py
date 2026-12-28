import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from ..controls import SAID, Control
from ..messages import Message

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
class Aimed:

    retitles = False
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
    known_names: bool = False  # it finds the control by names of openSkydive's own, which say what a press does
    harmless: Callable[[str, str], bool] = lambda label, name: False  # whether what the app writes on it says enough, so that no model is asked what it may do
    answers: bool = False  # a question: what was found is the answer, in every mode
    systems: frozenset[str] = frozenset({"darwin", "win32", "linux"})
    looks: tuple[Callable[[str, str, int], str | None], ...] = ()  # the code of further looks, each from what was seen, the app and the window
    read_here: Callable[[int], str] | None = None  # what the bridge itself reads of the window, beside the driver
    press: Callable[[Control, str, int, tuple[str, str, str]], str] | None = None  # the code, where one click on an element is not enough
    can_lose: Callable[[str], bool] = lambda label: False  # whether what the app writes on it asks first
    on: Mapping[str, "Aimed"] = field(default_factory=dict)  # the same command where a system does it another way
    option: str = ""  # the driver's, for a click that is no plain one

    @property
    def may_mean_the_answer(self) -> bool:
        """Right after the model's turn, the question can be about what the model told."""
        return self.answers

    def titled(self, heard: re.Match[str], zh: bool) -> Message:
        title = Message(f"step.{self.step}", name=heard["name"])
        return title.worded(self.step_zh.format(name=heard["name"])) if zh else title

    def look(self, app: str, window: str) -> list[str]:
        """Code that reads the window this command is for."""
        return [f"{app}.read(view='tree', window={window}, full=True)"]

    def heard_from(self, printed: str) -> str:
        """What the code of ``look`` printed, as this command reads it."""
        return printed

    def locate(self, tree: str, heard: re.Match[str]) -> Control | None:
        article = heard.groupdict().get("article") or ""
        return self.find(tree, heard["name"], self.kind(heard), article + heard["name"])

    def kind(self, heard: re.Match[str]) -> str | None:
        return heard.groupdict().get("suffix") or KIND_OF.get(heard.groupdict().get("kind") or "")

    def heard(self, sentence: str) -> re.Match[str] | None:
        found = self.words.fullmatch(sentence)
        return None if found is None or found["name"].strip() in _NO_NAMES or self.unless(found) else found
