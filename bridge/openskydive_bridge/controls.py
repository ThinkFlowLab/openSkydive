"""What can be pressed in a window, read from the driver's tree of it, and which one of these has the name that was said."""

import json
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass

from .element_labels import own_words, tree_labels
from .plan_steps import tree_elements, unusable, window_state
from .tree_lines import starts_with_number

# As the driver writes the roles on each system, in the system's language where it leaves them so.
PRESSED = {
    "button": ("button", "push button", "pop up button", "pop-up button", "menu button", "toggle button", "split button", "按钮"),
    "link": ("link", "链接"),
    "tab": ("tab item", "page tab", "tab"),
    "checkbox": ("checkbox", "check box", "复选框"),
    "switch": ("toggle switch", "switch", "切换按钮", "开关按钮"),
    "radio": ("radio button", "单选按钮"),
}
# These only show or hold something: one with the name of a button does not make that button unclear.
SHOWN = (
    "text", "static text", "heading", "image", "icon", "container", "group", "region", "pane", "panel", "frame", "window",
    "standard window", "document", "document web", "web area", "html content", "scroll area", "section", "paragraph", "label", "tab group",
    "tab list", "page tab list", "文本", "静态文本", "标题", "图像", "滚动区", "html 内容",
)
FIELDS = ("text field", "text area", "text entry", "textfield", "文本栏", "文本框", "文本区域")
KINDS = {role: kind for kind, roles in PRESSED.items() for role in roles} | dict.fromkeys(SHOWN, "shown") | dict.fromkeys(FIELDS, "other")
# The words a person may add to a name, for each kind, and what else counts as one.
SAID = {
    "button": ("button", "按钮"), "link": ("link", "链接"), "tab": ("tab", "标签页", "选项卡", "标签"), "checkbox": ("checkbox", "check box", "复选框"),
}
LIKE = {"checkbox": {"checkbox", "switch"}}
_WORDS = re.compile(
    rf"(?:[\[(](?P<mark>[ x*-])[\])] )?(?P<role>{'|'.join(sorted(map(re.escape, KINDS), key=len, reverse=True))}|\S+)"
    r"(?= |$)(?: \((?P<states>[^()]*)\))?(?: (?P<name>.*))?", re.IGNORECASE | re.DOTALL)
_ATTRIBUTES = re.compile(r"(?:^|, )[A-Z][A-Za-z ]*: .*", re.DOTALL)
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
_OFF = frozenset({"disabled", "reported disabled", "hidden"})
_DROPPED = re.compile(r"""['"‘’“”«»「」『』.,:;!…·、。()\[\]{}\s]""")
_HYPHEN = re.compile(r"(?<=\w)[-‐‑–—_](?=\w)")
_WHOLE = re.compile(r"(?m)^Tree: full$")
_PARTLY = re.compile(r"\b(?:partial|incomplete|unavailable)\b")
_TOKEN = re.compile(r"[^\s()\[\]|/,:;·—–-]+")
_NO_SPACES = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
_MEMORY = re.compile(r" - [^-]+ - [\d.,]+ [KMG]B$")  # what a browser adds to the title of a tab now and then
# Linux says so of every window, for the application is an object beside it that a read does not follow. It says so too when it
# stops at 2000 objects.
_BESIDE = "tree partial: Related objects remain unread within this node/depth/time budget."
_SURELY_ALL = 1000
_JUMPS = re.compile(r", Secondary Actions: (?:.*, )?jump\b")
_NOWHERE = re.compile(r"(?m)^Window bounds of element \d+ .*?\bunknown: ([\d–, ]+)")
_SPAN = re.compile(r"(\d+)(?:–(\d+))?")


def plain(name: str) -> str:
    """A name as two are compared: without case, spaces, quotes, points, and hyphens between letters. A sign that may be all
    that tells two apart ("+", "C#") stays."""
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


