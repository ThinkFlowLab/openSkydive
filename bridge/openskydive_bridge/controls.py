"""Find one enabled control by its accessible name."""

import json
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Set
from dataclasses import dataclass, replace
from itertools import chain

from .element_labels import MAX_LABEL, labels_at_capacity, own_words, tree_labels
from .plan_steps import unusable, window_state
from .tree_lines import alike_on, elements_on, starts_with_number

PRESSED = {
    "button": ("button", "push button", "pop up button", "pop-up button", "menu button", "toggle button", "split button", "按钮"),
    "link": ("link", "链接"),
    "tab": ("tab item", "page tab", "tab"),
    "checkbox": ("checkbox", "check box", "复选框"),
    "switch": ("toggle switch", "switch", "切换按钮", "开关按钮"),
    "radio": ("radio button", "单选按钮"),
}
SHOWN = (
    "text", "static text", "heading", "image", "icon", "container", "group", "region", "pane", "panel", "frame", "window",
    "standard window", "document", "document web", "web area", "html content", "scroll area", "section", "paragraph", "label", "tab group",
    "tab list", "page tab list", "文本", "静态文本", "标题", "图像", "滚动区", "html 内容",
)
FIELDS = ("secure text field", "text field", "text area", "text entry", "textfield", "文本栏", "文本框", "文本区域")
KINDS = {role: kind for kind, roles in PRESSED.items() for role in roles} | dict.fromkeys(SHOWN, "shown") | dict.fromkeys(FIELDS, "other")
SAID = {
    "button": ("button", "按钮"), "link": ("link", "链接"), "tab": ("tab", "标签页", "选项卡", "标签"), "checkbox": ("checkbox", "check box", "复选框"),
}
LIKE = {"checkbox": {"checkbox", "switch"}}
_WORDS = re.compile(
    rf"(?:[\[(](?P<mark>[ x*-])[\])] )?(?P<role>(?<=\) )tab|{'|'.join(sorted(map(re.escape, KINDS), key=len, reverse=True))}|\S+)"
    r"(?= |$)(?: \((?P<states>(?-i:[a-z, -]*heading level \d[a-z, -]*|[a-z, -]+))\))?(?: (?P<name>.*))?", re.IGNORECASE | re.DOTALL)
_INLINE_ACTION = re.compile(
    rf"\[\d+ (?:[\[(][ x*\-][\])] )?(?:{'|'.join(re.escape(role) for roles in PRESSED.values() for role in roles)})(?=[\s,\]]|$)",
    re.IGNORECASE,
)
_ATTRIBUTES = re.compile(
    r"(?:^|, )(?:Actions|Click|Activate|ID|Help|Landmark|Control value|Description|Document text|Document|Has popup|Maximum|Minimum|Multiple selection|"
    r"Offscreen|Placeholder|Protected|Range value|Secondary Actions|Selected children|Selection required|Shortcut|URL|Value): ",
)
_OUTLINE = re.compile(r", Outline level: \d+(?=, |$)")  # macOS, of a heading
_FIELD = re.compile(r", [A-Z][A-Za-z ()-]*: ")
_UNAVAILABLE = re.compile(r"(?:^|, )Click: unavailable\b")
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
_ACTIONS = re.compile(rf"(?<=, Secondary Actions: ){_QUOTED.pattern}(?:, {_QUOTED.pattern})*")
_MARKS = {"x": "on", "X": "on", " ": "off", "-": "mixed"}
_OFF = frozenset({"disabled", "reported disabled", "hidden"})
_DROPPED = re.compile(r"""['"‘’“”«»「」『』.,:;!…·、。()\[\]{}\s]""")
_HYPHEN = re.compile(r"(?<=\w)[-‐‑–—_](?=\w)")
_WHOLE = re.compile(r"(?m)^Tree: full$")
_PARTLY = re.compile(r"\b(?:partial|incomplete|unavailable)\b")
_WINDOW_SCOPE = re.compile(
    r"""^Window ([0-9]+)(?:: "(?:[^"\\]|\\.)*")?, App: "(?:[^"\\]|\\.)*" \(window scope\); """
    r"""computer\.app\((?:'application:[^'\s]+'|[0-9]+)\)\.read\(window=\1\)\.$"""
)
_TOKEN = re.compile(r"[^\s()\[\]|/,:;·—–-]+")
_NO_SPACES = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
_MEMORY = re.compile(r" - [^-]+ - [\d.,]+ [KMG]B$")  # what a browser adds to the title of a tab now and then
_JUMPS = re.compile(r", Secondary Actions: (?:.*, )?jump\b")
_OFFSCREEN = re.compile(r"(?:^|, )Offscreen: true\b")
_NOWHERE = re.compile(r'(?m)^(?:Window|Viewport) bounds of element \d+ .*\bunknown: (?=[^"\n]*$)([\d–, ]+)')
_SPAN = re.compile(r"(\d+)(?:–(\d+))?")


