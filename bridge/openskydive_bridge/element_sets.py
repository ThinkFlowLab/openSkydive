"""What a tree says about sets of elements ("Elements [button]: 5–7, 9"), worked out without counting out the numbers.

A line of a few characters can name thousands of numbers, and the next line the same ones again. Numbers that every set of
a tree has together, or none of them has, are told apart nowhere in it. So they are one unit here (``Units``), a set is a few runs of units,
and which units still need a label is kept as the bits of one integer. The work grows with the length of the text, not
with how many numbers its sets have. element_labels.py says what the labels are; tests hold it to the plain way.
"""

import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import cached_property
from typing import Generic, NamedTuple, TypeVar

from .read_ahead import go_on
from .tree_lines import MAX_DIGITS, Span

T = TypeVar("T")
_NUMBER = re.compile(rf"(?<!\d)\d{{1,{MAX_DIGITS}}}(?!\d)")
_KEEP_HELD = 8  # so many units found to have a label already: which have it is kept from then on


class TooMuch(Exception):
    """A text would take more work than any window's does (``Work``)."""


class Work:
    """What reading one tree has taken, in steps of some millionths of a second and some hundred bytes. How a text
    makes its reading long is up to whoever writes it: every loop counts here, so none goes on past ``most``."""

    def __init__(self, most: int):
        self._left, self._look_at = most, most

    def take(self, steps: int = 1) -> None:
        self._left -= steps
        if self._left < self._look_at:
            if self._left < 0:
                raise TooMuch
            self._look_at = self._left - 1_000
            go_on()


class Units:
    """The runs of numbers that no set of a text, and no number written in it, tells apart."""

    def __init__(self, text: str, spans: Iterable[Span]):
        starts = {int(number) for number in _NUMBER.findall(text)}
        starts |= {number + 1 for number in starts}
        sets = {*spans}
        for first, last in sets:
            starts |= {first, last + 1}
        self._starts = sorted(starts)
        self._in_set = bytearray(len(self._starts))
        end = 0
        for first, last in sorted(self.of(span) for span in sets):
            first = max(first, end)
            if last > first:
                self._in_set[first:last] = b"\1" * (last - first)
                end = last

    def of(self, span: Span) -> tuple[int, int]:
        """The units of these numbers: the first one, and the one after the last."""
        return bisect_left(self._starts, span[0]), bisect_left(self._starts, span[1] + 1)

    def at(self, number: int) -> int:
        """The unit that this number, written in the text, is by itself."""
        return bisect_left(self._starts, number)

    def around(self, number: int) -> int:
        return bisect_right(self._starts, number) - 1  # -1: below every number of the text

    def in_set(self, unit: int) -> bool:
        return self._in_set[unit] == 1

    def numbers(self, unit: int) -> range:
        return range(self._starts[unit], self._starts[unit + 1])


class Label(NamedTuple):
    """A label that a line gives the units from ``first`` to before ``end``."""

    first: int
    end: int
    words: str
    risky: bool


