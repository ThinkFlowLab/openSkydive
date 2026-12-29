"""Which field a step's typing ends in, so that a password or a code is left to the person.

Asked once for every way to type: the field the call names, the one that has the focus, or the one the same step or an
earlier one moved the focus to. What cannot be told counts as unknown, and an unknown field on a page that shows one for
a password or a code is not typed into.
"""

import ast
import json
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import NamedTuple

from .chords import normalize_chord, types_a_character, unreadable_chord
from .code_apps import POINTS, Reading, Site
from .element_labels import apps_read
from .element_numbers import Numbers
from .gate import INPUT_METHODS
from .plan_steps import TooMuch, reported_focus, tree_words
from .read_ahead import ahead
from .runs_commands import TYPES, pastes, role_of
from .undo_log import may_be_secret, speaks_of_a_password

# The fields the keys may go to: an element's number, or the words the code finds it by. None: not known.
Fields = frozenset[int | str] | None
_NOWHERE: Fields = frozenset()  # the site names no element: its keys go where the focus is
_WINDOW = re.compile(r"^Window (\d+)", re.MULTILINE)
_WHOLE = re.compile(r"^Tree: full\b", re.MULTILINE)
# Keys that put no character into a field; another name may, as "numpad1" does.
_NO_CHARACTER = re.compile(r"return|tab|escape|delete|backspace|forward_?delete|insert|home|end|(?:page|pg)_?(?:up|down|dn)|"
                           r"(?:arrow_?)?(?:up|down|left|right)(?:_?arrow)?|f\d{1,2}|caps_?lock|menu")
# What an element that takes typing is called: a click on it leaves the focus there. One on anything else may open a page
# or a form that puts the focus in a field of its own.
_FIELD = ("text field", "textfield", "text area", "text box", "textbox", "text entry", "entry", "edit", "search field",
          "secure text field", "password text", "combo box", "document", "文本栏", "文本框", "安全文本栏", "文本区域",
          "文本输入区", "搜索栏", "编辑")

_ONE_FIELD = tuple(role for role in _FIELD if role != "document")  # a click in a document may land on a button in it
_INTO = frozenset({"click", "double_click"})
_LOOKING = frozenset({"focus", "scroll", "reopen", "release"})
_NOT_READ = frozenset({"close", "close_window", "getattr"})
_CLEARS = frozenset(normalize_chord(key) for key in (
    "ctrl+a", "cmd+a", "backspace", "delete", "home", "end", "shift+home", "shift+end"))
_LINES = ("text area", "文本区域", "文本输入区")  # where Enter begins a line


class Typed(Enum):
    SECRET = "secret"  # into a field for a password or a code
    UNKNOWN = "unknown"  # maybe into one


@dataclass(frozen=True)
class _Page:
    """What is known of one app: where its focus is, and which of its windows show a field for a password or a code."""

    focus: Fields = None
    secret: frozenset[str] = frozenset()


def shows_a_secret(tree: str) -> bool:
    """Whether a tree shows a field for a password or a code, by the driver's mark or by its name."""
    if not speaks_of_a_password(tree):
        return False
    try:
        return any(may_be_secret([words]) for words in tree_words(tree).values() if words)
    except TooMuch:
        return True


class _Read(NamedTuple):
    focus: int | None
    shown: bool  # a field for a password or a code
    windows: frozenset[str]
    apps: frozenset[str]
    full: bool


@ahead
def _read(text: str) -> _Read:
    windows = frozenset(_WINDOW.findall(text)) or frozenset({""})
    return _Read(reported_focus(text), shows_a_secret(text), windows, apps_read(text), _WHOLE.search(text) is not None)


