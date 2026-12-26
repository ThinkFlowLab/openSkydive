"""What the app showed on the elements a step acts on, for the gate to read besides the step's title.

The gate asks before a step whose title names something hard to take back. The title is the model's
words, in whatever language it chose: on the desktop (12-16) a Spanish form task's submit step was
titled "Envía el formulario" and ran unasked. The button it clicked said so in the app's own words.
So the Authorizer keeps, from every tree a run's calls and run_plan's own reads brought back, each
element's words, and hands the gate those of the elements a step's code names (``.element(5)``).

The tree is read as the driver writes it (tree_lines.py finds the elements on a line): a line may start with "+" or "~" (what
changed since the last read: "~\t\t105 [x] 切换按钮 (collapsed) Banana, ...", desktop 12-16), with a
heading ("Region: 8 HTML 内容 ...", or "Elements [button]: 5 Enviar | 6 Limpiar", whose role goes with each
element on it), and several elements on one line after " | ". Three or more like siblings the driver groups
under a heading on a line of its own, "Elements [button]:", and writes each member on a following line one
tab deeper, without its role (line_layout.rs group_leaf_headers; render/geometric.rs, an inline block, puts
them on one line joined by " | "): every line deeper than such a heading, up to the next line that is not,
takes the heading's role, and is kept as written too.

Erring towards asking: element numbers are the app's, and a run may read several apps; every label a
number had counts (the latest PER_ELEMENT), so a number some text on screen also shows does not hide a
button's label. A label the gate asks about (risky_element) is kept apart and is not pushed out by later
ordinary labels, nor by the oldest numbers being let go: up to RISKY_PER_ELEMENT of them a number, for up to
MAX_RISKY numbers, twice MAX_ELEMENTS, ordered like the ordinary ones by when the number was last seen, with
or without a risky label; one is enough for the gate to ask. So a number the ordinary table still holds keeps
its risky label (at most MAX_ELEMENTS - 1 numbers were seen since), and one it let go may still keep it. The
verdict on each label is remembered (up to MAX_VERDICTS labels), since a tree repeats its labels. Each line of a tree is
read once, for the labels and for the items of menus alike, and let go before the next one (``_Line``): a short line can name
thousands of elements. The table is built in one pass over them and holds at most MAX_ELEMENTS ordinary numbers, each label cut to MAX_LABEL characters: it runs on the event loop, which
must stay free to pause or stop. Nothing here makes a step run that would otherwise be asked about.

A step may name an element by its text too (``.element("Confirm")``, or a path of roles and names): the gate is handed
the name as a button's (or as the role the code gives) and the labels that elements of that name had in the trees.
"""

import ast
import re
from collections import Counter, OrderedDict
from collections.abc import Iterable, Iterator
from functools import lru_cache
from itertools import chain
from typing import Any

from .gate import _role_and_name, risky_element
from .tree_lines import HEADING, LEAD, Columns, Element, columns_of, elements_on, shared_roles, starts_with_number

_ELEMENT = re.compile(r"\.element\(\s*(\d+)\s*\)")
MAX_TEXT = 2_000_000  # a result larger than this is not read for labels
MAX_LABEL = 200
MAX_NAME = 256  # the driver takes no longer name or role in a call of element
MAX_ELEMENTS = 5_000
PER_ELEMENT = 4
MAX_RISKY = 2 * MAX_ELEMENTS
MAX_VERDICTS = 20_000
MADE_OF = 5  # how many variables a text may be put together through, one from another
RISKY_PER_ELEMENT = 2
_MARK = re.compile(LEAD)
MAX_TITLE = 2_000
_CONTROL = re.compile(r"^(?:\[[^\]]*\] )?(?:button|按钮|tick box|check ?box|radio button|link|tab|menu item|switch|toggle) "
                      r"(?:\([^)\n]*\) )*\"?([^,|(\n\"]+)", re.I)
