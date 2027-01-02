"""Whether an app is still as the model last saw it, asked before the first input to it after a pause.

A pause between calls keeps the driver's worker, and with it the model's element numbers (code_loop.Worker.hold). While
the run was paused the person may have typed, moved the caret or closed the window, and the model knows of none of that. So
the bridge reads the window once, and the step runs only if this read says what the model's own read said. Whatever cannot be
compared (a read that gave only what changed, another window, a click at a point) counts as changed: the step does not
run, and the model gets the window as it is.
"""

import ast
import re
from collections import Counter
from dataclasses import dataclass

from .app_bindings import resolve
from .element_sets import TooMuch
from .plan_steps import Step, surprise, tree_words, window_state

CHANGED = ("Not run: the user paused the task after you last read this app, and it is not as it was then, or openSkydive "
           "cannot tell. Decide from the app as it is now.")
UNSEEN = ("Not run: the user paused the task after you last read this app, so it may not be as it was. Bind the app "
          "again (app = computer.app(...)), read it with app.read(full=True) and decide from what it shows then.")
READ_NOW = ("\n(openSkydive read the window for you now, and ran nothing of the call. Check in it what was done already, "
            "then write the remaining steps.)\n\n")

_WINDOW = re.compile(r"^Window (\d+)\b.*\bApp: ")
_WINDOW_GIVEN = re.compile(r"\bwindow\s*=\s*(\d+)?")
# How and why a read was made, not what the app shows. Which window is current is compared on its own (``surprise``).
_ABOUT_THE_READ = re.compile(r"(?:Tree|AX|Launch|Reported input window|Current window|Observation preparation|Image):"
                             r"|Image point for window=|Image \d+\.\d+|Captured details available\.|\d+ image\(s\) attached")
_AT_A_POINT = frozenset({"click", "double_click", "right_click", "drag", "begin_drag", "drag_point", "move_to",
                         "move_and_observe"})


@dataclass(frozen=True)
class Seen:
    """What the model was last given of an app."""

    tree: str  # its window's whole tree, from the line that names the window; "" when it was given no such tree
    holds: int  # how often the run had been held when that was read
    shown: bool = True  # a window of it was read, whole or not; False: it only ever listed its windows


@dataclass(frozen=True)
class Aims:
    """What of a window a step acts on. ``known`` is False when that cannot be told, or is a point in a picture."""

    windows: frozenset[int] = frozenset()
    elements: frozenset[int] = frozenset()
    known: bool = True


def whole_window(text: str, blocks: list | None = None) -> str:
    """The one whole tree in a result, from the line that names its window and app, or "". ``blocks``: the result's texts as the
    driver sent them; what the model's code printed is then not taken for a part of the tree."""
    found = [block for block in ([text] if blocks is None else blocks) if re.search(r"^Tree: full\b", block, re.M)]
    if len(found) != 1 or len(re.findall(r"^Tree: ", found[0], re.M)) != 1:
        return ""
    lines = found[0].splitlines()
    start = next((n for n, line in enumerate(lines) if _WINDOW.match(line)), None)
    return "" if start is None else "\n".join(lines[start:]).rstrip()


def same_window(before: str, now: str) -> bool:
    """Whether two whole trees of one driver session say the same. The order of the elements may differ: a Calculator just
    opened lists its keys in another order a moment later, under the same numbers."""
    try:
        return (bool(before and now) and _lines(before) == _lines(now) and tree_words(before) == tree_words(now)
                and surprise(window_state(before), window_state(now)) is None)
    except TooMuch:
        return False


def _lines(tree: str) -> Counter:
    return Counter(line.rstrip() for line in tree.splitlines() if line.strip() and not _ABOUT_THE_READ.match(line))


def covers(tree: str, aims: Aims) -> bool:
    """Whether the tree is of the window the step acts on, and shows each element it names."""
    window = _WINDOW.match(tree)
    try:
        return (window is not None and aims.known and aims.windows <= {int(window[1])}
                and aims.elements <= tree_words(tree).keys())
    except TooMuch:
        return False


def aims_of(code: str, names: dict | None = None) -> Aims:
    """What a computer_use call acts on; ``names``: what earlier calls left (app_bindings)."""
    found = resolve(code, names)
    windows = _WINDOW_GIVEN.findall(code)
    known = not (found.unresolved or found.earlier or found.aims) and all(windows) and not _at_a_point(code)
    return Aims(frozenset(map(int, filter(None, windows))), frozenset(e.number for e in found.elements), known)


def _at_a_point(code: str) -> bool:
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True
    return any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _AT_A_POINT
               and (node.args or node.keywords) for node in nodes)


def aims_of_plan(steps: tuple[Step, ...]) -> Aims:
    return Aims(frozenset(s.window for s in steps if s.window is not None),
                frozenset(s.element for s in steps if s.element is not None), all(s.at is None for s in steps))