class SecretFields:
    def __init__(self, words: Callable[[int], Sequence[str]]) -> None:
        self._words = words
        self._pages: dict[str, _Page] = {}  # by the app's name; "": read without one
        self._read_for: set[str] = set()  # the apps read because of ``unread``: the driver may show one under another name

    @property
    def apps(self) -> frozenset[str]:
        """Every app that was read."""
        return frozenset(self._pages) - {""}

    def saw(self, text: str) -> None:
        """A read tells of its own app only. One of a part, or of what changed, takes back no field that was known; but
        where it shows one for a password or a code, that one may have taken the focus, unless it says where that is."""
        focus, shown, windows, apps, full = _read(text)
        if not shown and "Tree:" not in text:
            return
        if apps:
            self._pages.pop("", None)
        for app in apps or list(self._pages) or [""]:
            page = self._pages.get(app)
            alone = len(apps) == 1 or not apps and page is None
            whole = alone and full
            page = page or _Page()
            if focus is not None and len(apps) <= 1:
                at: Fields = frozenset({focus})
            elif whole or len(apps) > 1 or shown and self._judge(page.focus, True) is not Typed.SECRET:
                at = None
            else:
                at = page.focus
            kept = page.secret - windows - {""} if whole else page.secret
            self._pages[app] = _Page(at, kept | windows if shown else kept)

    def typed(self, reading: Reading, apps: set[str] | None, numbers: Numbers) -> Typed | None:
        """Whether this step types into a field that is the person's to fill in."""
        found = None
        for app in self._pages_of(apps) or [""]:
            page = self._pages.get(app, _Page())
            for fields in self._walk(reading, numbers, page.focus)[0]:
                match self._judge(fields, bool(page.secret)):
                    case Typed.SECRET:
                        return Typed.SECRET
                    case Typed.UNKNOWN:
                        found = Typed.UNKNOWN
        return found

    def unread(self, reading: Reading, apps: set[str] | None, numbers: Numbers) -> list[str]:
        """The apps to read before ``typed`` can tell: none of their windows was, and the step types into a field there that
        it does not name by a number whose words are known."""
        new = sorted((apps or set()) - self._pages.keys() - self._read_for)
        if not new or all(fields and all(isinstance(each, int) and self._words(each) for each in fields)
                          for fields in self._walk(reading, numbers, None)[0]):
            return []
        return new

    def only_fields(self, reading: Reading | None, numbers: Numbers) -> bool:
        """Whether all that this step sends goes into text fields that were read, and submits nothing: it clicks into one,
        clears it or types a text without Enter or Tab. Moving the focus or the page counts as nothing sent."""
        named = {method for method in (*INPUT_METHODS, "getattr") if reading and re.search(rf"\b{method}\b", reading.code)}
        if reading is None or named & _NOT_READ:
            return False
        if not reading.sites:  # one that only moves the focus or the page; or something kept, which is not told
            return bool(named) and named <= _LOOKING
        return all(site.method in _LOOKING or self._into_a_field(site, _named(site, numbers)) for site in reading.sites)

    def _into_a_field(self, site: Site, fields: Fields) -> bool:
        if site.shared or not fields or not all(
                isinstance(each, int) and (words := self._words(each)) and all(role_of(every, _ONE_FIELD) for every in words)
                for each in fields):
            return False
        if site.method == "press_key":
            return _key(site) is not None and normalize_chord(site.text or "") in _CLEARS
        return site.method in _INTO or site.method == "type_text" and site.text is not None and site.text.isprintable()

    def read_for(self, app: str) -> None:
        self._read_for.add(app)

    def ran(self, reading: Reading, apps: set[str] | None, numbers: Numbers) -> None:
        """This step runs now: the focus is where it leaves it."""
        pages = self._pages_of(apps) or [""]
        for app in pages:
            page = self._pages.get(app, _Page())
            after = self._walk(reading, numbers, page.focus)[1]
            self._pages[app] = _Page(after if len(pages) == 1 else _either(page.focus, after), page.secret)

    def _pages_of(self, apps: set[str] | None) -> list[str]:
        """The apps a step may type into: all that were read when one it names was not read by that name."""
        if apps and all(app in self._pages for app in apps):
            return sorted(apps)
        return list(self._pages)

    def _judge(self, fields: Fields, secret_shown: bool) -> Typed | None:
        if fields is None:
            return Typed.UNKNOWN if secret_shown else None
        secret, unread = 0, False
        for each in fields:
            words = [each] if isinstance(each, str) else self._words(each)
            if words and may_be_secret(words):
                secret += 1
            elif not words or isinstance(each, str):  # found by its words: which one is not told
                unread = True
        if secret:
            return Typed.SECRET if secret == len(fields) else Typed.UNKNOWN
        return Typed.UNKNOWN if unread and secret_shown else None

    def _walk(self, reading: Reading, numbers: Numbers, focus: Fields) -> tuple[list[Fields], Fields]:
        """The fields that each typing of a step may go to, and where the step leaves the focus."""
        named = [_named(site, numbers) for site in reading.sites]
        if reading.refocuses or not reading.ordered:
            # Something moves the focus where the sites do not tell: ``element(4).focus()``, a loop, a function.
            told = frozenset().union(*(each or () for each in named))
            others = numbers.possible - told
            anywhere = focus if numbers.known and (others or not reading.refocuses) else None
            anywhere = _either(anywhere, others)
            if not reading.ordered:
                for site, fields in zip(reading.sites, named):
                    anywhere = _either(anywhere, self._after(site, fields, anywhere))
            focus = anywhere
        typed: list[Fields] = []
        for site, fields in zip(reading.sites, named):
            if _types(site):
                into = focus if fields == _NOWHERE else fields
                typed.append(into)
                if self._goes_on(site, into):
                    typed.append(None)
            after = self._after(site, fields, focus)
            focus = after if reading.ordered and not site.path else _either(focus, after)
        return typed, focus

    def _goes_on(self, site: Site, into: Fields) -> bool:
        """Whether part of what is typed may go to another field: a Tab, or Enter, comes before it, or may: text that
        cannot be read from the code may hold one."""
        if site.text is None and site.method in TYPES and site.method != "press_key":
            return True
        told = (site.text or "").rstrip("\t\n\r") if site.method in TYPES else ""
        if "\t" in told:
            return True
        several = bool(into) and all(isinstance(field, int) and any(role_of(words, _LINES) for words in self._words(field))
                                     for field in into)
        return not several and ("\n" in told or "\r" in told)

    def _after(self, site: Site, fields: Fields, focus: Fields) -> Fields:
        if site.method == "press_key" and (_key(site) is None or not _types(site)):
            return None  # Tab, or a key that may open or close something
        if site.method not in TYPES | POINTS:
            return focus
        if site.method in TYPES and (site.text is None or any(end in site.text for end in "\n\t")):
            return None  # an Enter or a Tab among what is typed, or text that may hold one
        if fields == _NOWHERE:
            return focus if site.method in TYPES else None
        return fields if fields is None or all(map(self._takes_typing, fields)) else None

    def _takes_typing(self, field: int | str) -> bool:
        """Whether typing stays in this element once it is clicked. One whose words nobody saw is judged as unread."""
        return isinstance(field, str) or all(role_of(words, _FIELD) for words in self._words(field))


