"""Every form in which the driver writes an element on a line of its tree (see tree_lines.py), read by the gate and run_plan."""

import time

import pytest

from openskydive_bridge.element_labels import ElementLabels, same_element, tree_labels
from openskydive_bridge.gate import needs_confirmation
from openskydive_bridge.plan_runner import PlanRun, Reply
from openskydive_bridge.plan_steps import (
    InvalidStep,
    count_shown,
    element_line,
    has_secret_field,
    is_secret_field,
    is_toggle,
    read_plan,
    words_of,
)
from openskydive_bridge.tree_lines import Element, elements_on, pieces_on, shared_role

from .test_plan_runner import instant, press
from .test_plan_runner import plan as calculator_plan
from .test_plan_target_check import Changing
from .test_session import Overlay, Scripted

# Element 10 is what each test puts at @; the writer of the form is named beside it.
FORMS = {
    "first on a line": "\t10 @",
    "a changed line": "~\t\t10 @",
    "after a region's heading": "\tToolbar [top]: 10 @",
    "a field's heading": "\tField: 10 @",  # geometric.rs write_field_heading
    "after a bar": "\t9 text Rush | 10 @",
    "right-aligned column": "\t9 text Rush |   10 @",  # geometric.rs compact_grid
    "right-aligned first column": "\t  10 @ | 9 text Rush",
    "empty cells before it": "\t9 text Rush |  |  | 10 @",
    "numbered row, known column": "\tRow 1: C1 9 [ ] checkbox Rush | C2 10 @",  # inline.rs numbered_row
    "numbered row, first cell": "\tRow 1: C1 10 @ | C3 9 text Rush",
    "numbered row, unknown column": "\tRow 1: C1 9 [ ] checkbox Rush | (column unknown) 10 @",
    "logical row": "\tRow 3: 9 cell Rush | 10 @",  # geometric.rs write_records
    "sparse logical row, first": "\tRow 1: Column 1 = 10 @ | Column 3 = 9 cell Rush",
    "sparse logical row, later": "\tRow 1: Column 1 = 9 cell Rush | Column 3 = 10 @",
    "cell under a quoted column": '\tRow 1: "Price, net" = 10 @',
    "cell on its own line": "\tRow 1, Column 2 = 10 @",  # reading.rs
    "cell under a named column": "\tRow 1, Price [cell], total = 10 @",
    "record's entry": "\tItem [entry 10]:  Entry: 10 @",
    "record's entry on its own line": "\tEntry: 10 @",
    "the record itself": "\tItem [element 10]: @",
    "alike controls": "\tElements [@]: 3, 8–11",  # line_layout.rs group_identical_leaves
}
# Forms in which 10 stands further inside a part of the line, where an app's own text looks the same: not read.
INSIDE = {
    "a field on its heading's line": "\tField: 9 text Account: 10 @",  # geometric.rs write_field_children
    "a field on its caption's line": "\t9 Account: 10 @",
    "cell with no column": "\t9 text Rush ; 10 @ |  | ",  # geometric.rs floating_row
    "outline row": "\t8 row Bob  9 cell Rush  10 @",  # collections.rs write_table
    "record on one line": "\tItem [entry 8]:  Entry: 8 container Bob  9 text Rush | 11 text Now  10 @",  # visual_records.rs
    "inside another control": "\t9 container Bob (clickable) [10 @]",  # geometric.rs write_bound_sources
    "chain": "\t8 container > 9 cell Rush > 10 @",  # line_layout.rs chain_text
    "chain of bare containers": "\t7 > 8 (expanded) > 9 > 10 @",
    "single-column table row": "\t3 / 4 | 8 Bob | 9 | 7 text Rush; 10 @",  # line_layout.rs single_table_row
    "table row of several columns": "\t4 | 8 (3) | 9 > 7 text Rush ; 10 @ | 11 Now",  # line_layout.rs multi_table_row
    "after quoted text": '\t9 text "Rush  7 button; 6 button" ; 10 @',
}
HEAD = 'Window 0: "Orders", App: "Safari"; computer.app(\'Safari\').read(window=0).\nTree: full\n0 standard window Orders\n'
CLICK = "app.element(10).click()"


def tree(form: str, control: str) -> str:
    return f"{HEAD}{FORMS[form].replace('@', control)}\n"


def asks(shown: str, code: str = CLICK) -> bool:
    labels = ElementLabels()
    labels.saw(shown)
    return needs_confirmation("Press it", code, label=labels.of(code))