class Roles:
    """The role each unit was given last."""

    def __init__(self, work: Work):
        self._work = work
        self._starts, self._roles = [0], [""]  # each role goes for the units up to the next start
        self.changes = 0

    def give(self, first: int, end: int, role: str) -> None:
        after = self.of(end)
        low, high = bisect_left(self._starts, first), bisect_right(self._starts, end)
        self._work.take(1 + (len(self._starts) - low) // 5_000)  # what stands after it is moved
        self._starts[low:high], self._roles[low:high] = [first, end], [role, after]
        self.changes += 1

    def of(self, unit: int) -> str:
        return self._roles[bisect_right(self._starts, unit) - 1]

    def over(self, first: int, end: int) -> Iterator[tuple[int, int, str]]:
        """The runs of units with one role each, from ``first`` to before ``end``."""
        at = bisect_right(self._starts, first) - 1
        while first < end:
            until = min(end, self._starts[at + 1]) if at + 1 < len(self._starts) else end
            yield first, until, self._roles[at]
            first, at = until, at + 1


class Marked:
    """A set of units."""

    def __init__(self):
        self._bits = 0

    def copy(self) -> "Marked":
        copy = Marked()
        copy._bits = self._bits
        return copy

    def missing(self, first: int, end: int) -> int:
        """The units from ``first`` to before ``end`` that are not in it, as bits from ``first`` on."""
        return ~(self._bits >> first) & ((1 << (end - first)) - 1)

    def add(self, first: int, bits: int = 1) -> None:
        self._bits |= bits << first


def units_of(first: int, bits: int) -> Iterator[int]:
    written = bin(bits)[:1:-1]
    at = written.find("1")
    while at >= 0:
        yield first + at
        at = written.find("1", at + 1)


def first_labels(lines: Iterable[list[Label]], most: int, units: Units, work: Work, settled: Marked | None = None,
                 but: Mapping[int, object] | None = None) -> dict[int, list[str]]:
    """The first ``most`` different labels of each unit in these lines, but not for the units in ``but`` (of them, those
    that are in a set are in ``settled`` too)."""
    found: dict[int, list[str]] = {}
    settled, but = settled or Marked(), but or {}
    held: dict[str, Marked] = {}  # by label: units that have it, or need no more
    for line in lines:
        for first, end, words, _ in line:
            work.take()
            if end == first + 1:
                if first in but:
                    continue
                labels = found.setdefault(first, [])
                if len(labels) < most and words not in labels:
                    labels.append(words)
                    if len(labels) == most and units.in_set(first):
                        settled.add(first)
                continue
            wanting = settled.missing(first, end)
            if wanting and words in held:
                wanting &= held[words].missing(first, end)
            if not wanting:
                continue
            work.take(wanting.bit_count())
            had = 0
            full = 0
            for unit in units_of(first, wanting):
                labels = found.setdefault(unit, [])
                if words in labels:
                    had += 1
                    continue
                labels.append(words)
                if len(labels) == most:
                    full |= 1 << (unit - first)
            settled.add(first, full)
            if had >= _KEEP_HELD:
                held.setdefault(words, Marked()).add(first, wanting)
    return found


class InOrder:
    """The units a tree shows, in the order it first shows them."""

    def __init__(self, units: Units):
        self._units, self._marked = units, Marked()
        self.units: dict[int, None] = {}

    def show(self, first: int, end: int) -> None:
        if end == first + 1:
            if first not in self.units:
                self.units[first] = None
                if self._units.in_set(first):
                    self._marked.add(first)
        elif new := self._marked.missing(first, end):
            self.units.update(dict.fromkeys(units_of(first, new)))
            self._marked.add(first, new)


class OneByOne:
    """For a tree without large sets: each number is a unit."""

    @staticmethod
    def around(number: int) -> int:
        return number

    @staticmethod
    def numbers(unit: int) -> range:
        return range(unit, unit + 1)


class ByNumber(Mapping[int, T], Generic[T]):
    """What was found for each number, in the order the tree first shows them. It is kept by unit."""

    def __init__(self, units: Units | OneByOne, found: dict[int, T]):
        self._units, self._found = units, found

    def __getitem__(self, number: int) -> T:
        return self._found[self._units.around(number)]

    def __iter__(self) -> Iterator[int]:
        return (number for numbers, _ in self.together() for number in numbers)

    def __len__(self) -> int:
        return sum(len(numbers) for numbers, _ in self.together())

    def together(self) -> Iterator[tuple[range, T]]:
        """The numbers that have the same, run by run."""
        return ((self._units.numbers(unit), found) for unit, found in self._found.items())

    @cached_property
    def highest(self) -> int:
        return max((numbers[-1] for numbers, _ in self.together()), default=0)

    @cached_property
    def places(self) -> dict[int, int]:
        """Where each unit stands in the tree's order."""
        return {unit: at for at, unit in enumerate(self._found)}

    def last(self, most: int, wanted: Callable[[T], object]) -> list[int]:
        """The last ``most`` numbers that have what is wanted, the last one first."""
        last: list[int] = []
        for unit in reversed(self._found):
            if wanted(self._found[unit]):
                last += reversed(self._units.numbers(unit)[-(most - len(last)):])
                if len(last) == most:
                    break
        return last

    def in_order(self, numbers: Iterable[int]) -> list[int]:
        """Those of these numbers that the tree shows, in its order."""
        shown = ((self.places.get(self._units.around(number)), number) for number in {*numbers})
        return [number for _, number in sorted((at, number) for at, number in shown if at is not None)]
