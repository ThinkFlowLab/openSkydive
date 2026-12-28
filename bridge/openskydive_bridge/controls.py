"""Find one enabled control by its accessible name."""

import json
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace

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
    r"(?= |$)(?: \((?P<states>(?-i:[a-z, -]+))\))?(?: (?P<name>.*))?", re.IGNORECASE | re.DOTALL)
_INLINE_ACTION = re.compile(
    rf"\[\d+ (?:[\[(][ x*\-][\])] )?(?:{'|'.join(re.escape(role) for roles in PRESSED.values() for role in roles)})(?=[\s,\]]|$)",
    re.IGNORECASE,
)
_ATTRIBUTES = re.compile(
    r"(?:^|, )(?:Actions|Click|Activate|ID|Help|Landmark|Control value|Description|Document text|Document|Has popup|Maximum|Minimum|Multiple selection|"
    r"Offscreen|Placeholder|Protected|Range value|Secondary Actions|Selected children|Selection required|Shortcut|URL|Value): ",
)
_FIELD = re.compile(r", [A-Z][A-Za-z ()-]*: ")
_UNAVAILABLE = re.compile(r"(?:^|, )Click: unavailable\b")
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
_MARKS = {"x": "on", "X": "on", " ": "off", "-": "mixed"}
_OFF = frozenset({"disabled", "reported disabled", "hidden"})
_DROPPED = re.compile(r"""['"‘’“”«»「」『』.,:;!…·、。()\[\]{}\s]""")
_HYPHEN = re.compile(r"(?<=\w)[-‐‑–—_](?=\w)")
_WHOLE = re.compile(r"(?m)^Tree: full$")
_PARTLY = re.compile(r"\b(?:partial|incomplete|unavailable)\b")
_WINDOW_SCOPE = re.compile(
    r"""^Window ([0-9]+)(?:: "(?:[^"\\]|\\.)*")?, App: "(?:[^"\\]|\\.)*" \(window scope\); """
    r"""computer\.app\('application:[^'\s]+'\)\.read\(window=\1\)\.$"""
)
_TOKEN = re.compile(r"[^\s()\[\]|/,:;·—–-]+")
_NO_SPACES = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
_MEMORY = re.compile(r" - [^-]+ - [\d.,]+ [KMG]B$")  # what a browser adds to the title of a tab now and then
_JUMPS = re.compile(r", Secondary Actions: (?:.*, )?jump\b")
_NOWHERE = re.compile(r'(?m)^(?:Window|Viewport) bounds of element \d+ .*\bunknown: (?=[^"\n]*$)([\d–, ]+)')
_OUTSIDE = re.compile(r'(?m)^(?:Window|Viewport) bounds of element \d+ .*\boutside: (?=[^"\n]*$)([\d–, ]+)')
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
                   kind == "link" and _JUMPS.search(fields) is not None)


def _fields(rest: str) -> str:
    fields = _QUOTED.sub('""', rest)
    if start := _ATTRIBUTES.search(fields):
        return fields[:start.start()] + own_words(fields[start.start():])
    return fields


def _caption(kind: str, rest: str) -> str:
    name = shown_name(rest)
    return _MEMORY.sub("", name) if kind == "tab" else name


def shown_name(rest: str) -> str:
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
    omitted = _QUOTED.sub('""', label)[len(rest):]
    if _UNAVAILABLE.search(omitted) or _JUMPS.search(omitted):
        return True
    field = _FIELD.search(rest)
    return _cut(words, line["role"], rest) or field is not None and not _ATTRIBUTES.match(rest, field.start())


def _cut(words: str, role: str, rest: str) -> bool:
    """What is no button competes by its name alone, which ends at the first attribute."""
    return len(words) >= MAX_LABEL and (KINDS.get(role.casefold()) in PRESSED or not _ATTRIBUTES.search(rest))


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
    return in_full(tree) and _complete_headers(tree)


def in_full(tree: str) -> bool:
    """Whether the driver read the whole window, and no dialog is in front of it."""
    return bool(_WHOLE.search(tree)) and unusable(window_state(tree)) is None


def _complete_headers(tree: str) -> bool:
    headers = [line for line in tree.splitlines() if not starts_with_number(line.lstrip("+~ \t"))]
    gaps = [line for line in headers if _PARTLY.search(line)]
    if not gaps:
        return True
    scopes = [match[1] for line in headers if (match := _WINDOW_SCOPE.fullmatch(line))]
    return len(scopes) == 1 and gaps == [f"Window {scopes[0]} tree partial: Only the parent of the requested node was not read."]


def _nowhere(tree: str, number: int) -> bool:
    return _listed(_NOWHERE, tree)(number)


def _listed(places: re.Pattern[str], tree: str) -> Callable[[int], bool]:
    spans = [(int(first), int(last or first)) for group in places.findall(tree) for first, last in _SPAN.findall(group)]
    return lambda number: any(first <= number <= last for first, last in spans)


def out_of_view(tree: str) -> Callable[[int], bool]:
    """Tells which elements the driver lists as outside the window or the part of a page that shows."""
    return _listed(_OUTSIDE, tree)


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


def button(tree: str, names: re.Pattern[str]) -> Control | None:
    """The one enabled button with one of these names, as ``plain`` has them. A link with such a name makes it uncertain."""
    found = _the_one(tree, lambda c: c.enabled and c.kind != "shown" and names.fullmatch(plain(c.name)) is not None)
    return found if found is not None and found.kind == "button" else None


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