def plan(shown: str, **step):
    return read_plan({"app": "Safari", "steps": [{"title": "Press it", "element": 10, **step}]}, shown)


@pytest.mark.parametrize("control", ["button Delete account", "button Send", "button (disabled) 发送", 'button "Express, +¥30"',
                                     "link Click here to submit"])
@pytest.mark.parametrize("form", FORMS)
def test_a_button_that_names_a_danger_is_asked_about(form, control):
    assert asks(tree(form, control))


@pytest.mark.parametrize("form", FORMS)
def test_an_ordinary_button_is_not(form):
    assert not asks(tree(form, "button Open"))


@pytest.mark.parametrize("form", FORMS)
def test_run_plan_can_press_it_by_its_number_and_label_only(form):
    shown = tree(form, "button Open")
    click = {"kind": "click", "expect": {"kind": "screen_change"}}
    assert not plan(shown, label="button Open", **click).cut
    with pytest.raises(InvalidStep, match="element 10 is 'button Open' in the tree"):
        plan(shown, label="button Close", **click)


@pytest.mark.parametrize("form", FORMS)
def test_typing_into_a_password_field_is_risky(form):
    shown = tree(form, "secure text field Code")
    assert is_secret_field(shown, 10) and has_secret_field(shown)
    typed = plan(shown, kind="type", text="x", label="secure text field Code", expect={"kind": "none"})
    assert typed.steps[0].risky


@pytest.mark.parametrize("form", FORMS)
def test_a_checkbox_is_a_toggle(form):
    assert is_toggle(tree(form, "[x] checkbox Gift"), 10)


@pytest.mark.parametrize("form", FORMS)
def test_the_words_of_the_tree_keep_everything_but_the_numbers(form):
    line = FORMS[form].replace("@", "button Open 10")
    kept = words_of(line)
    assert "button Open 10" in kept and count_shown("10", line) == 1
    assert kept.count("Rush") == line.count("Rush")


@pytest.mark.parametrize("form", INSIDE)
def test_a_number_inside_a_part_is_left_to_the_driver_s_read_of_the_element(form):
    shown = f"{HEAD}{INSIDE[form].replace('@', 'button Delete account')}\n"
    assert not element_line(shown, 10) and not asks(shown)
    with pytest.raises(InvalidStep, match="element 10 is not in the app's tree now"):
        plan(shown, kind="click", label="button Delete account", expect={"kind": "screen_change"})


@pytest.mark.parametrize("line", [
    "\t12 text Total: 5 items", "\t12 text Total  5 items", "\t12 text Page [5 of 9]", '\t12 text "a; 5 button x"',
    "\t12 text A = 5 m", "\tSecondary Actions [elements 5–7]: \"Press\"", "\tWithin element 5:",
])
def test_a_number_in_an_app_s_text_is_not_an_element(line):
    assert not element_line(HEAD + line, 5)


def test_a_price_in_a_text_brings_no_question_about_another_button():
    shown = HEAD + "\t3 button Back\n\t40 text Subtotal: 3 items $45.00\n"
    assert not asks(shown, "app.element(3).click()")


@pytest.mark.parametrize(("shown", "press", "in_menu"), [
    ('Window 0: "Shop"; window=0\nTree: full\n\t5 button Delete account\nPopup for window=0: ""\n\tElements [menu item]:\n'
     "\t\t31 Size: 5 cm\n\t\t32 Size: 7 cm\n", 5, False),
    ('Menu for window=1: ""\nTree: full\n\t5 menu item 删除\nApplication content\n\t70 text Page: 5 of 9\n', 5, True),
])
def test_a_number_in_a_text_does_not_say_what_is_an_item_of_a_menu(shown, press, in_menu):
    labels = ElementLabels()
    labels.saw(shown)
    assert labels.in_menu(f"app.element({press}).click()") is in_menu


@pytest.mark.parametrize(("line", "shown"), [
    ("\t90 text Saved entry 12", 1), ("\tItem [entry 12]:  Entry: 12 container Bob", 0), ("\tItem [element 12]: container Bob", 0),
])
def test_only_the_driver_s_own_reference_to_an_entry_is_left_out_of_the_words(line, shown):
    assert count_shown("12", HEAD + line) == shown


VISUAL = "\tVisual records: text | button | Content 3\n\t\t9 Rush |   10 Paid | 11 text Now\n\t\t12 Slow | 13 Delete account | 14 link Send\n"
TABLE = ("\t8 table\n\t\tRecords: Rows [row] | Price [text (clickable), Width: 5] | Send\n\t\t\t9 Bob |   10 Paid | 11 cell Now\n"
         "\t\t\tVisible rows:\n\t\t\t\t12 Eve | 13 Late | 14 cell Then\n")


