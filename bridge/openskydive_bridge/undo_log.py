"""What the last request typed over, kept in memory so that it can be put back.

Every typing call of an agent goes through ``RealAgent._limited_call``: a step of run_plan, an action of a live model and
the model's own code. There the fields that the code names by number are read just before the call and just after it
(undo_recording.py), and what they said is kept here. For what is not kept there is the reason, without the text.

Kept is only what can be put back whole: no text, or one line that a typing step may write again. A field is read only if
the run was just shown such a text on it, so a longer text, and one that may be a password, is not read at all.
"""

import ast
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Mapping, Sequence

from .app_bindings import resolve
from .element_labels import MAX_LABEL, identity, own_words
from .gate import _PASSWORD_ELSEWHERE, _PASSWORD_HINDI, input_taken, takes_over_input
from .plan_steps import _SECRET, MAX_TYPE_CHARS, app_handle, type_length
from .quoted_text import unquoted
from .typed_text import as_typed

MAX_FIELDS = 50  # of each kind of entry, for one request
MAX_READ = 4096  # characters of a field that are read; a longer text is not kept
KEEP_S = 600.0  # seconds that the texts stay after their request ended

_PASSWORD_NAME = re.compile(
    r"pass(?:word|wd|code|phrase)|(?<![a-z])(?:pass|pwd|pin|cvv|cvc|otp)(?![a-z])"
    r"|(?:security|verification|authentication|confirmation|sms|one[- ]time) code|(?<![a-z0-9])2fa(?![a-z])"
    r"|验证码|驗證碼|安全码|安全碼|校验码|校驗碼|确认码|確認碼|动态码|動態碼|口令", re.IGNORECASE)
# A control for longer, maybe formatted text, whose formatting typing would not bring back.
_AREA = re.compile(r"(?:text (?:entry )?area|document|文本区域?|文本输入区|文稿)(?!\w)", re.IGNORECASE)
_NOT_TYPED = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")  # what the driver's type_text refuses (protocol/validation.py)
# A field's text as the driver writes it on the field's line; one with line breaks may follow on lines of its own.
_SHOWN = re.compile(r'\bValue: (?:("(?:[^"\\]|\\.)*")|([^"].*?))(?=, [A-Z][A-Za-z ]*: |$)')
_CUT_TEXT = re.compile(r'\bValue: "(?:[^"\\]|\\.)*\\?$')  # one whose line was cut at MAX_LABEL: a text is no name of a field
# The two notes that the driver writes of a field under a tree (its content/readable.rs), neither with the field's text.
_NOTE = re.compile(r'[^,:]+: (?:Selected text: ""$|Secondary Actions: )')
_WINDOW = re.compile(r'^Window \S+: ("(?:[^"\\]|\\.)*")', re.MULTILINE)


class Why(StrEnum):
    """Why the old text of a field was not kept."""

    PASSWORD = "password"
    UNREAD = "unread"
    TOO_LONG = "too_long"
    CUT = "cut"
    APP_UNKNOWN = "app_unknown"


@dataclass(frozen=True)
class Field:
    app: str
    identities: tuple[str, ...]  # its role and name, as each read showed them (element_labels.identity)
    window: str | None
    before: str
    after: str
    key: tuple[int, int]  # the driver session and the element's number in it


@dataclass(frozen=True)
class NotKept:
    identity: str
    why: Why


class UndoLog:
    """The typing of one request. The session keeps one, and lets go of it when another request begins."""

    def __init__(self) -> None:
        self.fields: list[Field] = []
        self.not_kept: list[NotKept] = []
        self.others: list[str] = []  # titles of calls that sent other input
        self.stopped = False  # a read failed or was slow: no more are made for this request
        self.dropped = False  # there was more than fits
        self.unfound: frozenset[tuple[int, int]] = frozenset()  # the keys of fields that the last undo did not find
        self.undone = False  # an undo ran to its end: ``fields`` are those that it could not put back

    def add(self, field: Field) -> None:
        """Keep a field. Typed into again with nothing in between, it keeps the text from before the first time."""
        last = next((kept for kept in reversed(self.fields) if kept.key == field.key), None)
        if last is not None and last.after == field.before:
            self.fields.remove(last)
            field = Field(field.app, field.identities, field.window, last.before, field.after, field.key)
        if field.before != field.after:
            self._keep(self.fields, field)

    def leave_out(self, name: str, why: Why) -> None:
        self._keep(self.not_kept, NotKept(name, why))

    def did_more(self, title: str) -> None:
        self._keep(self.others, title)

    @property
    def typed(self) -> bool:
        """Whether the request typed into a field, also one whose text was not kept."""
        return bool(self.fields or self.not_kept or self.undone)

    @property
    def spent(self) -> bool:
        """Whether an undo ran and left nothing but fields that are gone, as when their window was closed."""
        return self.undone and not self.not_kept and all(field.key in self.unfound for field in self.fields)

    def answered(self) -> None:
        """An undo told about everything here. Only a field that it could not put back is tried again."""
        self.not_kept, self.others, self.dropped, self.undone = [], [], False, True

    def _keep(self, entries: list, entry: object) -> None:
        if len(entries) < MAX_FIELDS:
            entries.append(entry)
        else:
            self.dropped = True