def plain(name: str) -> str:
    """Preserve distinguishing symbols such as + and # when comparing names."""
    if any(char.isnumeric() for char in name):
        return name.strip().casefold()
    text = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
    return _DROPPED.sub("", _HYPHEN.sub("", text))


@dataclass(frozen=True)
class Control:
    number: int  # the driver's, for as long as its session lasts
    kind: str  # a key of PRESSED, "shown", or "other" for what is typed into or has a role that is not known
    name: str  # as the app writes it
    enabled: bool  # and not said to be hidden
    on: bool | None  # whether a checkbox or a switch is ticked; None where the driver does not say
    selected: bool
    jumps: bool  # a link that Linux opens by an action of its own: a click there needs the pointer on the link's text
    offscreen: bool  # the app reports that none of it is in view


def _conflicting(kind: str, mark: str | None, states: set[str], flags: set[str]) -> bool:
    if len(flags) > 1:
        return True
    return kind == "tab" and mark is not None and mark != ("*" if "selected" in states else " ")


def _control(number: int, words: str) -> Control | None:
    """One element from the words that the tree shows after its number."""
    line = _WORDS.fullmatch(words)
    if line is None:
        return None
    states = {state.strip() for state in (line["states"] or "").split(",")}
    flags = states & {"on", "off", "mixed"}
    if mark := _MARKS.get(line["mark"]):
        flags.add(mark)
    on = "on" in flags if flags & {"on", "off"} else None
    rest = line["name"] or ""
    kind = KINDS.get(line["role"].casefold(), "other")
    if _conflicting(kind, line["mark"], states, flags):
        return None
    fields = _fields(rest)
    blocked = _UNAVAILABLE.search(fields)
    return Control(number, kind, _caption(kind, rest), not (states & _OFF or blocked), on, "selected" in states,
                   kind == "link" and _JUMPS.search(fields) is not None, _OFFSCREEN.search(fields) is not None)


def _bare(quoted: re.Match[str]) -> str:
    name = quoted[0][1:-1]
    return name if name.isidentifier() else quoted[0]


def _blanked(text: str) -> str:
    """The words without what is in quotes, except the names of actions: the driver quotes those too."""
    return _QUOTED.sub('""', _ACTIONS.sub(lambda names: _QUOTED.sub(_bare, names[0]), text))


def _fields(rest: str) -> str:
    fields = _blanked(rest)
    if start := _ATTRIBUTES.search(fields):
        return fields[:start.start()] + own_words(fields[start.start():])
    return fields


def _caption(kind: str, rest: str) -> str:
    name = _name(_OUTLINE.sub("", rest) if kind == "shown" else rest)
    return _MEMORY.sub("", name) if kind == "tab" else name


def _name(rest: str) -> str:
    if quoted := _QUOTED.match(rest):
        suffix = rest[quoted.end():]
        if suffix and not _ATTRIBUTES.match(suffix):
            return rest
        try:
            return json.loads(quoted[0])
        except json.JSONDecodeError:
            return ""
    field = _ATTRIBUTES.search(rest)
    return (rest[:field.start()] if field else rest).strip()


def _single_rows(tree: str) -> set[int] | None:
    """A heading can supply an extra role for one row. Separate rows must agree."""
    counts: Counter[int] = Counter()
    spans = []
    # The shared row reader splits pipe separators even inside quoted fields.
    for line in tree.splitlines():
        if " | " in line and any(" | " in token[0] for token in _QUOTED.finditer(line)):
            return None
        content = line.lstrip("+~ \t")
        if group := alike_on(content):
            spans.extend(group.spans)
        else:
            counts.update(item.number for item in elements_on(content))
    # Count overlapping ranges without expanding thousands of element numbers per line.
    starts = sorted(first for first, _ in spans)
    ends = sorted(last for _, last in spans)
    return {n for n, count in counts.items() if count == 1 and bisect_right(starts, n) == bisect_left(ends, n)}


def _reported(number: int, labels: list[str], single: bool) -> Control | None:
    rows = []
    for label in labels:
        row = _control(number, label)
        if row is None:
            return None
        rows.append(row)
    if not single and len(set(rows)) > 1 and any(row.kind in PRESSED for row in rows):
        return None
    return min(rows, key=lambda row: row.kind == "other", default=None)