@pytest.mark.parametrize(("shown", "number", "labels"), [
    (VISUAL, 9, ["Rush", "text Rush"]), (VISUAL, 10, ["Paid", "button Paid"]), (VISUAL, 13, ["button Delete account", "Delete account"]),
    (TABLE, 9, ["Bob", "row Bob"]), (TABLE, 10, ["Paid", "text Paid"]), (TABLE, 11, ["cell Now"]), (TABLE, 13, ["Late", "text Late"]),
    (VISUAL + "\t\t\t15 Below\n", 15, ["Below"]),  # not a cell: deeper than the rows
    (VISUAL + "\t16 A | 17 After | 18 C\n", 17, ["After"]),
    (TABLE + "\t\t16 After\n", 16, ["After"]),
    (VISUAL + "\t\t17 A | 18 text B | 19 text C | 20 Beyond\n", 18, ["text B"]),  # not a row of these columns
    ("\tRecords: Item | Price\n\t\tRow 1: 9 cell Rush | 10 cell Paid\n", 10, ["cell Paid"]),
])
def test_a_cell_written_without_its_role_takes_its_column_s(shown, number, labels):
    assert tree_labels(HEAD + shown)[number] == labels


@pytest.mark.parametrize(("now", "same"), [
    ("button Paid", True), ("button (disabled) Paid", True), ("button Not Paid", False), ("button Paid twice", False), ("link Paid", False),
])
def test_a_cell_is_the_same_element_only_with_its_column_s_role_and_its_name(now, same):
    assert same_element(tree_labels(HEAD + VISUAL)[10], [now]) is same


@pytest.mark.parametrize(("tree", "alone"), [
    ("menu item (selectable) North, Index: 2", "menu item (selectable) North, Index (0-based): 2, Secondary Actions: <unavailable>"),
    ("row (focusable) Red, Index: 2", "row (reports focus) Red, Index (0-based): 2"),
])
def test_an_index_is_the_same_however_the_driver_writes_it(tree: str, alone: str) -> None:
    assert same_element([tree], [alone])
    assert not same_element([tree], [alone.replace(": 2", ": 3")])


def test_members_written_without_their_shared_role_take_it():
    """inline.rs write_grid: the numbers and the role, then the grid's cells at the same indent."""
    shown = HEAD + "\tElements 5–6, 10 [container (clickable)]\n\t5 Open | 6 Keep\n\t10 Delete account | 7 text Delete\n"
    assert asks(shown) and not asks(shown, "app.element(5).click()") and not asks(shown, "app.element(7).click()")


def test_a_number_in_the_shared_role_is_not_a_member():
    assert [*shared_role("\tElements 5–6, 10 [heading level 2 (clickable)]").numbers()] == [5, 6, 10]


@pytest.mark.parametrize(("line", "elements"), [
    ("\tItem [element 10]: container Bob", [Element(10, "container Bob", None)]),
    ("\tItem [element 10]: container Bob | 11 button More", [Element(10, "container Bob | 11 button More", None),
                                                             Element(11, "button More", 36)]),
    ("Elements [button Delete]: 3, 4, 9", [Element(n, "button Delete", None) for n in (3, 4, 9)]),
    ("Elements [button Delete]: 3, 7–9", [Element(n, "button Delete", None) for n in (3, 7, 8, 9)]),
    ("\tRow 2: C1 5 text field City [6 button Clear], Value: \"a = 9 b\" | C3 7 row Bob  8 button More",
     [Element(5, 'text field City [6 button Clear], Value: "a = 9 b"', 11), Element(7, "row Bob  8 button More", 69)]),
])
def test_each_element_of_a_line_has_its_words(line, elements):
    assert elements_on(line) == elements


@pytest.mark.parametrize("empty", [" | ", "   | ", " |  | ", "  |    |   "])
@pytest.mark.parametrize("start", ["\t", "", "~\t", "+ \t\t"])
def test_a_row_whose_first_cell_is_empty(start, empty):
    line = f"{start}{empty}10 secure text field Code"
    assert elements_on(line) == [Element(10, "secure text field Code", len(start + empty))]
    assert tree_labels(HEAD + line)[10] == ["secure text field Code"] and is_secret_field(HEAD + line, 10)


