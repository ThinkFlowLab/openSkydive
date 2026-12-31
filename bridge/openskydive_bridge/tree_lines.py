"""Where the driver writes an element's number on a line of its tree, and the words that belong to it.

The one reader of a line for the gate's labels (element_labels.py) and for run_plan (plan_steps.py). The places are
those of the driver's writers (computer-use 8f79c0b and a42ba925, interaction/read/accessibility/src: render/geometric/
and line_layout.rs), after a line's mark and tabs:

- first on the line, or after a heading: ``5 button OK``, ``Region: 8 container``, ``Item:  Entry: 1 container``;
- after `` | ``, with or without the spaces that align a column: ``9 button 7 |  10 button 8``;
- in a numbered row: ``Row 1: C1 9 checkbox Rush | (column unknown) 10 button Delete``, ``Row 1: Price = 2 cell``,
  ``Row 1, Price = 2 cell``;
- as the heading's own: ``Item [element 10]: container Bob``, ``Elements [button Delete]: 5–7``.

Not read: a number further inside a part (``5 row Bob  6 button Delete``, ``9 text Account: 10 button Send``). An app's own
text looks the same there ("Total: 5 items"), so only the driver's read of the element itself can tell (element_check.py).
Every pattern reads a line once: it runs on the event loop, and an app's text may be long.
"""

import re
from bisect import bisect
from collections.abc import Iterator
from dataclasses import dataclass
from typing import NamedTuple

HEADING = r"[A-Za-z][A-Za-z ]*(?: \[(?P<role>[^\]\n]*)\])?: "  # "Region: ", "Toolbar: ", "Elements [button]: "
MAX_SHARED = 5_000  # the most numbers read from one line's set ("5–7, 9")
MAX_DIGITS = 20  # a longer row of digits is no element's number, and int() refuses one of thousands
# A line's mark, its tabs, and the spaces that align its first cell: not the one before the bar of an empty first cell.
LEAD = r"[+~]?(?: (?=\t))?(?P<tabs>\t*)(?:[ \t]*(?!\|))?"
_START = re.compile(rf"{LEAD}(?:{HEADING} {{0,4}}(?:Entry: )?(?=\d+ ))?")
_ROW = re.compile(r"[+~]?[ \t]*Row \d+(?:: |, .+? = (?=\d+ ))")
_PAD = " {0,4}"  # the most the driver aligns a column by (render/geometric.rs compact_grid)
_PART = re.compile(rf"{_PAD}(\d{{1,{MAX_DIGITS}}}) (?=\S)")
_CELL = re.compile(rf"{_PAD}(?:(?!\d+ )(?:C\d+ |\(column unknown\) |\S.*? = ))?(\d{{1,{MAX_DIGITS}}}) (?=\S)")
_RANGE = re.compile(rf"(?<!\d)(\d{{1,{MAX_DIGITS}}})(?!\d)(?:–(\d{{1,{MAX_DIGITS}}})(?!\d))?")
_ITEM = re.compile(r"[+~]?[ \t]*Item \[element (\d{1,20})\]: (?=\S)")
_ALIKE = re.compile(r"[+~]?[ \t]*Elements \[(.+)\]: ([\d–, ]*\d)")
_SHARED_ROLE = re.compile(r"[+~]?[ \t]*Elements ([\d–, ]*\d) \[(.+)\]")
_RECORDS = re.compile(r"(Visual records|Visible records|Records): (\S.*[^:\s])")
_COLUMN_ROLE = re.compile(r" \[([^\[\],]*)(?:,[^\[\]]*)?\]$")
_NO_ROLE = re.compile(r"Actions|Content \d+")  # how the driver heads a column whose cells have their own roles
_STATES = re.compile(r" \([^()]*\)$")
_QUOTED = re.compile(r'(?<!\S)"(?:[^"\\]|\\.)*"')
_BAR = re.compile(r" \| ")
PICTURES = re.compile(r"\n\n\d+ image\(s\) attached as multimodal input\.$", re.M)


Span = tuple[int, int]  # the first and the last number of a run


class Alike(NamedTuple):
    """Elements that a line names together: "Elements [button Delete]: 5–7", "Elements 5–7 [container]"."""

    words: str
    spans: list[Span]  # in the line's order, MAX_SHARED numbers at most

    def numbers(self) -> Iterator[int]:
        return (number for first, last in self.spans for number in range(first, last + 1))

    def __contains__(self, number: object) -> bool:
        return any(first <= number <= last for first, last in self.spans)


class Element(NamedTuple):
    number: int
    words: str  # what the line shows after its number, up to the next bar
    at: int | None  # where the number starts on the line; None when the line gives it in a heading or a set


def starts_with_number(line: str) -> bool:
    return "0" <= line[:1] <= "9"


