"""An app's own question about losing work, "save your changes?" or "replace the file?", is the user's to answer.

openSkydive does not ask before it closes a window or saves over a file in Normal mode: the app asks. So the app's question must
not be answered for the user: unless their words say which, the step that would press Don't save or Replace does not run
in Normal mode, the app's question stays open, and the agent ends by telling the user of it. In Safe mode the user is asked.

It is known by the button as the app shows it now, when its name says what is lost ("Don't save"), or else (Replace,
Discard, Yes, No) by the question beside it in the same read: a form has such buttons of its own. A button pressed at a point, or by a key, is
not known here: the prompt tells the model the same rule (preamble.py). Where Windows itself asks whether to replace a file, its window is known
by how it is built, and every way to answer it counts (replace_question.py).
"""

import ast
import re

from .element_labels import _names, _written_numbers, result_text
from .task_outcome import _BUTTON, _clauses, _presses, _without_entered_text

DISCARD, REPLACE = "discard", "replace"
LEFT = {
    DISCARD: "Not run: the app asks whether to keep unsaved changes, and the user did not say. Leave the app's question open "
             "and end here: tell the user what it asks and that the answer is theirs.",
    REPLACE: "Not run: the app asks whether to replace something that exists, and the user did not say. Leave the app's "
             "question open and end here: tell the user what it asks and that the answer is theirs.",
}

_KEY = r"\s*(?:[(（]&?\w[)）])?\s*"  # the letter Windows shows after a button's name: 不保存(N)
_DISCARDS = re.compile(rf"(?:不保存|不存储|不儲存|不存檔|don['’]?t save|do not save|(?:close|exit|quit) without saving"
                       rf"|discard (?:all )?changes|放弃(?:更改|修改)){_KEY}", re.I)
_DROP = re.compile(rf"(?:discard|放弃){_KEY}", re.I)
_REPLACES = re.compile(rf"(?:替换|取代|覆盖|replace|overwrite){_KEY}", re.I)
_REPLACES_FILES = re.compile(r"(?:替换|取代)目标(?:中的|位置的)?文件|replace the files? in the destination", re.I)
_YES, _NO = re.compile(rf"(?:是|yes){_KEY}", re.I), re.compile(rf"(?:否|no){_KEY}", re.I)
_ALL = re.compile(r"全部替换|replace all", re.I)  # beside Replace in find and replace, which loses nothing
_ASKS_REPLACE = re.compile(r"(?:替换|取代|覆盖|\breplace\b|\boverwrite\b)[^\n|]{0,200}[?？]|already exists|已(?:经)?存在", re.I)
_ASKS_SAVE = re.compile(r"(?:保存|存储|\bsave\b)[^\n|]{0,200}[?？]", re.I)
_ASKS_DROP = re.compile(rf"{_ASKS_SAVE.pattern}|(?:放弃|\bdiscard\b)[^\n|]{{0,200}}[?？]|未保存|\bunsaved\b", re.I)

_NOT = r"(?:不(?:要|用|必|需要)?|别|勿|无需|do not |don['’]?t |never |without )"
_SAVES = re.compile(r"保存|存储|存盘|\bsav(?:e|ing)\b", re.I)
_NOT_SAVES = re.compile(rf"{_NOT}\s*(?:{_SAVES.pattern})", re.I)
_DROPS = re.compile(r"放弃|丢弃|\bdiscard", re.I)
_NOT_DROPS = re.compile(rf"{_NOT}\s*(?:{_DROPS.pattern})", re.I)
_SAYS_REPLACE = re.compile(r"替换|取代|覆盖|\breplac(?:e|ing)\b|\boverwrit(?:e|ing)\b", re.I)
_SAYS_NOT_REPLACE = re.compile(rf"{_NOT}\s*(?:替换|取代|覆盖|replac|overwrit)", re.I)


def said(words: str) -> dict[str, bool]:
    """What the user's words already answer, each with a yes or a no; the last word on it counts. Text to be typed, in
    quotes after such a verb, is no answer."""
    answers: dict[str, bool] = {}
    for clause in _clauses(_without_entered_text(words)):
        if _SAVES.search(clause) or _DROPS.search(clause):
            answers[DISCARD] = bool(_NOT_SAVES.search(clause) or _DROPS.search(clause) and not _NOT_DROPS.search(clause))
        if _SAYS_REPLACE.search(clause):
            answers[REPLACE] = not _SAYS_NOT_REPLACE.search(clause)
    return answers


def _answer(name: str, shown: str) -> str | None:
    """What pressing this button would lose, ``shown`` being what the app shows with it."""
    name = name.strip()
    if _DISCARDS.fullmatch(name) or _DROP.fullmatch(name) and _ASKS_DROP.search(shown):
        return DISCARD
    if _REPLACES_FILES.match(name):
        return REPLACE
    if (_REPLACES.fullmatch(name) and not _ALL.search(shown) or _YES.fullmatch(name)) and _ASKS_REPLACE.search(shown):
        return REPLACE
    if _NO.fullmatch(name) and _ASKS_SAVE.search(shown) and not _ASKS_REPLACE.search(shown):
        return DISCARD
    return None


class AppQuestion:
    """The buttons of the app's question, as the last reads show them, and what the user's words answer it with.

    ``answers`` is None for a task without the user's words (another agent drives it): what they said is not known here,
    and nothing is held back."""

    def __init__(self) -> None:
        self.answers: dict[str, bool] | None = None
        self._buttons: dict[int, str | None] = {}
        self._shown = ""

    def heard(self, words: str) -> None:
        """The words of the task, or of a change to it: the newest answer counts."""
        self.answers = {**(self.answers or {}), **said(words)}

    def undecided(self, answer: str) -> bool:
        """Whether the user's words are known and do not give this answer."""
        return self.answers is not None and not self.answers.get(answer)

    def saw(self, result: object) -> None:
        text = result_text(result)
        if "Tree:" not in text:
            return
        if "Tree: full" in text:
            self._buttons = {}
        self._shown = text
        self._buttons.update({int(number): _answer(name, text) for number, name in _BUTTON.findall(text) if number})

    def not_theirs(self, code: str, stored: list[str]) -> str | None:
        """What the step would answer the app's question with and the user did not say. ``stored``: the code of earlier
        steps that left a name this one uses, which may be such a button's."""
        if self.answers is None:
            return None
        parts = [code, *stored]
        numbers = [number for part in parts for number in _written_numbers(part)]
        names = [name for part in parts for name in _names(part)[0]]
        found = [answer for number in numbers if (answer := self._buttons.get(number))]
        found += [answer for _, name in names if (answer := _answer(name, self._shown))]
        found = [answer for answer in found if not self.answers.get(answer)]
        if not found:
            return None
        try:
            return found[0] if _presses(ast.parse(code)) else None
        except (SyntaxError, ValueError, RecursionError):
            return None
