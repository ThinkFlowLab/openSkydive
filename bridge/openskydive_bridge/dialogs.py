"""What a window says beside a button that only answers it: OK, Yes, No, 确定, 是, 否.

Such a button names nothing by itself. What it does stands in the dialog's title and text, so the gate judges those
(``gate.risky_said``). Only a whole read tells: a read of one element, or of what changed, may leave the text out.
Everything is read in one pass, and each dialog judged once, as a tree may be long and this runs on the event loop.
"""

import re
from typing import NamedTuple

from .element_labels import _HEADER_START, _LISTED_ONLY, _PART, _TREE_LINE, _tree_labels, without_element_reads
from .gate import _LISTED, _PRICE, _role_and_name, answer, risky_element, risky_said, saves
from .tree_lines import LEAD, elements_on

MAX_SAID = 2_000  # of one element's text
MAX_DIALOG = 60  # lines: a longer window without a dialog in it is a page or a document, which Enter does not answer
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
_BUTTON = re.compile(r"button|按钮")
# The driver's own words about an element, after its text or on a line of their own.
_ABOUT = re.compile(r"(?:^\s*|, )(?:Help|URL|(?:Secondary )?Actions?|Placeholder|Position|Labels for): .*$")


class Shown(NamedTuple):
    words: str  # the element's role and name
    answers: str | None  # "yes" or "no" for a button that only answers what its dialog says
    risky: bool  # whether pressing it agrees to something hard to take back
    enter: bool  # whether Enter does, in the dialog around it


def shown_in(text: str) -> dict[int, Shown]:
    """Each element of the whole windows in this read."""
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


def _window(title: str, body: list[str]) -> dict[int, Shown]:
    said: list[list[str]] = [[title]]  # of the window, and of each dialog in it
    inside: list[tuple[int, int]] = []  # (indent, dialog) around the current line
    place: dict[int, int] = {}  # the dialog each element is in
    for line in body:
        elements, indent = elements_on(line), len(_MARK.match(line)["tabs"])
        while inside and inside[-1][0] >= indent and line.strip():
            inside.pop()
        if not elements:
            said[inside[-1][1] if inside else 0].append(_ABOUT.sub("", line.strip())[:MAX_SAID])
        for element in elements:
            role, name = _role_and_name(element.words)
            if indent and role in _DIALOGS:
                inside.append((indent, len(said)))
                said.append([])
            dialog = place[element.number] = inside[-1][1] if inside else 0
            if role not in _NOT_SAID:
                said[dialog].append(_ABOUT.sub("", element.words.partition(" ")[2])[:MAX_SAID])
            elif _BUTTON.search(role) and _PRICE.search(name) and role not in _LISTED:
                said[dialog].append(name)  # "Rush +¥30" says that this window sells something
    texts = ["\n".join(lines) for lines in said]
    labels = {number: found.all() for number, found in _tree_labels("\n".join(body)).items()}
    answers = {number: next((w for w in words if answer(w)), None) for number, words in labels.items()}
    here = {place.get(number, 0) for number, words in answers.items() if words}
    agrees = {dialog for dialog, text in enumerate(texts) if risky_said(text)} if here or len(texts) > 1 else set()
    loses = {dialog for dialog in here if saves(texts[dialog])}
    pressed = {place.get(number, 0) for number, words in labels.items()
               if answer(answers[number] or "") == "yes" or any(map(risky_element, words))}
    entered = {dialog for dialog in agrees & pressed if dialog or len(body) <= MAX_DIALOG}
    found = {}
    for number, words in labels.items():
        dialog, said_by = place.get(number, 0), answers[number]
        kind = answer(said_by) if said_by else None
        found[number] = Shown(said_by or words[-1], kind, dialog in (loses if kind == "no" else agrees) and kind is not None,
                              dialog in entered)
    return found
