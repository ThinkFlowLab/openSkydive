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

An app's own text can hold a number after one of the separators inside a part ("Total: 5 items"), so an element there is
``certain`` only when a role this module knows follows. Text the driver put in quotes holds no element.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import chain, islice
from typing import NamedTuple

HEADING = r"[A-Za-z][A-Za-z ]*(?: \[(?P<role>[^\]\n]*)\])?: "  # "Region: ", "Toolbar: ", "Elements [button]: "
MAX_SHARED = 5_000  # the most numbers read from one line's set ("5–7, 9")
_START = re.compile(rf"[+~]?[ \t]*(?:{HEADING} *(?:Entry: )?(?=\d+ ))?")
_ROW = re.compile(r"[+~]?[ \t]*Row \d+(?:: |, .+? = (?=\d+ ))")
_PART = re.compile(r" *(\d+) (?=\S)")
_CELL = re.compile(r" *(?:(?!\d+ )(?:C\d+ |\(column unknown\) |.+? = ))?(\d+) (?=\S)")
_ROLE = (
    r"(?:\[[ xX✓-]?\] |\([ *]\) )?(?:\([a-z ,-]+\) )?"
    r"(?:(?:push |radio |toggle |menu |pop ?up |pop up |close |minimize |zoom |full screen |split )?button|link|"
    r"check ?box|tick box|switch|toggle|tab|(?:secure |static )?text|search field|combo box|menu|slider|stepper|"
    r"incrementor|spinner|image|heading|container|group|(?:list )?item|list|row|cell|column|outline|table|toolbar|"
    r"scroll area|web area|disclosure triangle|"
    r"按钮|\S{1,4}按钮|链接|复选框|安全文本栏|搜索栏|(?:静态)?文本\S{0,3}|标题|菜单项?|图像|行|单元格|列表|表格|滑块|标签页?)(?![A-Za-z])"
)
_INSIDE = re.compile(rf"(?: {{2,}}(?:Entry: )?| ; |; | > | = | \[|: )(?P<number>\d+)(?= (?:(?P<role>{_ROLE})|\S))")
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
    words: str  # its own words, up to the next element on the line
    part: str  # everything after its number up to the next " | "
    certain: bool
    at: int | None  # where the number starts on the line; None when the line gives it in a heading or a set


def elements_on(line: str) -> list[Element]:
    """Every element a line of the tree shows, in order."""
    alike = _ALIKE.fullmatch(line)
    if alike:
        return [Element(number, alike[1], alike[1], True, None) for number in _numbers(alike[2])]
    item = _ITEM.match(line)
    if item:
        rest = line[item.end():]
        return [Element(int(item[1]), rest.split("  ")[0], rest, True, None), *_in_parts(line, item.end(), _PART)]
    row = _ROW.match(line)
    return list(_in_parts(line, (row or _START.match(line)).end(), _CELL if row else _PART))


def shared_roles(line: str) -> dict[int, str]:
    """The role a line gives to elements written without one further on: ``Elements 5–7 [container (clickable)]``."""
    shared = _SHARED_ROLE.fullmatch(line)
    return dict.fromkeys(_numbers(shared[1]), shared[2]) if shared else {}


def _numbers(refs: str) -> list[int]:
    ranges = (range(int(first), int(last or first) + 1) for first, last in _RANGE.findall(refs))
    return list(islice(chain.from_iterable(ranges), MAX_SHARED))


class _Start(NamedTuple):
    """Where one element starts on the line."""

    number: int
    words: int
    before: int  # where what separates it from the element before starts
    certain: bool
    nested: bool  # in brackets inside another element's words


def _in_parts(line: str, start: int, first: re.Pattern[str]) -> Iterator[Element]:
    masked = _QUOTED.sub(lambda quoted: "_" * len(quoted[0]), line)
    for part in line[start:].split(" | "):
        end = start + len(part)
        starts = sorted(_starts(line, masked, start, end, first))
        for at in starts:
            until = _closed(masked, at.words, end) if at.nested else min(
                (later.before for later in starts if later > at and later.certain and not later.nested), default=end)
            yield Element(int(line[at.number:at.words]), line[at.words:until].rstrip(), line[at.words:end], at.certain,
                          at.number)
        start = end + len(" | ")


def _starts(line: str, masked: str, start: int, end: int, first: re.Pattern[str]) -> Iterator[_Start]:
    lead = first.match(line, start, end)
    if lead:
        yield _Start(lead.start(1), lead.end(), start, masked[lead.start(1)] != "_", False)
        start = lead.end() - 1  # the space after the number may begin the next separator
    for m in _INSIDE.finditer(masked, start, end):
        yield _Start(m.start("number"), m.end() + 1, m.start(), m["role"] is not None, m[0].startswith(" ["))
    if _LISTS_TEXT.match(line):
        for m in _TEXT_PART.finditer(masked, start, end):
            yield _Start(m.start("number"), m.end() + 1, m.start(), True, False)


def _closed(text: str, start: int, end: int) -> int:
    """Where the bracket open at ``start`` closes, or ``end``."""
    depth = 1
    for at in range(start, end):
        depth += (text[at] == "[") - (text[at] == "]")
        if depth == 0:
            return at
    return end
