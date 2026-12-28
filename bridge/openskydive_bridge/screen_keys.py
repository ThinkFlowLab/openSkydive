"""An on-screen keypad in a window's text, as one line that says it can be typed.

The driver lists a keypad as some thirty numbered buttons, and a model that is given them clicks them one by one, which
is slower than typing and presses wrong keys. Which buttons are a keypad is told by their shape alone: plain buttons
side by side, among them all ten digits and no larger number, which a row of floors, seats or grades has. No app is
named and no language is known: a key named in words ("Seven", "Sieben") goes by the text drawn on it. The line lists only
names of one character: any other button beside them ("Pay now") stays as the driver wrote it.

The line has no element numbers, so they are kept from the model only while typing is the way in: a reply to anything
but typing that arrived, once the window's keypad was on one line, lists it in full. Only what the model reads
changes: the bridge's checks and the gate read the driver's own text.

A calculation typed without the key that works it out leaves its last number on the display, where a model takes it for
the answer. While a keypad's window shows that number, the reply says so. It does not say that the number is wrong: an
app may work sums out as they are typed, and 6-3 is 3.
"""

import json
import re

from .plan_runner import APP_NOW, TEXT_NOT_SHOWN
from .plan_steps import TOOL as RUN_PLAN

_WINDOW = re.compile(r"Window (\d+)[:,].*")
_BUTTON = re.compile(r"\d+ button ([^|,(\"=][^|,(\"=]*|=)")  # a name only: a state or a value keeps the line whole
# A key named in words ("button Seven, Visual label: 76"), and the text drawn on it, on the next line ("76 text 7").
_NAMED_KEY = re.compile(r"\d+ button [^|,(\"=\d]+, Visual label: (\d+)")
_DRAWN = re.compile(r"(\d+) text (?:\(read-only\) )?(\S+)")
_DIGITS = frozenset("0123456789")
_APP = re.compile(r"\('(application:\w+)'\)")
_ACTION = re.compile(r"^Action \[.*", re.M)
_TYPED = re.compile(r"""\btype_text\(\s*(?:text\s*=\s*)?(["'])((?:(?!\1)[^\\\n])*)\1""")
_SHOWN = re.compile(r"(?:\btext\b(?: \([a-z][^()|\n]*\))?|\bValue:)([^|\n]*)")  # not the state, as "(heading level 1)"
_NUMBER = r"\d+(?:[.,]\d+)*"
_OPEN = re.compile(rf"[a-zA-Z]?{_NUMBER}\s*[^\w\s.,=][^=\n]*?({_NUMBER})\s*")  # also after a C; no =
# A plan's line for a step: it ran, it did not run, or (neither group) that is not sure.
_STEP = re.compile(r"^(\d+)\. .*? -> (?:(ok\b|sent\b|ran, (?:and|but the check failed|but its check)\b)"
                   r"|((?i:not run\b)|shown to )|)", re.M)
_LINE = ('on-screen keys, typed all at once with app.type_text("...", window={window}) as the characters of a keyboard, '
         'such as + - * / =, not as these button names: {keys} (read again to click one)')
_UNFINISHED = ('\n\nNothing shows yet that "{typed}", typed last, was worked out: it did not end with = or Return, and '
               'the {number} in the window is the last number typed.')


class ScreenKeys:
    """What one task's model has been shown of the keypads on the screen."""

    def __init__(self) -> None:
        self._on_one_line: set[str] = set()
        self._unfinished: tuple[str, str] | None = None  # what was typed last on a keypad, and its last number

    def forget(self) -> None:
        """A new task begins: its first look at a keypad is one line again."""
        self._on_one_line.clear()
        self._unfinished = None

    def show(self, parts: list[str], tool: str, arguments: object) -> list[str]:
        """The ``parts`` of a reply to ``tool``, each keypad on one line unless the model needs its numbers."""
        typed = _types(tool, arguments) and not any(TEXT_NOT_SHOWN.search(part) for part in parts)
        shown: set[str] = set()
        parts = [self._shorten(part, typed, shown) for part in parts]
        self._on_one_line |= shown
        reply = "".join(parts)
        if tool == RUN_PLAN:
            acted, text = _typed_by_plan(arguments, reply)
        else:
            acted, text = typed or _ACTION.search(reply), _typed_by_code(arguments, reply) if typed else None
        if acted:  # else a look, or steps that did not run, which leave what was typed as it is
            self._unfinished = self._left_open(text, reply) if text else None
        if self._unfinished and self._shows(reply, self._unfinished[1]):
            parts[-1] += _UNFINISHED.format(typed=self._unfinished[0], number=self._unfinished[1])
        return parts

    def _left_open(self, text: str, reply: str) -> tuple[str, str] | None:
        """The end of what a call typed last, when it went to a keypad and nothing worked it out."""
        apps = {app for window in self._on_one_line for app in _APP.findall(window)}
        if apps.isdisjoint(_APP.findall(reply)):
            return None
        typed = re.split(r"[=\r\n]", text)[-1].strip()
        match = _OPEN.fullmatch(typed)
        return (typed, match[1]) if match else None

    def _shows(self, reply: str, number: str) -> bool:
        """Whether a keypad's window, or what the code printed of it, has a text whose one number is ``number``."""
        window = None
        for line in reply.split("\n"):
            header = _WINDOW.match(line)
            if header:
                window = header[0]
            if (window is None or window in self._on_one_line) and any(
                    [_plain(found) for found in re.findall(_NUMBER, text)] == [_plain(number)]
                    for text in _SHOWN.findall(line)):
                return True
        return False

    def _shorten(self, text: str, typed: bool, shown: set[str]) -> str:
        out, window, number = [], None, ""
        lines, at = text.split("\n"), 0
        while at < len(lines):
            header = _WINDOW.match(lines[at])
            if header:
                window, number = header[0], header[1]
            depth, entries = _depth(lines[at]), [_entry(lines, at)]
            end = at + len(entries[0][0])
            while depth and end < len(lines) and _depth(lines[end]) == depth:
                entries.append(_entry(lines, end))
                end += len(entries[-1][0])
            group = lines[at:end]
            if window is not None and depth and (typed or window not in self._on_one_line):
                keypad = _keypad(entries, depth, number)
                if keypad is not None:
                    group = keypad
                    shown.add(window)
            out += group
            at = end
        return "\n".join(out)