def controls(tree: str) -> Iterator[Control]:
    """Every element of the tree, by the first of its lines whose role is known."""
    labels = tree_labels(tree)
    single = _single_rows(tree)
    if single is None:
        return
    result = []
    for number, lines in labels.items():
        if number not in single and labels_at_capacity(lines):
            return
        row = _reported(number, lines, number in single)
        if row is None:
            return
        result.append(row)
    yield from result


def _incomplete(words: str) -> bool:
    line = _WORDS.fullmatch(words)
    if line is None or KINDS.get(line["role"].casefold()) == "shown":
        return False
    label = line["name"] or ""
    rest = _fields(label)
    omitted = _blanked(label)[len(rest):]
    if _UNAVAILABLE.search(omitted) or _JUMPS.search(omitted):
        return True
    field = _FIELD.search(rest)
    return len(words) >= MAX_LABEL or field is not None and not _ATTRIBUTES.match(rest, field.start())


def scoped_tree(tree: str) -> str:
    """The driver can include an application lookup before the requested window."""
    lines = tree.splitlines(keepends=True)
    scopes = [i for i, line in enumerate(lines) if _WINDOW_SCOPE.fullmatch(line.rstrip("\r\n"))]
    return "".join(lines[scopes[0]:]) if len(scopes) == 1 else ""


def is_whole(tree: str) -> bool:
    """Whether the tree has the whole window, with no dialog in front of it. Only then is one match the only one."""
    if _INLINE_ACTION.search(tree):
        return False
    for labels in tree_labels(tree).values():
        for words in labels:
            if _incomplete(words):
                return False
    return bool(_WHOLE.search(tree)) and unusable(window_state(tree)) is None and _complete_headers(tree)


def _complete_headers(tree: str) -> bool:
    headers = [line for line in tree.splitlines() if not starts_with_number(line.lstrip("+~ \t"))]
    gaps = [line for line in headers if _PARTLY.search(line)]
    if not gaps:
        return True
    scopes = [match[1] for line in headers if (match := _WINDOW_SCOPE.fullmatch(line))]
    return len(scopes) == 1 and gaps == [f"Window {scopes[0]} tree partial: Only the parent of the requested node was not read."]


def _nowhere(tree: str, number: int) -> bool:
    return any(int(first) <= number <= int(last or first) for group in _NOWHERE.findall(tree) for first, last in _SPAN.findall(group))


def _parents(control: Control) -> Iterator[Control]:
    # An unavailable click may belong to a child. The parent still competes.
    for marker in re.finditer(r" \[", control.name):
        yield replace(control, name=_caption(control.kind, control.name[:marker.start()]), enabled=True)


def _the_one(tree: str, matches: Callable[[Control], bool]) -> Control | None:
    found = []
    for control in controls(tree):
        if " [" in control.name:
            if matches(control) or any(matches(parent) for parent in _parents(control)):
                return None
        elif matches(control):
            found.append(control)
    if len(found) != 1 or found[0].kind not in PRESSED:
        return None
    return found[0] if _located(tree, found[0]) else None


def _located(tree: str, control: Control) -> bool:
    return is_whole(tree) and not _nowhere(tree, control.number)


def _has_name(control: Control, wanted: str, kind: str | None) -> bool:
    shown = plain(control.name)
    if control.kind == "other":  # with no kind said, a field or an unknown thing that ends in the name may be meant
        return kind is None and shown.endswith(wanted)
    if kind is None:
        return shown == wanted
    return shown == wanted and control.kind in LIKE.get(kind, {kind}) or shown in _with_kind(wanted, kind)


def _with_kind(wanted: str, kind: str) -> set[str]:
    """The name with the word for its kind, which may be a part of it ("Download button")."""
    return {plain(wanted + gap + word) for word in SAID.get(kind, ()) for gap in ("", " ")}


def named(tree: str, name: str, kind: str | None, *aliases: str) -> Control | None:
    """Return one enabled control from a complete window observation."""
    names = {plain(label) for label in (name, *aliases)} - {""}
    return _the_one(tree, lambda c: c.enabled and c.kind != "shown" and any(_has_name(c, wanted, kind) for wanted in names))


def checkbox(tree: str, name: str, suffix: str | None, *aliases: str) -> Control | None:
    names = {plain(label + end) for label in (name, *aliases) for end in ("", suffix or "")} - {""}
    found = _the_one(tree, lambda c: c.kind in LIKE["checkbox"] and c.enabled and plain(c.name) in names)
    return found if found is not None and found.on is not None else None