def typed_fields(code: str, names: Mapping[str, object]) -> tuple[list[tuple[int | str, int]], bool]:
    """The fields of one app this code types a written text into, as (app, number), and whether it sends other input."""
    code = as_typed(code)
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):  # as element_numbers
        return [], True
    if takes_over_input(code):  # its keys go to the app in front, which was looked at just before: no read in between
        return [], True
    apps: dict[int, set] = {}
    for element in resolve(code, dict(names)).elements:
        apps.setdefault(element.number, set()).add((element.app, element.options))
    typed = [(app, number) for number in map(_typed_into, ast.walk(tree)) if number is not None
             for app, options in apps.get(number, ()) if not options]
    if len({app for app, _ in typed}) > 1:
        return [], True
    return list(dict.fromkeys(typed)), len(list(input_taken(tree))) > len(typed)


def _typed_into(node: ast.AST) -> int | None:
    match node:
        case ast.Call(
            func=ast.Attribute(attr="type_text", value=ast.Call(
                func=ast.Attribute(attr="element"), args=[ast.Constant(value=int(number))])),
            args=[ast.Constant(value=str())],
        ):
            return number
    return None


def read_code(app: int | str, numbers: tuple[int, ...], word: str) -> str:
    """One read of these fields' whole texts. ``repr`` keeps each answer on a line of its own, whatever the text is. The
    driver also prints each text as it is: only the ``word`` before an answer, new for each read, tells it from a page's
    text. It keeps the names of a call for the next one, the model's among them: this uses one of its own and deletes it."""
    return (f"for osd_field in {numbers!r}:\n"
            "    try:\n"
            f'        print("{word}", osd_field, (lambda page: repr(page.text) if page.next is None else "LONG")(\n'
            f"            {app_handle(app)}.element(osd_field).read_text(length={MAX_READ})))\n"
            "    except Exception:\n"
            f'        print("{word}", osd_field, "UNREAD")\n'
            "del osd_field")


def texts(answer: str, word: str) -> dict[int, str | None]:
    """Each field's text in the answer to ``read_code``; None where it was too long or could not be read."""
    return {int(line[1]): unquoted(line[2]) for line in re.finditer(rf"^{word} (\d+) (.*)$", answer, re.MULTILINE)}


def why_not_read(words: Sequence[str]) -> Why | None:
    """Why a field is left alone, by the lines the run was shown of it: None when each shows a text that can be put back."""
    if may_be_secret(words):
        return Why.PASSWORD
    lines = own_lines(words)
    shown = [_shown_text(line) for line in lines]
    if not lines or None in shown:
        return Why.UNREAD
    return next(filter(None, (whole_or_why(identity(lines[0]), text, "") for text in shown)), None)


def own_lines(words: Sequence[str]) -> list[str]:
    """The lines that show the field itself, without what the driver notes of an element under the tree, by its role alone."""
    return [line for line in words if not _NOTE.match(line)]


def _shown_text(line: str) -> str | None:
    """The field's whole text, or None when its line does not show all of it. A line kept of a run ends at MAX_LABEL."""
    found = _SHOWN.search(own_words(line))
    if found is None or (found[1] is None and len(line) >= MAX_LABEL):
        return None
    return found[2] if found[1] is None else json.loads(found[1])


def may_be_secret(words: Sequence[str]) -> bool:
    """Whether a field may hold a password, by the driver's mark or by its name. One nothing is known of may."""
    return not words or any(_SECRET.search(each) or _names_a_password(_CUT_TEXT.sub("", _SHOWN.sub("", each))) for each in words)


def speaks_of_a_password(text: str) -> bool:
    """Whether a password is marked or named anywhere in a text: without one, no field in it needs a closer look."""
    return bool(_SECRET.search(text)) or _names_a_password(text)


def _names_a_password(name: str) -> bool:
    return any(pattern.search(name) for pattern in (_PASSWORD_NAME, _PASSWORD_ELSEWHERE, _PASSWORD_HINDI))


def whole_or_why(name: str, before: str | None, after: str | None) -> Why | None:
    """None when typing ``before`` again puts the field back as it was, else why it is not kept."""
    if before is None or after is None:
        return Why.UNREAD
    formatted = before != "" and _AREA.match(name) is not None
    if formatted or type_length(before) > MAX_TYPE_CHARS or _NOT_TYPED.search(before):
        return Why.TOO_LONG
    return None


def window_title(result: str) -> str | None:
    """The title of the window a call's result shows; None unless it names exactly one."""
    titles = set(_WINDOW.findall(result))
    return json.loads(titles.pop()) if len(titles) == 1 else None
