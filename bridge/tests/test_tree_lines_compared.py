"""What tree_lines finds beyond a plain reader, which knows a number only first on a line, after a heading or after a bar.

Nothing the plain reader finds may be missing. Every difference is listed: a new one shows here first."""

import re
from pathlib import Path

import pytest

from openskydive_bridge.element_labels import same_element, tree_labels
from openskydive_bridge.gate import risky_element
from openskydive_bridge.plan_steps import tree_elements

from .test_tree_lines import FORMS, HEAD, INSIDE

HEADING = r"[A-Za-z][A-Za-z ]*(?: \[([^\]\n]*)\])?: "
NUMBER = re.compile(rf"(?:^\t*(?:{HEADING})?|\| )(\d+)(?= )")
RECORDED = {path.name: path.read_text(encoding="utf-8") for path in sorted(Path(__file__).parent.glob("fixtures/driver-*/*.txt"))}
VISUAL = "\tVisual records: text | link | text\n\t\t"
TABLE = "\t8 table\n\t\tRecords: Rows [row] | Date [text] | Price [link]\n\t\t\t"
# Rows of records: the lines, and what the driver's read of element 10 alone shows.
CELLS = {
    "cell": (VISUAL + "9 A | 10 Paid | 11 B", "link Paid"),
    "padded cell": (VISUAL + "9 A |   10 Paid | 11 B", "link Paid"),
    "empty first cell": (VISUAL + " | 10 Paid | 11 B", "link Paid"),
    "padded empty first cell": (VISUAL + "   |   10 Paid | 11 B", "link Paid"),
    "two empty cells": (VISUAL + " |  |  10 Paid", "text Paid"),
    "a bar in a text": (VISUAL + "9 a | b |  10 Paid | 11 c", "link Paid"),
    "a bar in quotes": (VISUAL + '9 "a | b" | 10 Paid | 11 C', "link Paid"),
    "a bar in quotes, padded": (VISUAL + '9 "a | b" |   10 Paid | 11 C', "link Paid"),
    "a state of its own": (VISUAL + " 10 (selected) Paid | 9 A | 11 B", "text (clickable, selected) Paid"),
    "cells with their roles": ("\tVisual records: Content 1 | Actions\n\t\t10 text Delete draft | 9 button Open", "text Delete draft"),
    "second table": (VISUAL + "9 A | 8 B | 7 C\n\tVisual records: link | text\n\t\t6 D |  10 Paid", "text Paid"),
    "after the table": (VISUAL + "9 A | 8 B | 7 C\n\t20 group More\n\t\t10 button Open", "button Open"),
    "table row": (TABLE + "9 Bob | 12 May | 10 Paid", "link Paid"),
    "table row, a cell left out": (TABLE + "9 Bob | 10 Paid", "link Paid"),
    "a text like a heading": ("\tVisual records: button | button [elements 8]:\n\t\t9 text a | 10 text $5", "text $5"),
    "empty first cell, password": ("\t | 10 secure text field Code", "secure text field Code"),
}
CONTROL = "button Delete account"
SHAPES = {name: (line.replace("@", CONTROL), CONTROL) for name, line in (FORMS | INSIDE).items()} | CELLS

# What differs for element 10 (``compared``); a shape that is not here gives the same with both readers.
DIFFERENCES = {
    **dict.fromkeys(["right-aligned column", "numbered row, known column", "numbered row, first cell", "numbered row, unknown column",
                     "sparse logical row, first", "sparse logical row, later", "cell under a quoted column", "cell on its own line",
                     "cell under a named column", "record's entry", "the record itself", "alike controls"], "found, asks"),
    **dict.fromkeys(["a changed line", "right-aligned first column", "padded cell", "padded empty first cell", "two empty cells",
                     "a bar in a text", "a bar in quotes, padded", "second table"], "found"),
    **dict.fromkeys(["after a region's heading", "cell", "a bar in quotes", "table row", "table row, a cell left out"], "not refused"),
    "a state of its own": "found, not refused",
}


def plain_numbers(tree: str) -> set[int]:
    parts = (part for line in tree.splitlines() for part in line.split(" | "))
    found = (NUMBER.match(part) or NUMBER.match("| " + part.lstrip("\t")) for part in parts)
    return {int(match[2]) for match in found if match}


def plain_labels(tree: str) -> dict[int, set[str]]:
    found: dict[int, set[str]] = {}
    headings: list[tuple[int, str]] = []
    for line in tree.splitlines():
        mark = re.match(r"^[+~]?( ?)(\t*)[ \t]*", line)
        indent, line = len(mark[2]), line[mark.end():]
        while line and headings and headings[-1][0] >= indent:
            headings.pop()
        if alone := re.match(rf"^{HEADING.rstrip()}\s*$", line):
            headings.append((indent, (alone[1] or "").strip()))
            continue
        heading = re.match(rf"^{HEADING}(?=\d+ )", line)
        role = (heading[1] or "") if heading else next((r for _, r in reversed(headings) if r), "")
        for part in (line[heading.end():] if heading else line).split(" | "):
            if match := re.match(r"^(\d+) (\S.*)$", part):
                words = match[2].rstrip()
                found.setdefault(int(match[1]), set()).update(({f"{role} {words}"} if role else set()) | (set() if heading and role else {words}))
    return found


def compared(tree: str, alone: str) -> str:
    """What differs for element 10: whether run_plan finds it, the gate asks by the tree, and a click on it is refused."""
    before, now = plain_labels(tree).get(10, set()), tree_labels(tree).get(10, [])
    differs = {"found": (10 in plain_numbers(tree), 10 in tree_elements(tree)),
               "asks": (risky_element("\n".join(before)), risky_element("\n".join(now))),
               "refused": tuple(bool(words) and not same_element(list(words), [alone]) for words in (before, now))}
    return ", ".join(name if is_now else f"not {name}" for name, (was, is_now) in differs.items() if was != is_now)


def test_the_list_is_whole():
    differs = {name: compared(f"{HEAD}{line}\n", alone) for name, (line, alone) in SHAPES.items()}
    assert {name: what for name, what in differs.items() if what} == DIFFERENCES


@pytest.mark.parametrize("tree", [f"{HEAD}{line}\n" for line, _ in SHAPES.values()] + list(RECORDED.values()))
def test_nothing_the_plain_reader_finds_is_missing(tree):
    labels = tree_labels(tree)
    assert plain_numbers(tree) <= tree_elements(tree)
    assert all(words <= set(labels.get(number, ())) for number, words in plain_labels(tree).items())


@pytest.mark.parametrize("name", RECORDED)
def test_a_recorded_tree_differs_only_by_the_place_of_a_region(name):
    tree = RECORDED[name]
    before, now = plain_labels(tree), tree_labels(tree)
    assert tree_elements(tree) == plain_numbers(tree) and now.keys() == before.keys()
    new = {number: sorted(set(words) - before[number]) for number, words in now.items() if set(words) - before[number]}
    assert new == {"front.txt": {20: ["container Position: left"]}, "other.txt": {77: ["container Position: left"]}}.get(name, {})
    assert not any(risky_element("\n".join(words)) for words in new.values())
