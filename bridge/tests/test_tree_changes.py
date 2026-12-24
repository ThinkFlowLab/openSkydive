"""How many lines of two trees differ beside the element numbers of a new driver session."""

import time

import pytest

from openskydive_bridge.tree_changes import changed_lines

from .driver_fixtures import CALCULATOR, CHROME_FORM, LRM, calculator, new_session


@pytest.mark.parametrize("tree", [CALCULATOR, CHROME_FORM], ids=["calculator", "form"])
@pytest.mark.parametrize("by", [2, 100])
def test_a_new_session_of_the_same_window_changed_nothing(tree, by):
    again = new_session(tree, by)
    assert again != tree
    assert changed_lines(tree, again) == 0


@pytest.mark.parametrize("before, after, by, lines", [
    ("7", "5", 100, 1),
    ("7", "9", 2, 1),  # the value moved as far as the element numbers did
], ids=["another value", "by as much as the numbers"])
def test_another_value_is_a_change(before, after, by, lines):
    assert changed_lines(calculator(before), new_session(calculator(after), by)) == lines


@pytest.mark.parametrize("before, after, lines", [
    ("1 checkbox Rush (on)", "7 checkbox Rush (off)", 1),
    ("1 button Save\n2 button Delete", "7 button Save", 1),
    ("1 button Delete\n2 button Delete", "7 button Delete", 1),  # one of two alike is gone
    ("1 button Save", "7 button Save\n8 button Delete", 1),
    ("1 row Ann\n2 row Bob", "7 row Bob\n8 row Ann", 2),  # sorted another way
    ("1 text Total: 5 items", "8 text Total: 6 items", 1),
    ("1 text A\n2 text B\n3 text Total: 2 items", "2 text A\n3 text B\n4 text Total: 3 items", 1),
    ("Elements [button Delete]: 5–7", "Elements [button Delete]: 105–107", 0),
    ("Elements [button Delete]: 5–7", "Elements [button Delete]: 98–99, 101", 0),
    ("Elements [button Delete]: 5–7", "Elements [button Delete]: 105–106", 1),
    ("5 row Ann\n6 row Bob\nElements 5–6 [container (clickable)]",
     "8 row Ann\n9 row Bob\nElements 8–9 [container (clickable)]", 0),
    ("9 button 7  | 10 button 8", "99 button 7 | 100 button 8", 0),  # the spaces that align the columns
    ("4 field Name\n5 field Mail\nReported AX focus in window 0 at capture: element 4.",
     "6 field Name\n7 field Mail\nReported AX focus in window 0 at capture: element 7.", 1),  # the focus moved
    ("1 list Mail [300 items]", "8 list Mail [301 items]", 1),
    ('Window 0: "Mail | 325 unread"\n5 button Save', 'Window 0: "Mail | 326 unread"\n9 button Save', 1),
    ("1 button Save", "7 button Save\n" + "9" * 5000 + " x", 1),  # more digits than int() reads
    ("", "", 0),
])
def test_what_counts_as_a_change(before, after, lines):
    assert changed_lines(before, after) == lines


def test_a_new_id_of_the_app_alone_is_no_change():
    # Linux, 2026-12-24: after a pause the page's buttons kept their numbers and only the app's id was another.
    tree = """Window 0, App: "Chrome"; computer.app('application:{}').read(window=0).\n5 button Save"""
    assert changed_lines(tree.format("e92f"), tree.format("07ab")) == 0


def test_two_elements_alike_that_changed_places_are_not_told_apart():
    # The reason the model is told "no other difference was found", not "nothing else changed".
    assert changed_lines("1 button Delete\n2 button Delete", "2 button Delete\n1 button Delete") == 0


def test_a_large_tree_and_a_huge_range_in_an_app_s_text_take_no_time():
    rows = "".join(f"{n} row Invoice {n % 7}, {n} of 1–99999999 {LRM}\n" for n in range(20_000))
    started = time.monotonic()
    changed_lines(rows, new_session(rows, 5))
    changed_lines("1 text " + "9" * 100_000, "2 text " + "9, " * 100_000)
    assert time.monotonic() - started < 5


def test_many_ranges_in_an_app_s_text_take_no_time():
    line = "1 text " + ", ".join(["1–4999"] * 2000)
    started = time.monotonic()
    assert changed_lines(line, line.replace("1 text", "2 text")) == 0
    assert changed_lines(f"{line}\n" * 50, f"{line} x\n" * 50) == 50
    long = "Elements [x]: 1" + "0" * 4298 + "–" + "9" * 4299 + "\n"  # few numbers, each as long as int() reads
    for text in (long * 10, "Elements [x]: 1–4999\n" * 1000, " | ".join(['5 "a"'] * 10_000), '1 text ' + '" ' * 50_000):
        changed_lines(text, text + "x")
    assert time.monotonic() - started < 3
