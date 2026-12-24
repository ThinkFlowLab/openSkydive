"""An on-screen keypad in a window's text, as one line that says it can be typed.

The driver lists a keypad as some thirty numbered buttons, and a model that is given them clicks them one by one, which
is slower than typing and presses wrong keys. Which buttons are a keypad is told by their shape alone: plain buttons
side by side, among them all ten digits and no larger number, which a row of floors, seats or grades has. No app is
named and no language is known.

The line has no element numbers, so they are kept from the model only while typing is the way in: a reply to anything
but typing that arrived, once the window's keypad was on one line, lists it in full. Only what the model reads
changes: the bridge's checks and the gate read the driver's own text.
"""

import json
import re

from .plan_runner import TEXT_NOT_SHOWN
from .plan_steps import TOOL as RUN_PLAN

_WINDOW = re.compile(r"Window (\d+)[:,].*")
_BUTTON = re.compile(r"\d+ button ([^|,(\"=][^|,(\"=]*|=)")  # a name only: a state or a value keeps the line whole
_DIGITS = frozenset("0123456789")
_LINE = 'on-screen keys, typed all at once with app.type_text("...", window={window}): {keys} (read again to click one)'


class ScreenKeys:
    """What one task's model has been shown of the keypads on the screen."""

    def __init__(self) -> None:
        self._on_one_line: set[str] = set()

    def forget(self) -> None:
        """A new task begins: its first look at a keypad is one line again."""
        self._on_one_line.clear()

    def show(self, parts: list[str], tool: str, arguments: object) -> list[str]:
        """The ``parts`` of a reply to ``tool``, each keypad on one line unless the model needs its numbers."""
        typed = _types(tool, arguments) and not any(TEXT_NOT_SHOWN.search(part) for part in parts)
        shown: set[str] = set()
        parts = [self._shorten(part, typed, shown) for part in parts]
        self._on_one_line |= shown
        return parts

    def _shorten(self, text: str, typed: bool, shown: set[str]) -> str:
        out, window, number = [], None, ""
        lines, at = text.split("\n"), 0
        while at < len(lines):
            header = _WINDOW.match(lines[at])
            if header:
                window, number = header[0], header[1]
            depth, end = _depth(lines[at]), at + 1
            while depth and end < len(lines) and _depth(lines[end]) == depth:
                end += 1
            group = lines[at:end]
            if window is not None and depth and (typed or window not in self._on_one_line):
                keypad = _keypad(group, depth, number)
                if keypad is not None:
                    group = keypad
                    shown.add(window)
            out += group
            at = end
        return "\n".join(out)


def _keypad(lines: list[str], depth: int, window: str) -> list[str] | None:
    """Lines of one depth, side by side in the tree, with their plain buttons on one line; None without a keypad."""
    rest, keys = [], []
    for line in lines:
        cells = [cell.strip() for cell in line.split("|")]  # the driver pads the cells of a grid, and leaves some empty
        found = [_BUTTON.fullmatch(cell) for cell in cells if cell]
        if found and all(found):
            keys += [match[1] for match in found]
        else:
            rest.append(line)
    if not _DIGITS <= set(keys) or any(len(key) > 1 and key.isdecimal() and int(key) for key in keys):
        return None
    return [*rest, "\t" * depth + _LINE.format(window=window, keys=", ".join(keys))]


def _types(tool: str, arguments: object) -> bool:
    """Whether the call typed text, as code or as a step of a plan."""
    if tool != RUN_PLAN:
        return "type_text" in str(arguments)
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return False
    steps = arguments.get("steps") if isinstance(arguments, dict) else None
    return any(isinstance(step, dict) and step.get("kind") == "type" for step in steps or ())


def _depth(line: str) -> int:
    return len(line) - len(line.lstrip("\t"))