def alike_on(line: str) -> Alike | None:
    """The elements of a line that names several together and says of all of them the same. Such a line shows no other."""
    alike = _ALIKE.fullmatch(line.rstrip())
    return Alike(alike[1], _spans(alike[2])) if alike else None


def elements_on(line: str) -> list[Element]:
    """Every element a line of the tree shows, in order. Those that a line names together may be thousands, on each of many
    lines: what goes through a whole tree looks at ``alike_on`` first."""
    line = line.rstrip()
    if starts_with_number(line):  # most lines, without their mark and tabs: no heading or row starts so
        return _in_parts(line + " ", 0, _PART)
    if alike := alike_on(line):
        return [Element(number, alike.words, None) for number in alike.numbers()]
    # A row's last cells can be empty ("30 button Subtract   | "): the bar's space again, so that it still parts them.
    parted = line + " "
    item = _ITEM.match(line)
    if item:
        return [Element(int(item[1]), line[item.end():], None), *_in_parts(parted, item.end(), _PART)]
    row = _ROW.match(line)
    return _in_parts(parted, (row or _START.match(line)).end(), _CELL if row else _PART)


@dataclass(frozen=True, slots=True)
class Columns:
    """The roles a heading gives the cells of the rows under it, which are then written without one ("10 Paid")."""

    roles: list[str]  # empty for a column whose cells have their own
    depth: int  # how much deeper than the heading its rows are, at most

    def cells(self, line: str, deeper: int, elements: list[Element]) -> Iterator[tuple[Element, str]]:
        """Each cell of a line, which shows these ``elements``, with its column's role; none on a line with another number of columns, such as one inside a cell."""
        bars = [bar.start() for bar in _BAR.finditer(_QUOTED.sub(lambda text: "_" * len(text[0]), line))]
        if deeper <= self.depth and len(bars) + 1 == len(self.roles):
            for element in elements:
                if element.at is not None and (role := self.roles[bisect(bars, element.at)]):
                    yield element, role


def columns_of(line: str) -> Columns | None:
    """What a heading of records says: ``Visual records: text | Actions``, ``Records: Rows [row] | Price [text]``."""
    heading = _RECORDS.fullmatch(line.rstrip())
    if heading is None:
        return None
    columns = heading[2].split(" | ")
    if heading[1] == "Visual records":
        return Columns(["" if _NO_ROLE.fullmatch(role) else _STATES.sub("", role) for role in columns], 1)
    roles = (_COLUMN_ROLE.search(column) for column in columns)
    return Columns([_STATES.sub("", role[1]) if role else "" for role in roles], 2)


def pieces_on(line: str) -> tuple[str, list[tuple[int, str]]]:
    """The heading of a line, and each element that it shows by itself with all that stands from there to the next one:
    ``Row 1: ``, ``9 checkbox Rush | none``, ``(column unknown) 10 button Delete``."""
    line = line.rstrip()
    elements = by_themselves_on(line)
    if starts_with_number(line) or _ITEM.match(line):
        head = 0
    else:
        head = (_ROW.match(line) or _START.match(line)).end()
    starts = []
    for one in elements:
        split = -1 if one.at is None else line.rfind(" | ", head, one.at)
        starts.append(0 if one.at is None else head if split < 0 else split + len(" | "))
    return line[:head], [(one.number, line[start:end].strip().removesuffix(" |")) for one, start, end in zip(
        elements, starts, [*(start - len(" | ") for start in starts[1:]), len(line)])]


def by_themselves_on(line: str) -> list[Element]:
    """The elements that a line does not only name together with others."""
    return [] if alike_on(line) else elements_on(line)


def words_on(line: str) -> list[str]:
    """The words of each element on a line, once for those it names together."""
    alike = alike_on(line)
    if alike is None:
        return [element.words for element in elements_on(line)]
    return [alike.words] if alike.spans else []


def shared_role(line: str) -> Alike | None:
    """The role a line gives to elements written without one further on: ``Elements 5–7 [container (clickable)]``."""
    shared = _SHARED_ROLE.fullmatch(line.rstrip())
    return Alike(shared[2], _spans(shared[1])) if shared else None


def _spans(refs: str) -> list[Span]:
    spans, left = [], MAX_SHARED
    for found in _RANGE.finditer(refs):
        first = int(found[1])
        last = min(int(found[2] or first), first + left - 1)
        if last >= first:
            spans.append((first, last))
            left -= last - first + 1
            if not left:
                break
    return spans


def _in_parts(line: str, start: int, first: re.Pattern[str]) -> list[Element]:
    found = []
    for part in line[start:].split(" | "):
        lead = first.match(part)
        if lead:
            found.append(Element(int(lead[1]), part[lead.end():].rstrip(), start + lead.start(1)))
        start += len(part) + len(" | ")
    return found