_NOTE = re.compile(r" \((?:“|may submit\))")
_PRESSES = re.compile(r"^(?:(?:点击|单击|双击|按下|点一下|选择|确认)\s*|(?:double[- ])?(?:click|tap|press):?(?: on)? (?:the )?(?:button )?)", re.I)
_FIRST_WORD = re.compile(r"^(?!(?:don['’]?t|do|not|never|without)\b)\S+ (?:button )?", re.I)
_BUTTON_AFTER = re.compile(r"按钮\W*$")
_ALWAYS_BUTTONS = frozenset("save submit send overwrite replace 保存 另存为 存储 提交 发送 覆盖 替换 取代".split())
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
_HEADING = re.compile(rf"^{HEADING}(?=\d+ )")
_HEADING_ALONE = re.compile(r"^[A-Za-z][A-Za-z ]*(?: \[([^\]\n]*)\])?:\s*$")
# The driver's headings of a read's parts, at a line's start (computer-use 8f79c0b, presentation/headers.py): a menu
# or popup that belongs to a window ("Menu for window=0: ..."), and the other parts that end one.
_HOSTED_MENU = re.compile(r"^(?:Menu|Popup) for window=\d+:")
_PART = re.compile(r"^(?:Window \d+[:,; ]|(?:Menu|Popup|Content) (?:for window=\d+|source \d+):|Application content source "
                   r"|Interface source |Application content$|App: )")
# A read's header starts it (headers.interface_header): one result may hold several reads.
_HEADER_START = re.compile(r"^(?:App: |Window \d+[^\n]*, App: )")
_MENU_ITEM = re.compile(r"(?:^|\s)menu item\b")  # the role the driver gives an item of a menu (semantics.py)
# A member the header only lists (headers.interface_header: not in scope or not expanded): no body follows it, and
# with one window in scope the window's body comes after such lines, under no heading of its own (Opus, a12cf31b).
# A member out of scope but expanded ("App-level supplement") is listed in the header too, and heads its own body
# after it: only in the header, before the read's first tree, is its line a listing.
_LISTED_ONLY = re.compile(r"\((?:[^()\n]*, )?(?:outside read scope|not expanded)[,)]")
_SUPPLEMENT = re.compile(r"\((?:[^()\n]*, )?App-level supplement[,)]")
_TREE_LINE = re.compile(r"^Tree: ")


class _Labels:
    """One number's labels: the latest PER_ELEMENT ordinary ones, oldest first, and the risky ones apart."""

    __slots__ = ("ordinary", "risky")

    def __init__(self):
        self.ordinary: list[str] = []
        self.risky: list[str] = []

    def add(self, words: str) -> None:
        if words in self.risky:
            return
        if words in self.ordinary:
            self.ordinary.remove(words)
            self.ordinary.append(words)
        elif _risky(words):
            if len(self.risky) < RISKY_PER_ELEMENT:
                self.risky.append(words)
        else:
            self.ordinary.append(words)
            if len(self.ordinary) > PER_ELEMENT:
                del self.ordinary[0]

    def all(self) -> list[str]:
        return self.risky + self.ordinary


_verdicts: dict[str, bool] = {}


def _risky(words: str) -> bool:
    verdict = _verdicts.get(words)
    if verdict is None:
        if len(_verdicts) >= MAX_VERDICTS:
            _verdicts.clear()
        verdict = _verdicts[words] = risky_element(words)
    return verdict


class _Line:
    """What one line of a tree says by itself, whatever stands above it."""

    __slots__ = ("indent", "words", "alone", "columns", "shared", "heading", "given", "elements")

    def __init__(self, line: str):
        mark = _MARK.match(line)
        self.indent = len(mark["tabs"])
        self.words = line = line[mark.end():]  # without its mark and tabs
        self.alone: str | None = None  # the role that a heading on a line of its own gives, "" for none; else None
        self.columns: Columns | None = None
        self.shared: dict[int, str] = {}
        self.heading: str | None = None  # the role that a heading before the elements gives, "" for none
        self.given = False  # whether that is surely a role: a heading may name a place instead, "Region [top]"
        self.elements: list[Element] = []
        if not starts_with_number(line):  # no heading starts so
            if not line:
                return
            if alone := _HEADING_ALONE.match(line):
                self.alone = (alone.group(1) or "").strip()
                return
            self.columns = columns_of(line)
            if self.columns is not None:
                return
            self.shared = shared_roles(line)
            if heading := _HEADING.match(line):
                self.heading = heading["role"] or ""
                self.given = bool(self.heading) and line.startswith("Elements ")
        self.elements = elements_on(line)


