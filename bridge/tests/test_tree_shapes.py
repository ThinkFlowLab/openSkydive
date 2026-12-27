"""What the gate and run_plan read from each shape of a line (test_tree_lines.py's forms and the rows below) and from the
trees recorded from a real driver: the elements they find, element 10's labels, and whether a click on it asks."""

from pathlib import Path

import pytest

from openskydive_bridge.element_labels import same_element, tree_labels
from openskydive_bridge.gate import risky_element
from openskydive_bridge.tree_lines import elements_on

from .test_tree_lines import FORMS, HEAD, INSIDE

RECORDED = Path(__file__).parent / "fixtures"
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
    "a line inside a cell": (TABLE + "9 Bob | 11 | 12 C\n\t\t\t\tWithin cell 11:\n\t\t\t\t10 text Delete draft", "text Delete draft"),
    "a text like a heading": ("\tVisual records: button | button [elements 8]:\n\t\t9 text a | 10 text $5", "text $5"),
    "empty first cell, password": ("\t | 10 secure text field Code", "secure text field Code"),
}
CONTROL = "button Delete account"
SHAPES = {name: (line.replace("@", CONTROL), CONTROL) for name, line in (FORMS | INSIDE).items()} | CELLS
PAID = ["Paid", "link Paid"]
# The elements each shape shows besides the window, and element 10's labels.
READ = {
    "first on a line": ({10}, [CONTROL]),
    "a changed line": ({10}, [CONTROL]),
    "after a region's heading": ({10}, [f"top {CONTROL}", CONTROL]),
    "a field's heading": ({10}, [CONTROL]),
    "after a bar": ({9, 10}, [CONTROL]),
    "right-aligned column": ({9, 10}, [CONTROL]),
    "right-aligned first column": ({9, 10}, [CONTROL]),
    "empty cells before it": ({9, 10}, [CONTROL]),
    "numbered row, known column": ({9, 10}, [CONTROL]),
    "numbered row, first cell": ({9, 10}, [CONTROL]),
    "numbered row, unknown column": ({9, 10}, [CONTROL]),
    "logical row": ({9, 10}, [CONTROL]),
    "sparse logical row, first": ({9, 10}, [CONTROL]),
    "sparse logical row, later": ({9, 10}, [CONTROL]),
    "cell under a quoted column": ({10}, [CONTROL]),
    "cell on its own line": ({10}, [CONTROL]),
    "cell under a named column": ({10}, [CONTROL]),
    "record's entry": ({10}, [CONTROL]),
    "record's entry on its own line": ({10}, [CONTROL]),
    "the record itself": ({10}, [CONTROL]),
    "alike controls": ({3, 8, 9, 10, 11}, [CONTROL]),
    "a field on its heading's line": ({9}, []),
    "a field on its caption's line": ({9}, []),
    "cell with no column": ({9}, []),
    "outline row": ({8}, []),
    "record on one line": ({8, 11}, []),
    "inside another control": ({9}, []),
    "chain": ({8}, []),
    "chain of bare containers": ({7}, []),
    "single-column table row": ({3, 7, 8}, []),
    "table row of several columns": ({8, 9, 11}, []),
    "after quoted text": ({9}, []),
    "cell": ({9, 10, 11}, PAID),
    "padded cell": ({9, 10, 11}, PAID),
    "empty first cell": ({10, 11}, PAID),
    "padded empty first cell": ({10, 11}, PAID),
    "two empty cells": ({10}, ["Paid", "text Paid"]),
    "a bar in a text": ({9, 10, 11}, ["Paid"]),
    "a bar in quotes": ({9, 10, 11}, PAID),
    "a bar in quotes, padded": ({9, 10, 11}, PAID),
    "a state of its own": ({9, 10, 11}, ["(selected) Paid", "text (selected) Paid"]),
    "cells with their roles": ({9, 10}, ["text Delete draft"]),
    "second table": ({6, 7, 8, 9, 10}, ["Paid", "text Paid"]),
    "after the table": ({7, 8, 9, 10, 20}, ["button Open"]),
    "table row": ({8, 9, 10, 12}, PAID),
    "table row, a cell left out": ({8, 9, 10}, ["Paid"]),
    "a line inside a cell": ({8, 9, 10, 12}, ["text Delete draft"]),
    "a text like a heading": ({9, 10}, ["text $5"]),
    "empty first cell, password": ({10}, ["secure text field Code"]),
}


def tree_elements(tree: str) -> set[int]:
    return {element.number for line in tree.splitlines() for element in elements_on(line)}


@pytest.mark.parametrize("name", SHAPES)
def test_each_shape_of_a_line_is_read_as_listed(name):
    line, alone = SHAPES[name]
    elements, labels = READ[name]
    tree = f"{HEAD}{line}\n"
    shown = tree_labels(tree).get(10, [])
    assert (tree_elements(tree), shown) == (elements | {0}, labels)
    assert risky_element("\n".join(shown)) is (CONTROL in labels)  # asks for the delete button, and for no other
    # What the element's own read shows is the same element, but where only its name is known: the click is refused.
    assert not labels or same_element(shown, [alone]) is (labels != ["Paid"])


@pytest.mark.parametrize(("name", "missing", "last", "asked", "region"), [
    ("driver-8f79c0b/calculator.txt", set(), 38, {5}, None),
    ("driver-8f79c0b/calculator_typing.txt", {6, *range(39, 51)}, 51, {5}, None),
    ("driver-8f79c0b/chrome_form.txt", {22, 24, 26, *range(39, 44)}, 45, {30, 31}, None),
    ("driver-two-windows/front.txt", {22}, 48, set(), 20),
    ("driver-two-windows/other.txt", {*range(69), 79}, 86, set(), 77),
])
def test_each_recorded_tree_is_read_as_listed(name, missing, last, asked, region):
    tree = (RECORDED / name).read_text(encoding="utf-8")
    labels = tree_labels(tree)
    assert tree_elements(tree) == labels.keys() == set(range(last + 1)) - missing
    assert {number for number, words in labels.items() if risky_element("\n".join(words))} == asked
    if region is not None:
        assert labels[region] == ["left container Position: left", "container Position: left"]