@pytest.mark.parametrize("empty", [" | ", "   | ", " |", " |  | ", ""])
def test_a_row_whose_last_cell_is_empty(empty):
    # Windows' classic calculator (12-23): the bar became part of the name, so it was never the element read alone.
    line = f"\t24 button 3 | 30 button Subtract{empty}"
    assert tree_labels(HEAD + line)[30] == ["button Subtract"]
    assert same_element(tree_labels(HEAD + line)[30], ["button Subtract"])


@pytest.mark.parametrize("empty", [" | ", "   | ", " |", " |  | ", ""])
def test_an_item_whose_last_part_is_empty(empty):
    line = f"\tItem [element 10]: container Bob | 11 button Remove{empty}"
    assert tree_labels(HEAD + line)[11] == ["button Remove"]


def test_a_set_of_numbers_is_read_up_to_a_bound():
    assert len(elements_on("Elements [button Delete]: 1–999999999")) == 5_000


@pytest.mark.parametrize("start", ["\t5 button ", "\tRow 1: C1 5 text ", "\tRow 1: ", "\tRow 1, ", "\tElements [", "\tItem [element 5]: ", "", "\t",
                                   "\tVisual records: a", "\tRecords: Rows [", "\tVisual records: text | text\n\t\t5 "])
@pytest.mark.parametrize("pasted", [" ", '"', '"\\', "[", "a [", "]: 1", "]: ", " = ", "= 5", " | ", "| 5 ", "1 ", "1, ", "–", "Row 1, ", "a "])
def test_a_long_text_is_read_once(start, pasted):
    line = start + (pasted * 50_000)[:50_000]
    began = time.process_time()
    elements_on(line)
    shared_role(line)
    ElementLabels().saw(HEAD + line)
    count_shown("Rush", HEAD + line)
    assert is_toggle(HEAD + line, 5) in (True, False) and has_secret_field(HEAD + line) is False
    assert time.process_time() - began < 1


def test_a_checkbox_after_another_element_whose_number_ends_the_same_is_a_toggle():
    shown = HEAD + "\t15 button Foo, Value: 1 | 5 [x] checkbox Gift\n"
    assert is_toggle(shown, 5) and not is_toggle(shown, 15)


def test_a_tree_without_a_password_field_has_none():
    assert not has_secret_field(HEAD + "\t10 text field Code\n")


async def test_a_delete_button_in_a_table_row_opens_the_question():
    async def run(on_event, authorize):
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": "app.read()", "title": "Read the orders"}})
        on_event("tool_result", {"name": "computer_use", "result": tree("numbered row, unknown column", "button Delete")})
        await authorize("Continue with the next order", CLICK)
        return "done"

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.session.close()


class InRows(Changing):
    """The Calculator with its keys 7 and 8 in a numbered row, one of them outside the columns the driver found."""

    def tree(self) -> str:
        return super().tree().replace("9 button 7 | 10 ", "Row 1: C1 9 button 7 | (column unknown) 10 ")

    def words(self, number: int) -> str:
        return {9: "button 7", 10: "button 8"}[number]

    async def read(self, code: str):
        if ".element(" in code:  # the driver's read of one element writes it at the start of a line
            number = int(code.split(".element(")[1].split(")")[0])
            return Reply(True, f"Element {number}:\nTree: full\n{number} {self.words(number)}\n")
        return await super().read(code)


async def test_run_plan_presses_keys_that_stand_in_a_row():
    desktop = InRows("never", None)
    outcome = await PlanRun(desktop, sleep=instant)(calculator_plan(press(9, "7", "7"), press(10, "8", "78")))
    assert [number for number, _, _ in desktop.clicked] == [9, 10] and outcome.complete, outcome.text


@pytest.mark.parametrize("line, head, pieces", [
    ("9 button 7 | 10 button 8", "", [(9, "9 button 7"), (10, "10 button 8")]),
    ("9 checkbox Rush | none | 10 button Yes | No", "", [(9, "9 checkbox Rush | none"), (10, "10 button Yes | No")]),
    ("Row 1: Bob | (column unknown) 10 button Delete", "Row 1: ", [(10, "(column unknown) 10 button Delete")]),
    ("Item [element 10]: container Bob | 11 button X", "", [(10, "Item [element 10]: container Bob"), (11, "11 button X")]),
    ("Price | none", "", []),
])
def test_each_element_of_a_line_has_all_that_stands_from_there_to_the_next(line, head, pieces):
    assert pieces_on(line) == (head, pieces)