def _named(site: Site, numbers: Numbers) -> Fields:
    """The elements this site acts on."""
    if isinstance(site.element, int):
        return frozenset({site.element})
    found: set[int | str] = set()
    for ref in _refs(site):
        if ref.isdecimal():
            found.add(int(ref))
        elif ref[:1] in "'\"":
            found.add(ref[1:-1])
        elif numbers.known and numbers.possible:
            found |= numbers.possible
        else:
            return None
    if not found and not numbers.known:
        return None  # an element may be behind a name this step does not explain
    return frozenset(found)


def _refs(site: Site) -> Iterator[str]:
    return (str(getattr(each, "ref", "")) for each in site.elements)


def _types(site: Site) -> bool:
    if site.method != "press_key":
        return site.method in TYPES
    key = _key(site)
    return key is None or types_a_character(key) or pastes(key)


def _key(site: Site) -> str | None:
    """The key that is pressed. None: this cannot tell, and it may be a character."""
    if not site.quoted or not site.text or unreadable_chord(site.text):
        return None
    name = normalize_chord(site.text).removeprefix("shift+")
    told = "+" in name or len(name) == 1 or _NO_CHARACTER.fullmatch(name) is not None
    return site.text if told else None


def _either(a: Fields, b: Fields) -> Fields:
    return None if a is None or b is None else a | b