_STRIP = re.compile(r"Region: \d+ tab (?:group\b|Multiple selection:)", re.IGNORECASE)
_FRAME = re.compile(r"\d+ (?:(?:standard )?window|region|container)\b", re.IGNORECASE)


def _strip_items(tree: str) -> set[int]:
    """Only direct children of a tab strip under known browser containers can switch pages."""
    items: set[int] = set()
    parents: list[str] = []
    for line in tree.splitlines():
        content = line.lstrip("\t")
        depth = len(line) - len(content)
        del parents[depth:]
        if len(parents) != depth:
            continue
        if parents and _STRIP.match(parents[-1]) and all(map(_FRAME.match, parents[:-1])):
            items.update(item.number for item in elements_on(line))
        parents.append(content)
    return items


def _apart(text: str) -> str:
    """The words of a text, each as ``plain`` has it, with one space around each."""
    return f" {' '.join(filter(None, map(plain, _TOKEN.findall(text))))} "


def titled(tree: str, words: str, kind: str | None) -> Control | None:
    """Match whole words, or a substring for Chinese and Japanese titles."""
    said = _apart(words)
    items = _strip_items(tree)
    inside = bool(_NO_SPACES.search(said))

    def matches(control: Control) -> bool:
        return (control.number in items and bool(said.strip()) and control.kind == "tab" and control.enabled
                and (said in _apart(control.name) or inside and plain(words) in plain(control.name)))

    return _the_one(tree, matches)


_PAGE = re.compile(r"(?:Region: )?\d+ (?:HTML content|HTML 内容|web area|document web|document)(?= |$)", re.IGNORECASE)
_INSIDE = re.compile(r" \[(?=\d+ )")  # where the driver writes a child on the row of its parent


def _page_rows(tree: str) -> Iterator[tuple[int, str, list[int]]]:
    """How deep each row of a web page is, its words and the elements on it. The page's own row has its title and is left out."""
    page = None
    for line in tree.splitlines():
        row = line.lstrip("\t")
        depth, numbers = len(line) - len(row), [item.number for item in elements_on(row)]
        if not numbers:
            continue
        if page is not None and depth > page:
            yield depth, row, numbers
        else:
            page = depth if _PAGE.match(row) else None


def _shows(control: Control, wanted: set[str]) -> bool:
    if control.kind == "other":
        return plain(control.name).endswith(tuple(wanted))
    return any(plain(one.name) in wanted for one in (control, *_parents(control)))


def _places(rows: list[tuple[int, str, list[int]]], shown: Set[int]) -> list[int]:
    """The elements that show the words, without one that opens with another of them: a heading and its text are one place."""
    places: list[int] = []
    opened = None  # how deep the row above is, while each row since such an element has been the first in the one before
    for depth, _, numbers in rows:
        here = shown & set(numbers)
        first = opened is not None and depth > opened and len(numbers) == 1
        if here and first:
            places.pop()
        places += here
        opened = depth if first or here and len(numbers) == 1 else None
    return places


def _says(text: str, wanted: set[str]) -> bool:
    return any(words in plain(text) for words in wanted)


def _elsewhere(rows: list[tuple[int, str, list[int]]], place: int, wanted: set[str]) -> bool:
    """Whether a row also has a child that shows the words."""
    children = [(_INSIDE.search(row), row) for _, row, numbers in rows if place not in numbers]
    return any(_says(row[child.end():], wanted) for child, row in children if child)


def _leads_there(on_page: list[Control], shown: Mapping[int, Control], wanted: set[str]) -> bool:
    """Whether the words are a link or a button, and more of the page has them: "Comments" can lead to "42 comments"."""
    return any(one.kind in PRESSED for one in shown.values()) and any(
        _says(one.name, wanted) for one in on_page if one.number not in shown)


def on_the_page(tree: str, name: str, kind: str | None, literal: str) -> Control | None:
    """The one element of the web page whose words are these, in a complete observation of its window."""
    wanted = {plain(name), plain(literal)} - {""}
    if not wanted or not is_whole(tree):
        return None
    rows = list(_page_rows(tree))
    numbers = set(chain.from_iterable(row[2] for row in rows))
    on_page = [control for control in controls(tree) if control.number in numbers]
    shown = {control.number: control for control in on_page if _shows(control, wanted)}
    places = _places(rows, shown.keys())
    if len(places) != 1 or _elsewhere(rows, places[0], wanted) or _leads_there(on_page, shown, wanted):
        return None
    return _in_words(shown[places[0]])


def _in_words(control: Control) -> Control | None:
    return control if control.enabled and control.kind != "other" and " [" not in control.name else None
