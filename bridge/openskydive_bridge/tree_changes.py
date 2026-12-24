"""How many lines two whole trees of an app differ by, beside the numbers a driver session gives its elements anew.

After a pause the driver's worker is new and so is every element number: the trees of an untouched window differ on
nearly every line. This tells that apart from an app that changed. It is only for what the model is told and for the
run log. Whether a plan may go on is ``plan_runner._changed``'s, for which a new number is a change.

The driver writes element numbers in many places (first on a line, ``[22 container]``, ``Selection [14]``,
``Menus unexpanded: 33–38``). So they are not cut out by pattern. Lines alike but for their numbers are paired, which
gives each old element its new number, and a number elsewhere may only have changed as its element's did. A number in
an app's own text must be the same, unless it stands where the driver writes a reference.
"""

import re
from collections import defaultdict
from itertools import chain, zip_longest

from .tree_lines import elements_on

MAX_SPAN = 5_000  # the most numbers read from one range ("5–7"): an app's text may hold any
_APP_ID = re.compile(r"computer\.app\([^()\n]*\)")  # another id of the same app in each driver session
_NUMBERS = re.compile(r"[0-9]+(?:(?:–|, )[0-9]+)*")  # a number, or a set of them: "5", "5–7, 9"
_RANGE = re.compile(r"([0-9]{1,8})–([0-9]{1,8})")
_NESTED = re.compile(r" \[([0-9]{1,8}) (?=[^\[\]]*\]$)")
_REFERS = re.compile(r"(?:\[|\belements? |\blabel |\bLabels for: )$")
_REFERS_WITHIN = len("Labels for: ") + 1


def changed_lines(before: str, after: str) -> int:
    """The lines that say something else, are gone or are new; a line replaced by another counts once."""
    was, now = _lines(before), _lines(after)
    waiting = defaultdict(list)
    for line in reversed(was):
        waiting[line.shape].append(line)
    pairs = [(waiting[line.shape].pop(), line) for line in now if waiting[line.shape]]
    renumbered: dict[str, str] = {}
    for old, new in pairs:
        if len(old.elements) == len(new.elements):
            for number, other in zip(old.elements, new.elements):
                renumbered.setdefault(number, other)
    _learn_nested(pairs, renumbered)
    count = max(len(was), len(now)) - len(pairs) + sum(not old.same(new, renumbered) for old, new in pairs)
    if count == 0:  # the same lines, in another order
        count = sum(old.shape != new.shape for old, new in zip_longest(was, now))
    return count


def _learn_nested(pairs: "list[tuple[_Line, _Line]]", renumbered: dict[str, str]) -> None:
    """An element shown only inside another's line (``23 link Download [22 container]``): its number is below the
    highest the tree shows, which an app's own "[300 items]" mostly is not."""
    highest = max(map(int, renumbered), default=0), max(map(int, renumbered.values()), default=0)
    for old, new in pairs:
        if len(old.nested) == len(new.nested):
            for number, other in zip(old.nested, new.nested):
                if int(number) < highest[0] and int(other) < highest[1]:
                    renumbered.setdefault(number, other)


class _Line:
    __slots__ = ("elements", "nested", "numbers", "shape")

    def __init__(self, line: str) -> None:
        line = _APP_ID.sub("computer.app()", line)
        elements = elements_on(line)
        self.elements = [str(element.number) for element in elements]
        self.nested = _NESTED.findall(line)
        starts = {element.at for element in elements if element.at is not None}
        # Each number, and whether it may stand for an element. All may on a line that shows no element of its own.
        self.numbers = [
            (number, not starts or found.start() in starts
             or _REFERS.search(line, max(0, found.start() - _REFERS_WITHIN), found.start()) is not None)
            for found in _NUMBERS.finditer(line) for number in _each(found[0])
        ]
        # The spaces that align columns go with the width of the numbers.
        self.shape = " ".join(_NUMBERS.sub("#", line).split())

    def same(self, new: "_Line", renumbered: dict[str, str]) -> bool:
        return len(self.numbers) == len(new.numbers) and all(
            number == other or (refers and renumbered.get(number) == other)
            for (number, refers), (other, _) in zip(self.numbers, new.numbers))


def _lines(tree: str) -> list[_Line]:
    return [_Line(line) for line in tree.splitlines()]


def _each(numbers: str) -> list[str]:
    """The numbers of a set, one by one; a range that is none, or too long, as it is written."""
    return list(chain.from_iterable(map(_span, numbers.split(", "))))


def _span(part: str) -> list[str]:
    found = _RANGE.fullmatch(part)
    if found is None:
        return [part]
    first, last = int(found[1]), int(found[2])
    return [str(number) for number in range(first, last + 1)] if 0 <= last - first < MAX_SPAN else [part]