HIDDEN = "[hidden]"
_KEY = re.compile(r"(?:shift\+)?(?:(?:kp|numpad|num)_?)?(\S)", re.I)


class TypedSecrets:
    """The texts typed where a password may have gone, in memory only and for one task: kept out of what is shown, logged
    or sent to a model beside the work."""

    def __init__(self) -> None:
        self._texts: set[str] = set()
        self._run = ""  # typed key by key, in one field so far
        self._next: tuple[set[str], str] | None = None  # of the step being decided on
        self._shape: re.Pattern[str] | None = None

    def expect(self, reading: Reading, kept: Sequence[str] = ()) -> None:
        """The step decided on now may type a password. Until it runs, only its own title and question are without it."""
        texts, run = set(), self._run
        for site in reading.sites:
            if site.method not in TYPES:
                continue
            if site.text is None:  # not told by the code: any text in it may be the one
                texts |= _written([reading.code, *kept])
            elif site.method == "press_key":
                if key := " " if site.text.lower() == "space" else (found := _KEY.fullmatch(site.text)) and found[1]:
                    run += key
                elif site.text.lower() in ("tab", "return", "enter"):
                    texts, run = texts | {run}, ""
            else:
                texts.add(site.text)
                first, *more = re.split(r"[\t\r\n]", site.text)
                run += first
                for part in more:
                    texts, run = texts | {run, part}, part
        self._next = texts, run
        self._shape = _any_of(self._texts | texts | {run})

    def went(self, sends: bool) -> None:
        """The step decided on last runs now; ``sends``: it sends input."""
        if self._next is not None:
            texts, self._run = self._next
            self._texts |= texts | {self._run}
        elif sends:
            self._run = ""
        self._next = None

    def drop(self) -> None:
        """Another step is decided on: what the last one would have typed was not typed."""
        if self._next is not None:
            self._next, self._shape = None, _any_of(self._texts)

    def clear(self) -> None:
        self.__init__()

    def hide(self, text: str) -> str:
        """``text`` without them; the same object where it has none."""
        if self._shape is None or not self._shape.search(text):
            return text
        return self._shape.sub(HIDDEN, text)


def _any_of(texts: set[str]) -> re.Pattern[str] | None:
    """Matches them, the longest first. A text of three characters or fewer counts only where it stands by itself, and not
    as the number of an element."""
    parts = []
    for text in sorted({form for text in texts for form in (text, text.strip()) if form.strip()}, key=len, reverse=True):
        for form in dict.fromkeys((text, repr(text)[1:-1], json.dumps(text)[1:-1])):  # as code has it
            parts.append(re.escape(form) if len(text) > 3 else rf"(?<!element\()(?<!\w){re.escape(form)}(?!\w)")
    return re.compile("|".join(parts)) if parts else None


def _written(codes: Sequence[str]) -> set[str]:
    """The texts written in this code, but for those that name an app or a window."""
    found: set[str] = set()
    for code in codes:
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            continue
        names = {id(given) for call in ast.walk(tree) if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                 and call.func.attr not in TYPES for given in [*call.args, *(one.value for one in call.keywords)]}
        found |= {node.value for node in ast.walk(tree)
                  if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in names}
    return found
