"""Where the driver writes an element's number on a line of its tree, and the words that belong to it.

The one reader of a line for the gate's labels (element_labels.py) and for run_plan (plan_steps.py). The places are
those of the driver's writers (computer-use 8f79c0b and a42ba925, interaction/read/accessibility/src: render/geometric/
and line_layout.rs), after a line's mark and tabs:

- first on the line, or after a heading: ``5 button OK``, ``Region: 8 container``, ``Item:  Entry: 1 container``;
- after `` | ``, with or without the spaces that align a column: ``9 button 7 |  10 button 8``;
- in a numbered row: ``Row 1: C1 9 checkbox Rush | (column unknown) 10 button Delete``, ``Row 1: Price = 2 cell``,
  ``Row 1, Price = 2 cell``;
- inside such a part, after two spaces, `` ; ``, ``; ``, `` > ``, `` = ``, `` [`` or ``: ``: ``5 row Bob  6 button Delete``;
- as the heading's own: ``Item [element 10]: container Bob``, ``Elements [button Delete]: 5–7``.

A number at the start of a line, of a part between bars or of a cell is an element (``certain``). Inside a part it may also
be an app's own text ("Total: 5 items"), since the driver quotes only some of these separators in a text: the callers use
such a one to ask or refuse, or when what the model says about it agrees. Text the driver put in quotes holds no element.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import chain, islice

HEADING = r"[A-Za-z][A-Za-z ]*(?: \[(?P<role>[^\]\n]*)\])?: "  # "Region: ", "Toolbar: ", "Elements [button]: "
MAX_SHARED = 5_000  # the most numbers read from one line's set ("5–7, 9")
_START = re.compile(rf"[+~]?[ \t]*(?:{HEADING} *(?:Entry: )?(?=\d+ ))?")
_ROW = re.compile(r"[+~]?[ \t]*Row \d+(?:: |, .+? = (?=\d+ ))")
_PART = re.compile(r" *(\d+) (?=\S)")
_CELL = re.compile(r" *(?:(?!\d+ )(?:C\d+ |\(column unknown\) |.+? = ))?(\d+) (?=\S)")
_INSIDE = re.compile(r"(?: {2,}(?:Entry: )?| ; |; | > | = | \[|: )(?P<number>\d+)(?= \S)")
_TEXT_PART = re.compile(r", (?P<number>\d+)(?= \S)")  # "Text parts [static text]: 5 "a", 6 "b""
_LISTS_TEXT = re.compile(r"[+~]?[ \t]*(?:Text parts|Empty values) \[")
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
_RANGE = re.compile(r"(\d+)(?:–(\d+))?")
_ITEM = re.compile(r"[+~]?[ \t]*Item \[element (\d+)\]: (?=\S)")
_ALIKE = re.compile(r"[+~]?[ \t]*Elements \[(.+)\]: ([\d–, ]*\d)[ \t]*")
_SHARED_ROLE = re.compile(r"[+~]?[ \t]*Elements ([\d–, ]*\d) \[(.+)\][ \t]*")


@dataclass(frozen=True, slots=True)
class Element:
    number: int
    words: str  # what the line shows for it: up to the next bar, or inside a part up to the next number there
    certain: bool
    at: int | None  # where the number starts on the line; None when the line gives it in a heading or a set


def elements_on(line: str) -> list[Element]:
    """Every element a line of the tree shows, in order."""
    alike = _ALIKE.fullmatch(line)
    if alike:
        return [Element(number, alike[1], True, None) for number in _numbers(alike[2])]
    item = _ITEM.match(line)
    if item:
        return [Element(int(item[1]), line[item.end():], True, None), *_in_parts(line, item.end(), _PART)]
    row = _ROW.match(line)
    return list(_in_parts(line, (row or _START.match(line)).end(), _CELL if row else _PART))


def shared_roles(line: str) -> dict[int, str]:
    """The role a line gives to elements written without one further on: ``Elements 5–7 [container (clickable)]``."""
    shared = _SHARED_ROLE.fullmatch(line)
    return dict.fromkeys(_numbers(shared[1]), shared[2]) if shared else {}


def _numbers(refs: str) -> list[int]:
    ranges = (range(int(first), int(last or first) + 1) for first, last in _RANGE.findall(refs))
    return list(islice(chain.from_iterable(ranges), MAX_SHARED))


def _in_parts(line: str, start: int, first: re.Pattern[str]) -> Iterator[Element]:
    masked = _QUOTED.sub(lambda quoted: "_" * len(quoted[0]), line)
    separators = [_INSIDE, _TEXT_PART] if _LISTS_TEXT.match(line) else [_INSIDE]
    for part in line[start:].split(" | "):
        end = start + len(part)
        lead = first.match(line, start, end)
        if lead:
            yield Element(int(lead[1]), line[lead.end():end].rstrip(), masked[lead.start(1)] != "_", lead.start(1))
            start = lead.end() - 1  # the space after the number may begin the next separator
        inside = sorted((found.span("number"), found.start()) for separator in separators
                        for found in separator.finditer(masked, start, end))
        ends = [before for _, before in inside[1:]] + [end]
        for ((at, words_at), before), until in zip(inside, ends):
            if line.startswith(" [", before):
                until = _closed(masked, words_at, until)
            yield Element(int(line[at:words_at]), line[words_at:until].strip(), False, at)
        start = end + len(" | ")


def _closed(text: str, start: int, end: int) -> int:
    """Where the bracket open at ``start`` closes, or ``end``."""
    depth = 1
    for at in range(start, end):
        depth += (text[at] == "[") - (text[at] == "]")
        if depth == 0:
            return at
    return end