class _Reading:
    """The labels of the lines given to it so far, in the order of a tree."""

    def __init__(self):
        self.found: dict[int, _Labels] = {}
        self._headings: list[tuple[int, str]] = []  # (indent, role) of the headings on lines of their own around here
        self._shared: dict[int, str] = {}
        self._records: list[tuple[int, Columns]] = []  # (indent, columns) of the last heading of records

    def take(self, line: _Line) -> None:
        if not line.words:
            return
        found, headings, indent = self.found, self._headings, line.indent
        while headings and headings[-1][0] >= indent:
            headings.pop()
        if line.alone is not None:
            headings.append((indent, line.alone))
            return
        if self._records:
            self._records = [above for above in self._records if above[0] < indent]
        if line.columns is not None:
            self._records = [(indent, line.columns)]
            return
        if line.shared:
            self._shared.update(line.shared)
        above = next((r for _, r in reversed(headings) if r), "") if headings else ""
        for number, words in _labels_on(line, above, self._shared):
            labels = found.get(number)
            if labels is None:
                labels = found[number] = _Labels()
            labels.add(words[:MAX_LABEL])
        for number, words in _cells_on(line, self._records) if self._records else ():
            found[number].add(words[:MAX_LABEL])  # an element of this line: it has its labels already


def _labels_on(line: _Line, above: str, shared: dict[int, str]) -> Iterator[tuple[int, str]]:
    """Each element on a line with its words, with the role a heading gives it and without."""
    for element in line.elements:
        role = above or shared.get(element.number) if line.heading is None else line.heading
        if role:
            yield element.number, f"{role} {element.words}"
        if not line.given:
            yield element.number, element.words


def _cells_on(line: _Line, records: list[tuple[int, Columns]]) -> Iterator[tuple[int, str]]:
    """Each cell on a line with the role that the heading of its column gives it."""
    for above, columns in records:
        for element, role in columns.cells(line.words, line.indent - above, line.elements):
            yield element.number, f"{role} {element.words}"


_VISUAL_LABEL = re.compile(r", Visual label: (\d{1,8})(?=,|[ \t]*$)")


def tree_labels(tree: str) -> dict[int, list[str]]:
    """Each element number the tree shows and its words (role first), every time it shows it: one pass."""
    reading = _Reading()
    for line in filter(None, tree.splitlines()):
        reading.take(_Line(line))
    return {number: labels.all() for number, labels in reading.found.items()}


def text_inside(words: str) -> int | None:
    """The number of the text drawn inside this element, which its line ends in ("button Plus, Visual label: 57")."""
    found = _VISUAL_LABEL.search(words)
    return int(found[1]) if found else None


class _Seen:
    """The words of the elements some trees showed, by number."""

    def __init__(self):
        self.words: OrderedDict[int, list[str]] = OrderedDict()  # ordinary labels, latest first
        self.risky: OrderedDict[int, list[str]] = OrderedDict()  # labels the gate asks about

    def add(self, number: int, ordinary: list[str], risky: list[str]) -> None:
        """``ordinary``: latest first."""
        if ordinary:
            earlier = self.words.pop(number, [])
            self.words[number] = (ordinary + [w for w in earlier if w not in ordinary])[:PER_ELEMENT]
        elif number in self.words:
            self.words.move_to_end(number)
        if risky:
            earlier = self.risky.pop(number, [])
            self.risky[number] = (earlier + [w for w in risky if w not in earlier])[:RISKY_PER_ELEMENT]
        elif number in self.risky:
            self.risky.move_to_end(number)  # seen again: let go no sooner than the ordinary table would

    def trim(self) -> None:
        while len(self.words) > MAX_ELEMENTS:
            self.words.popitem(last=False)  # the numbers not seen for longest
        while len(self.risky) > MAX_RISKY:
            self.risky.popitem(last=False)

    def of(self, number: int) -> list[str]:
        return self.risky.get(number, []) + self.words.get(number, [])

    def keep(self, numbers: set[int]) -> None:
        for table in (self.words, self.risky):
            for number in [n for n in table if n not in numbers]:
                del table[number]


