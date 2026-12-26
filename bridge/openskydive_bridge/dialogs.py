"""What a window says beside a button that only answers it: OK, Confirm, Yes, No, 确定, 是, 否.

Such a button names nothing by itself. What it does stands in the dialog's title and text, so the gate judges those
(``gate.risky_said``). Only a whole read tells: a read of one element, or of what changed, may leave the text out.
A Confirm or 确定 is asked about unless its dialog was read whole, says something, and nothing in it is hard to take back.
Each line is gone through a few times at most, and each dialog judged once, as a tree may be long.
"""

import re
from typing import NamedTuple

from .element_labels import _HEADER_START, _LISTED_ONLY, _PART, _TREE_LINE, _tree_labels, without_element_reads
from .gate import _PRICE, _role_and_name, answer, risky_element, risky_said, saves
from .tree_lines import LEAD, LEFT_OUT, elements_on

MAX_DIALOG = 60  # lines: a longer window without a dialog in it is a page or a document, which no OK of it answers
_MARK = re.compile(LEAD)
_TITLE = re.compile(r'"((?:[^"\\]|\\.)*)"')
_DIALOGS = frozenset({"dialog", "alert", "sheet", "window", "对话框"})
# What a person writes, picks or presses in a window is not what the window says.
_NOT_SAID = frozenset({
    "text field", "textfield", "text area", "search field", "secure text field", "edit", "editor", "document", "combo",
    "button", "push button", "toggle button", "close button", "minimize button", "zoom button", "menu button",
    "pop up button", "full screen button", "split", "link", "tab", "menu item", "menu bar item", "row", "cell", "list",
    "outline", "table", "checkbox", "check box", "radio", "radio button", "switch", "slider", "tree", "treeitem", "option",
    "按钮", "链接", "文本栏", "文本框", "安全文本栏", "文本区域", "搜索栏", "行", "单元格", "列表", "表格", "复选框", "单选按钮"})
_PICTURES = frozenset({"image", "img", "picture", "graphic", "icon", "canvas", "图像", "图片"})
_HOLDS = frozenset({"group", "container", "pane", "toolbar", "title", "menu", "scroll", "region", "组"})  # its name is no text
# The driver's own words about an element, after its text or on a line of their own.
_ABOUT = re.compile(r"(?:^\s*|, )(?:Help|URL|(?:Secondary )?Actions?|Placeholder|Position|Labels for): .*$")


class Shown(NamedTuple):
    words: str  # the element's role and name
    answers: str | None  # "confirm", "yes" or "no" for a button that only answers what its dialog says
    risky: bool  # whether pressing it agrees to something hard to take back, or it is not known what a Confirm does
    enter: bool  # whether Enter does, in the dialog around it


def shown_in(text: str) -> dict[int, Shown]:
    """Each element of the whole windows in this read. Not for the event loop, unless the text is short."""
    found: dict[int, Shown] = {}
    title, body, whole = "", [], False

    def close() -> None:
        if whole:
            found.update(_window(title, body))

    for line in without_element_reads(text).splitlines():
        if _TREE_LINE.match(line):
            if body:  # the next read's tree
                close()
                body = []
            whole = line.rstrip() == "Tree: full"
        elif (_PART.match(line) or _HEADER_START.match(line)) and not _LISTED_ONLY.search(line):
            close()
            quoted = _TITLE.search(line)
            title, body = quoted[1] if quoted else "", []
        elif not _LISTED_ONLY.search(line):
            body.append(line)
    close()
    return found


class _Line(NamedTuple):
    parent: int  # the line this one is under, 0 for the window
    said: str  # what the window says there
    dialog: bool
    written: str


def _window(title: str, body: list[str]) -> dict[int, Shown]:
    lines, place = [_Line(-1, title, True, title)], {}
    ends, under = [0], [(-1, 0)]  # each line's last one below it; the lines around the current one, by indent
    speaks = [False]  # whether something below the line is text
    for written in body:
        elements, indent = elements_on(written), len(_MARK.match(written)["tabs"])
        while len(under) > 1 and under[-1][0] >= indent and written.strip():
            under.pop()
        parent, at = under[-1][1], len(lines)
        roles = [_role_and_name(element.words) for element in elements]
        said = [_ABOUT.sub("", element.words.partition(" ")[2]) for element, (role, _) in zip(elements, roles, strict=True)
                if role not in _NOT_SAID] if elements else [_ABOUT.sub("", written.strip())]
        dialog = bool(indent) and any(role in _DIALOGS for role, _ in roles)
        lines.append(_Line(parent, "\n".join(said), dialog, written))
        ends.append(at)
        speaks.append(False)
        place.update((element.number, at) for element in elements)
        if any(said) and (not elements and not written.rstrip().endswith(":") or any(role not in _NOT_SAID | _DIALOGS | _PICTURES | _HOLDS for role, _ in roles)):
            while parent >= 0 and not speaks[parent]:
                speaks[parent] = True
                parent = lines[parent].parent
        if written.strip():
            under.append((indent, at))
    for at in range(len(lines) - 1, 0, -1):
        ends[lines[at].parent] = max(ends[lines[at].parent], ends[at])

    labels = {number: found.all() for number, found in _tree_labels("\n".join(body)).items()}
    answers = {number: next((w for w in words if answer(w)), None) for number, words in labels.items()}
    judged: dict[tuple[str, int], bool] = {}

    def around(at: int, speaking: bool) -> int:
        """The dialog around this line, or a closer part of it with text of its own."""
        at = lines[at].parent
        while at > 0 and not lines[at].dialog and not (speaking and speaks[at]):
            at = lines[at].parent
        return max(at, 0)

    def asks(kind: str, at: int) -> bool:
        if (kind, at) not in judged:
            judged[kind, at] = _asks(kind, lines, ends, at, speaks[at])
        return judged[kind, at]

    pressed = {around(place.get(number, 0), False) for number, words in labels.items()
               if answer(answers[number] or "") in ("yes", "confirm") or any(map(risky_element, words))}
    found = {}
    for number, words in labels.items():
        kind, at = answer(answers[number] or ""), place.get(number, 0)
        dialog = around(at, False)
        found[number] = Shown(answers[number] or words[-1], kind,
                              kind is not None and asks(kind, dialog if kind == "confirm" else around(at, True)),
                              dialog in pressed and asks("yes", dialog))
    return found


def _asks(kind: str, lines: list[_Line], ends: list[int], at: int, speaks: bool) -> bool:
    said, here, end = lines[at].said, at + 1, ends[at]
    while here <= end:
        if lines[here].dialog:  # another dialog inside this one speaks for itself
            here = ends[here]
        else:
            said += "\n" + lines[here].said
        here += 1
    if kind == "no":
        return saves(said)
    if kind == "yes":
        page = at == 0 and len(lines) > MAX_DIALOG
        return not page and (risky_said(said) or at > 0 and lines[at].dialog and bool(_PRICE.search(said)))
    # Also what it only shows, such as a warning in a field or a row, and what the window says around the dialog.
    written = "\n".join(line.written for line in lines[at:end + 1])
    outside = "\n".join(line.said for line in (*lines[:at], *lines[end + 1:]))
    return (not speaks or bool(LEFT_OUT.search("\n".join(line.written for line in lines))) or saves(written)
            or bool(_PRICE.search(written)) or risky_said(written) or risky_said(outside))