def _control(number: int, words: str) -> Control | None:
    """One element from the words that the tree shows after its number."""
    line = _WORDS.fullmatch(own_words(words))
    if line is None:
        return None
    states = {state.strip() for state in (line["states"] or "").split(",")}
    on = {"x": True, "on": True, " ": False, "off": False}.get(line["mark"] or next(iter(states & {"on", "off"}), ""))
    kind, name = KINDS.get(line["role"].casefold(), "other"), _name(line["name"] or "")
    return Control(number, kind, _MEMORY.sub("", name) if kind == "tab" else name, not states & _OFF, on, "selected" in states,
                   kind == "link" and _JUMPS.search(words) is not None)


def _name(rest: str) -> str:
    if quoted := _QUOTED.match(rest):
        try:
            return json.loads(quoted[0])
        except ValueError:  # the app's own quotes, not the driver's
            return quoted[0]
    return _ATTRIBUTES.sub("", rest).strip()


def controls(tree: str) -> Iterator[Control]:
    """Every element of the tree, by the first of its lines whose role is known."""
    for number, lines in tree_labels(tree).items():
        read = [control for words in lines if (control := _control(number, words))]
        yield from sorted(read, key=lambda control: control.kind == "other")[:1]


def is_whole(tree: str) -> bool:
    """Whether the tree has the whole window, with no dialog in front of it. Only then is one match the only one."""
    said = [line for line in tree.splitlines() if not starts_with_number(line.lstrip("+~ \t"))]
    if any(line.endswith(_BESIDE) for line in said) and len(tree_elements(tree)) < _SURELY_ALL:
        said = [line for line in said if not line.endswith(_BESIDE)]
    return bool(_WHOLE.search(tree)) and not any(map(_PARTLY.search, said)) and unusable(window_state(tree)) is None


def _nowhere(tree: str) -> set[int]:
    """The elements that Windows gives no place: a part of the window that is hidden now."""
    spans = (_SPAN.findall(numbers) for numbers in _NOWHERE.findall(tree))
    return {number for span in spans for first, last in span for number in range(int(first), int(last or first) + 1)}


def _the_one(tree: str, found: list[Control]) -> Control | None:
    match found:
        case [Control(kind=kind) as control] if kind in PRESSED and is_whole(tree) and control.number not in _nowhere(tree):
            return control
    return None


def _has_name(control: Control, wanted: str, kind: str | None) -> bool:
    shown = plain(control.name)
    if control.kind == "other":  # with no kind said, a field or an unknown thing that ends in the name may be meant
        return kind is None and shown.endswith(wanted)
    if kind is None:
        return shown == wanted
    return shown == wanted and control.kind in LIKE.get(kind, {kind}) or shown in _with_kind(wanted, kind)


def _with_kind(wanted: str, kind: str) -> set[str]:
    """The name with the word for its kind, which may be a part of it ("Download button")."""
    return {wanted + plain(word) for word in SAID[kind]}


def named(tree: str, name: str, kind: str | None) -> Control | None:
    """The only enabled control with exactly this name, of this kind if one was said; None where there is none or it is not
    sure."""
    wanted = plain(name)
    return _the_one(tree, [c for c in controls(tree) if wanted and c.enabled and c.kind != "shown" and _has_name(c, wanted, kind)])


def _apart(text: str) -> str:
    """The words of a text, each as ``plain`` has it, with one space around each."""
    return f" {' '.join(filter(None, map(plain, _TOKEN.findall(text))))} "


def titled(tree: str, words: str, kind: str | None) -> Control | None:
    """The only tab whose title has these words, whole and next to each other. Characters of a language that writes no spaces
    may be anywhere in it."""
    said = _apart(words)
    inside = bool(_NO_SPACES.search(said))
    return _the_one(tree, [
        control for control in controls(tree) if said.strip() and control.kind == "tab" and control.enabled
        and (said in _apart(control.name) or inside and plain(words) in plain(control.name))])