class ElementLabels:
    """What the elements showed, in this task and in earlier ones of the same driver session. A session never gives a number
    twice, so a number that a step writes names the same element also when an earlier task read it. Where a step does not
    say its element (a name worked out), only what this task read is a reason to ask the user."""

    def __init__(self):
        self._task, self._earlier = _Seen(), _Seen()
        # Numbers last seen as items of a menu or popup that belongs to a window (a context menu): it closes when the
        # person answers a question about one of them, so such an item is not asked about (authorizer.MENU_CLOSES).
        self._menu: OrderedDict[int, None] = OrderedDict()
        self._current: set[int] | None = None  # the numbers seen since the driver last began anew; None: all of them
        self._app: dict[int, str] = {}  # the app of each number the gate asks about, where the read says one
        self._apps: set[str] = set()  # every app read in this driver session
        self.highest = 0  # the highest number seen: how many the driver has given

    def renumbered(self, working: bool = False) -> None:
        """The driver gives new numbers from here on. ``working``: a task goes on, which keeps what it read until it ends:
        one question too many is safe."""
        self._earlier, self.highest = _Seen(), 0
        self._current = set()
        if not working:
            self.task_ended()

    def new_task(self) -> None:
        for number in {**self._task.words, **self._task.risky}:
            self._earlier.add(number, self._task.words.get(number, []), self._task.risky.get(number, []))
        self._earlier.trim()
        self._task = _Seen()

    def task_ended(self) -> None:
        """What the task read before the driver began anew goes with it."""
        if self._current is None:
            return
        self._task.keep(self._current)
        for table in (self._menu, self._app):
            for number in [n for n in table if n not in self._current]:
                del table[number]
        self._apps = set(self._app.values())
        self._current = None

    def saw(self, result: Any, *, element: bool | None = None) -> None:
        """A call's or a read's result: the words of each element in the tree it holds, if any.

        A read of one element (``element``, or a part of the result ``without_element_reads`` leaves out) gives its words
        only: it shows nothing around the element, so it does not say whether the element is still an item of a menu."""
        text = _text(result)
        if "Tree:" not in text or len(text) > MAX_TEXT:
            return
        lines = text.splitlines()
        reading, menus = _Reading(), _Menus()
        for line, whole in zip(lines, _outside_element_reads(lines)):
            if line.strip(" \t"):  # an empty line says nothing
                read_line = _Line(line)
                reading.take(read_line)
                if whole and not element:  # where a menu can be seen whole
                    menus.take(line, read_line)
        if element and (read := _ELEMENT_READ.match(text)):  # what it is now, not what an earlier task saw
            for table in (self._earlier.words, self._earlier.risky):
                table.pop(int(read[1]), None)
        apps = {name.casefold() for name in _APP_READ.findall(text)}
        self._apps |= apps
        for number, labels in reading.found.items():
            self.highest = max(self.highest, number)
            if self._current is not None:
                self._current.add(number)
            self._task.add(number, labels.ordinary[::-1], labels.risky)
            if labels.risky and len(apps) == 1:
                self._app[number] = next(iter(apps))
        for number, in_menu in menus.found().items():
            self._menu.pop(number, None)
            if in_menu:
                self._menu[number] = None
        while len(self._menu) > MAX_ELEMENTS:
            self._menu.popitem(last=False)
        self._task.trim()
        if len(self._app) > 2 * MAX_RISKY:
            self._app = {n: app for n, app in self._app.items() if n in self._task.risky or n in self._earlier.risky}

    def words(self, number: int) -> list[str]:
        """Every label this element number had in the trees seen so far, this task's first."""
        task, earlier = self._task, self._earlier
        found = [*task.risky.get(number, []), *earlier.risky.get(number, []), *task.of(number), *earlier.of(number)]
        return list(dict.fromkeys(found))

    def latest(self, number: int) -> str:
        return "" if number in self._task.risky else next(iter(self._task.words.get(number, [])), "")

    def around(self, number: int) -> int | None:
        """The button last seen with ``number`` as the text inside it, in whichever app."""
        latest = chain.from_iterable(chain(((n, words[-1]) for n, words in reversed(seen.risky.items())),
                                           ((n, words[0]) for n, words in reversed(seen.words.items())))
                                     for seen in (self._task, self._earlier))
        return next((n for n, words in latest if words.startswith("button ") and text_inside(words) == number), None)

    def of(self, code: str) -> str:
        """Every label the elements this code names had in the trees seen so far, one line each: what the code surely acts
        on, for a rule that stops a step without asking."""
        return self._lines(_written_numbers(code))

    def titled(self, title: str) -> str:
        listed: dict[str, dict[str, None]] = {}
        for labels in chain.from_iterable(chain(seen.risky.values(), seen.words.values()) for seen in (self._task, self._earlier)):
            for words in labels:
                if control := _CONTROL.match(words):
                    listed.setdefault(_said(re.sub(r" \d+$", "", control[1].strip())), {})[words] = None
        if len(title) > MAX_TITLE:
            return "\n".join(chain.from_iterable(listed.values()))
        named: dict[str, None] = {}
        for words in (_BUTTON_AFTER.sub("", part.strip()) for step in title.split("; ") for part in (step, _NOTE.split(step)[0])):
            for said in map(_said, (words, _VERB.sub("", words), _PRESSES.sub("", words))):
                named[said] = None
                starts = (said[:end] for end in range(min(len(said), MAX_LABEL), 0, -1))
                named[next((name for name in starts if name in listed and _begins_with(said, name)), "")] = None
            named[_said(_FIRST_WORD.sub("", words))] = None
        for name in named:
            if name not in listed and name.removesuffix(" button") in _ALWAYS_BUTTONS:
                listed[name] = {f"button {name}": None}
        return "\n".join(chain.from_iterable(listed.get(name, ()) for name in named))

    def to_ask_about(self, code: str, possible: Iterable[int] = (), apps: set[str] | None = None) -> str:
        """The same, with the elements the code may act on (``_guessed_numbers``, and ``possible``, those found by
        element_numbers.py): one question too many is safe. ``apps``: the step's apps, None where it does not say them.
        A number that it only may act on is not one that an earlier task read in another app. An element that it names by its
        text may be a button that an earlier task read in one of the ``apps``."""
        names, unsaid = _names(code)
        named = self._named(names, apps)
        # Which element is not said: any that a tree showed, so one that is asked about is enough.
        shown = [words for labels in self._task.risky.values() for words in labels[:1]][:1] if unsaid else []
        written, possible = _written_numbers(code), [*possible]
        lines = self._lines([*written, *(n for n in possible if not self._elsewhere(n, apps))])
        guessed = [w for n in dict.fromkeys([*_guessed_numbers(code), *possible]) for w in self._task.of(n)]
        return "\n".join(filter(None, [lines, *guessed, *named, *shown]))

    def asked_about(self, apps: set[str] | None = None) -> str:
        """Every label the gate asks about that this task saw, and those that an earlier task saw in the step's ``apps``
        (None: it does not say them), one line each."""
        earlier = (words for n, words in self._earlier.risky.items() if not self._elsewhere(n, apps))
        return "\n".join(dict.fromkeys(w for words in chain(self._task.risky.values(), earlier) for w in words))

    def _elsewhere(self, number: int, apps: set[str] | None) -> bool:
        """Whether this element is surely in none of these apps: each is one that was read, under another name."""
        return bool(apps) and apps <= self._apps and number in self._app and self._app[number] not in apps

    def _earlier_in(self, apps: set[str] | None) -> list[list[str]]:
        """The labels the gate asks about that an earlier task saw surely in one of these apps, by element."""
        return [labels for n, labels in self._earlier.risky.items() if self._app.get(n) in (apps or ())]

    def _lines(self, numbers: list[int]) -> str:
        return "\n".join(w for n in dict.fromkeys(numbers) for w in self.words(n))

    def _named(self, names: set[tuple[str, str]], apps: set[str] | None) -> list[str]:
        """What elements of these names show: each name as the code writes it, as a button's when the code gives no
        role, and the labels the gate asks about that elements of the name had in the trees seen so far. A tree that
        showed only a heading or a field of a name does not rule out a button: it may be from another window, or be
        cut short."""
        wanted: dict[str, set[str]] = {}
        for role, name in names:
            wanted.setdefault(_name_of(f"button {name}"), set()).add(role)
        wanted.pop("", None)  # a name of brackets only: no label is looked up by it
        found = [words for labels in ([*self._task.risky.values(), *self._earlier_in(apps)] if wanted else ()) for words in labels
                 if (roles := wanted.get(_name_of(words))) and ("" in roles or _role_and_name(words)[0] in roles)]
        return [*(f"{role or 'button'} {name}" for role, name in sorted(names)), *dict.fromkeys(found)]

    def in_menu(self, code: str, numbers: Iterable[int] = ()) -> bool:
        """Whether this code (or ``numbers``, those it was found to act on) names an element last seen as an item of a
        menu or popup that belongs to a window."""
        return any(n in self._menu for n in [*_written_numbers(code), *numbers])