def _entry(lines: list[str], at: int) -> tuple[list[str], str | None]:
    """The line at ``at``, with the line of the text drawn on it and that text when it is a key named in words."""
    key = _NAMED_KEY.fullmatch(lines[at].strip())
    if key and at + 1 < len(lines) and _depth(lines[at + 1]) == _depth(lines[at]) + 1:
        drawn = _DRAWN.fullmatch(lines[at + 1].strip())
        if drawn and drawn[1] == key[1]:
            return lines[at:at + 2], drawn[2]
    return lines[at:at + 1], None


def _drawn_key(lines: list[str], drawn: str) -> tuple[list[str], list[str]]:
    """The lines to keep of a key named in words, and the name it goes by, if any."""
    # A letter may only stand for the name ("C" on Clear), and a symbol such as a tick is on no keyboard.
    if len(drawn) == 1 and (drawn.isalpha() or not drawn.isascii()):
        return lines, []
    return lines if len(drawn) > 1 else [], [drawn]


def _buttons(line: str, depth: int) -> tuple[list[str], list[str]]:
    """What to keep of a line once its one-character buttons are taken out, and the names of its buttons."""
    cells = [cell.strip() for cell in line.split("|")]  # the driver pads the cells of a grid, and leaves some empty
    found = [_BUTTON.fullmatch(cell) for cell in cells if cell]
    if not found or not all(found):
        return [line], []
    others = [match[0] for match in found if len(match[1]) > 1]
    names = [match[1] for match in found]
    if len(others) == len(found):
        return [line], names
    return ["\t" * depth + " | ".join(others)] if others else [], names


def _keypad(entries: list[tuple[list[str], str | None]], depth: int, window: str) -> list[str] | None:
    """Entries of one depth, side by side in the tree, with their one-character buttons on one line; None without a
    keypad."""
    rest, names = [], []
    for lines, drawn in entries:
        kept, named = _buttons(lines[0], depth) if drawn is None else _drawn_key(lines, drawn)
        rest += kept
        names += named
    keys = [name for name in names if len(name) == 1]
    if not _DIGITS <= set(keys) or any(len(name) > 1 and name.isdecimal() and int(name) for name in names):
        return None
    return [*rest, "\t" * depth + _LINE.format(window=window, keys=", ".join(keys))]


def _plain(number: str) -> str:
    return number.replace(",", "")


def _typed_by_plan(arguments: object, reply: str) -> tuple[bool, str | None]:
    """Whether a plan did anything, and the text it typed when that was the last thing it did. Only a step whose line
    says that it ran counts; None when a later one may have run too."""
    steps, acted, text = _steps(arguments), False, None
    for number, ran, kept_back in _STEP.findall(reply.split(APP_NOW)[0]):
        step = steps[int(number) - 1] if 0 < int(number) <= len(steps) else None
        if kept_back or not isinstance(step, dict) or step.get("kind") == "wait":
            continue
        acted, text = True, step.get("text") if ran and step.get("kind") == "type" else None
    return acted, text if isinstance(text, str) else None


def _typed_by_code(arguments: object, reply: str) -> str | None:
    """The text the code typed, when that was the last thing it did; None when it is not known."""
    actions = _ACTION.findall(reply)
    if not actions or "/ insert." not in actions[-1]:
        return None
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return None
    code = arguments.get("code") if isinstance(arguments, dict) else None
    calls = _TYPED.findall(code) if isinstance(code, str) else []
    return calls[-1][1] if calls and len(calls) == code.count("type_text(") else None


def _types(tool: str, arguments: object) -> bool:
    """Whether the call typed text, as code or as a step of a plan."""
    if tool != RUN_PLAN:
        return "type_text" in str(arguments)
    return any(isinstance(step, dict) and step.get("kind") == "type" for step in _steps(arguments))


def _steps(arguments: object) -> list:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return []
    steps = arguments.get("steps") if isinstance(arguments, dict) else None
    return steps if isinstance(steps, list) else []


def _depth(line: str) -> int:
    return len(line) - len(line.lstrip("\t"))