def _said(name: str) -> str:
    """A name as it is compared: Gemini leaves out marks that the list has ("Newsletter: five tools")."""
    return " ".join(re.sub(r"[^\w\s+\-=/*×÷−%]", " ", name).lower().split())


_VERB = re.compile(r"^(?:open|click|press|tap|tick|select|choose|go to|switch to)(?: on)? (?:the )?", re.I)
# What a title may say after a control's name and still mean that control, not one row's: "Archive selected emails".
_STILL_IT = re.compile(r"^(?: (?:the )?(?:label|button|checkbox|checkboxes|tick box|folder|tab|link|box|control)$"
                       r"| (?:all|the selected|selected|the remaining|remaining)\b.*)?$", re.I)


def _begins_with(said: str, name: str) -> bool:
    rest = said[len(name):]
    return said.startswith(name) and ((" " in name and rest[:1] in ("", " ")) or _STILL_IT.match(rest) is not None)


def _written_numbers(code: str) -> list[int]:
    """The element numbers written in the code's calls of ``element``, whatever options go with them."""
    as_text = [int(n) for n in _ELEMENT.findall(code)]  # also in code that does not parse
    return [*as_text, *(n for target in _targets(_nodes(code)) if target is not None for n in _numbers_in(target))]


def _guessed_numbers(code: str) -> list[int]:
    """What an ``element`` given something else than a number may stand for: the one number that the variable is set to in
    this code, or else every number in it."""
    nodes = _nodes(code)
    unknown = [target for target in _targets(nodes) if not isinstance(target, ast.Constant)]
    _, only = _variables(code, nodes)
    values = [only.get(target.id) if isinstance(target, ast.Name) else None for target in unknown]
    if not all(isinstance(value, int) for value in values):
        return [n for node in nodes for n in _numbers_in(node)]
    return values


def _names(code: str) -> tuple[set[tuple[str, str]], bool]:
    """The (role, name) of each element the code names by its text, "" for a role it does not give; and whether the text
    of one is worked out, or not given, so that the code does not say which element it is. One worked out from texts that the
    code has is read as if it were written out (``_worked_out``)."""
    nodes = _nodes(code)
    given, only = _variables(code, nodes)
    names: list[tuple[str, str]] = []
    unsaid = unknown = False
    made: set[str] = set()  # the variables looked through already
    for target in _targets(nodes):
        match target:
            case ast.Name(id=variable) if variable in only:
                names += [("", value)] if isinstance(value := only[variable], str) else []
            case ast.Constant(value=str(name)):
                names.append(("", name))
            case ast.Constant():
                pass
            case ast.List(elts=[*_, ast.Constant(value=str(name))]):  # the segments before it are places around it
                names.append(("", name))
            case ast.List(elts=[*_, ast.Dict() as last]) if (segment := _segment(last)) is not None:
                names.append(segment)
                unsaid = unsaid or not segment[1]
            case ast.Name(id=variable):
                unknown = True
                unsaid = unsaid or variable not in made and any(map(_makes_text, given.get(variable, ())))
                made.add(variable)
            case other:
                unknown = True
                unsaid = unsaid or _makes_text(other)
    if unknown:  # as for a number: whatever text the code has may be the name
        names += [("", node.value) for node in nodes if _is_text(node)]
    written = {(role[:MAX_NAME], " ".join(name[:MAX_NAME].split())) for role, name in names}
    return {(role, name) for role, name in written if name}, unsaid


def _segment(last: ast.Dict) -> tuple[str, str] | None:
    """The role, as a tree writes it, and the name that a path's last segment gives, "" for one it does not; None when
    they are not written out."""
    try:
        given = ast.literal_eval(last)
    except (ValueError, TypeError):
        return None
    role, name = (value if isinstance(value := given.get(key), str) else "" for key in ("role", "name"))
    # The driver takes "checkBox" and "check box" for the same role.
    return " ".join(_CAMEL.sub(" ", role).replace("_", " ").casefold().split()), name


def _makes_text(value: ast.AST | None) -> bool:
    """Whether a value puts a text together: from parts, in an f-string, or by a method of a text."""
    return value is not None and any(
        isinstance(node, ast.JoinedStr)
        or isinstance(node, ast.BinOp) and any(map(_is_text, (node.left, node.right)))
        or isinstance(node, ast.Attribute) and _is_text(node.value)
        for node in ast.walk(value))


def _is_text(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _nodes(code: str) -> list[ast.AST]:
    """The code's syntax tree, with each text that is worked out from what the code has written out; empty when it does not
    parse."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return []
    known: dict[str, int | str] = {}
    for _ in range(MADE_OF):
        tree = _WritesOut(known).visit(tree)
        found = _variables(code, list(ast.walk(tree)))[1]
        if found == known:
            break
        known = found
    return list(ast.walk(tree))


class _WritesOut(ast.NodeTransformer):
    def __init__(self, known: dict[str, int | str]) -> None:
        self._known = known

    def generic_visit(self, node: ast.AST) -> ast.AST:
        node = super().generic_visit(node)
        if isinstance(node, (ast.BinOp, ast.JoinedStr, ast.Call)) and isinstance(text := _worked_out(node, self._known), str):
            return ast.copy_location(ast.Constant(text), node)
        return node


def _worked_out(node: ast.AST, known: dict[str, int | str]) -> int | str | None:
    """The text or number this gives each time, None where that is not plain. ``known``: variables set once, to a constant."""
    def of(part: ast.AST) -> int | str | None:
        return _worked_out(part, known)

    match node:
        case ast.Constant(value=str() | int() as value):
            return value
        case ast.Name(id=name):
            return known.get(name)
        case ast.BinOp(op=ast.Add(), left=left, right=right) if isinstance(a := of(left), str) and isinstance(b := of(right), str):
            return a + b
        case ast.JoinedStr(values=parts) if None not in (made := [of(part) for part in parts]):
            return "".join(map(str, made))
        case ast.FormattedValue(value=value, conversion=-1, format_spec=None):
            return of(value)
        case ast.Call(func=ast.Name(id="str"), args=[value], keywords=[]) if (made := of(value)) is not None:
            return str(made)
        case ast.Call(func=ast.Attribute(value=between, attr="join"), args=[ast.List(elts=parts) | ast.Tuple(elts=parts)], keywords=[]):
            text, made = of(between), [of(part) for part in parts]
            return text.join(made) if all(isinstance(one, str) for one in (text, *made)) else None
        case ast.Call(func=ast.Attribute(value=value, attr="lower" | "upper" | "title" | "capitalize" | "strip" as method),
                      args=[], keywords=[]) if isinstance(text := of(value), str):
            return getattr(text, method)()
    return None


def _variables(code: str, nodes: list[ast.AST]) -> tuple[dict[str, list[ast.expr]], dict[str, int | str]]:
    """What the code sets each variable to with ``=``; and the number or text of each that is set once, at the start of
    a line, when all that follows of it in the code is reading it."""
    settings: dict[str, list[ast.Assign]] = {}
    reads: dict[str, list[int]] = {}
    for node in nodes:
        if isinstance(node, ast.Assign):
            for name in set(filter(None, map(_name, node.targets))):
                settings.setdefault(name, []).append(node)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            reads.setdefault(node.id, []).append(node.lineno)
    mentions = Counter(re.findall(r"\w+", code))  # however else a variable may be bound, it is named there
    only: dict[str, int | str] = {}
    for name, lines in reads.items():
        match settings.get(name):
            case [ast.Assign(targets=[_], value=ast.Constant(value=int(value) | str(value)), col_offset=0, lineno=line)
                  ] if mentions[name] == len(lines) + 1 and line <= min(lines):
                only[name] = value
    return {name: [node.value for node in found] for name, found in settings.items()}, only


def _name(node: ast.AST) -> str | None:
    return node.id if isinstance(node, ast.Name) else None


def _targets(nodes: list[ast.AST]) -> list[ast.expr | None]:
    """What each ``element`` in the code is given as its element; None where it is not called there, or with nothing."""
    calls = {id(node.func): _target(node) for node in nodes if isinstance(node, ast.Call)}
    return [calls.get(id(node)) for node in nodes if isinstance(node, ast.Attribute) and node.attr == "element"]


def _target(call: ast.Call) -> ast.expr | None:
    """What a call of ``element`` is given as its element: the first argument, or ``target=``."""
    given = [*call.args, *(option.value for option in call.keywords if option.arg == "target")]
    return given[0] if given else None


def _numbers_in(node: ast.AST) -> Iterator[int]:
    match node:
        case ast.Constant(value=int(number)):
            yield number
        case ast.Call(func=ast.Name(id="range"), args=[ast.Constant(value=int(first)), ast.Constant(value=int(end)), *_]):
            yield from range(first, min(end, first + MAX_ELEMENTS))


class _Menus:
    """Each element number on the lines given to it so far, and whether it is under a menu or popup heading that belongs to a
    window."""

    def __init__(self):
        self._found: dict[int, bool] = {}
        self._menu: _Reading | None = None  # the menu or popup of a window that the lines are in now
        self._in_header, self._tree = True, False

    def take(self, line: str, read: _Line) -> None:
        self._tree = self._tree or "Tree:" in line
        if _TREE_LINE.match(line):
            self._in_header = False
        elif _HEADER_START.match(line):
            self._in_header = True
        listed = _LISTED_ONLY.search(line) or (self._in_header and _SUPPLEMENT.search(line))
        if _PART.match(line) and not listed:
            self._close()
            self._menu = _Reading() if _HOSTED_MENU.match(line) else None
        elif self._menu is not None:
            self._menu.take(read)
        else:  # not an item of such a menu, whatever its words
            for element in read.elements:
                self._found[element.number] = False

    def _close(self) -> None:
        for number, labels in self._menu.found.items() if self._menu else ():
            self._found[number] = any(_MENU_ITEM.search(words) for words in labels.all())
        self._menu = None

    def found(self) -> dict[int, bool]:
        self._close()
        return self._found if self._tree else {}


_ELEMENT_READ = re.compile(r"\s*Element (\d+)[ \t]*:")
_APP_READ = re.compile(r'^(?:App: |Window \d+[^\n]*, App: )"([^"\n]+)"', re.M)
_ELEMENT_HEAD = re.compile(r"^Element \d+[ \t]*:[ \t]*$")
_TREE_LINE = re.compile(r"^Tree: ")


def without_element_reads(text: str) -> str:
    """The text without its reads of one element: each runs from an "Element N:" line (unindented, any line ending,
    spaces around the colon) that a "Tree: " line follows, as the driver writes one, to the next window, app or
    section heading, or the next such read. What is left is what shows whole windows; a result can hold both
    (``print(app.element(26).read())`` and then a click's observation). Page text that only looks like such a head
    (indented, or with no "Tree: " line after it) cuts nothing."""
    lines = text.splitlines()
    return "\n".join(line for line, whole in zip(lines, _outside_element_reads(lines)) if whole)


def _outside_element_reads(lines: list[str]) -> Iterator[bool]:
    """Whether each line is one that ``without_element_reads`` leaves."""
    inside = False
    for index, line in enumerate(lines):
        if not line:
            pass
        elif _ELEMENT_HEAD.match(line) and index + 1 < len(lines) and _TREE_LINE.match(lines[index + 1]):
            inside = True
        elif _HEADER_START.match(line) or _PART.match(line):
            inside = False
        yield not inside


def result_text(result: Any) -> str:
    """The text of a call's or a read's result, as ``saw`` reads it (an image block's data is not text)."""
    return _text(result)


def _text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        # The raw MCP result (computer_use_agent/toolkit.py): text blocks; an image block's data is not text.
        return "\n".join(_text(value) for key, value in result.items() if key in ("content", "text"))
    if isinstance(result, (list, tuple)):
        return "\n".join(_text(value) for value in result)
    for name in ("content", "text", "data"):
        value = getattr(result, name, None)
        if value is not None:
            return _text(value)
    return ""


# The driver's attributes after an element's name ("Value: ...", "Secondary Actions: ..."), and a child written
# on the same line ("[24 container ...]"): what changes as the element is used, not which element it is.
_ATTRIBUTE = re.compile(r", [A-Z][A-Za-z ]*: ")
# The driver's fields that change as an element is used. With no name before them they follow the role with a space,
# not a comma ('text field Value: "abc"'), so they are cut wherever they start.
_USED_FIELD = re.compile(r"(?:^| )(?:Value|Selected text): ")
_INLINE_CHILD = re.compile(r" \[\d+ .*$")
_STATES = re.compile(r" ?\([^()]*\)")


def own_words(words: str) -> str:
    """An element's words without those of a control the driver writes inside its line."""
    return _INLINE_CHILD.sub("", words)


def identity(words: str) -> str:
    """An element's role and name (what identifies it), as the driver writes them before its attributes, without its
    states and without what changes as it is used (a field's value, its selected text)."""
    head = _ATTRIBUTE.split(own_words(words), 1)[0]
    head = _USED_FIELD.split(head, 1)[0]
    return " ".join(_STATES.sub("", head, count=1).split())


@lru_cache(maxsize=MAX_VERDICTS)  # a tree repeats its labels, and each call looks through them
def _name_of(words: str) -> str:
    """The name in an element's words, to compare: without its role, states and attributes, whatever its case."""
    return " ".join(_role_and_name(identity(words))[1].casefold().split())


def same_element(before: list[str], now: list[str]) -> bool:
    """Whether two reads show the same element: a role and name in common."""
    return bool({identity(w) for w in before} & {identity(w) for w in now})
