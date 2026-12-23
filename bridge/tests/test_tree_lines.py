"""Every form in which the driver writes an element on a line of its tree (see tree_lines.py), read by the gate and run_plan."""

import pytest

from openskydive_bridge.element_labels import ElementLabels
from openskydive_bridge.gate import needs_confirmation
from openskydive_bridge.plan_runner import PlanRun, Reply
from openskydive_bridge.plan_steps import (
    InvalidStep,
    count_shown,
    has_secret_field,
    is_secret_field,
    is_toggle,
    read_plan,
    tree_elements,
    words_of,
)
from openskydive_bridge.tree_lines import Element, elements_on, shared_roles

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
    "a field on its heading's line": "\tField: 9 text Account: 10 @",  # geometric.rs write_field_children
    "a field on its caption's line": "\t9 Account: 10 @",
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
    "cell with no column": "\t9 text Rush ; 10 @ |  | ",  # geometric.rs floating_row
    "outline row": "\t8 row Bob  9 cell Rush  10 @",  # collections.rs write_table
    "record on one line": "\tItem [entry 8]:  Entry: 8 container Bob  9 text Rush | 11 text Now  10 @",  # visual_records.rs
    "record's entry": "\tItem [entry 10]:  Entry: 10 @",
    "record's entry on its own line": "\tEntry: 10 @",
    "the record itself": "\tItem [element 10]: @",
    "inside another control": "\t9 container Bob (clickable) [10 @]",  # geometric.rs write_bound_sources
    "chain": "\t8 container > 9 cell Rush > 10 @",  # line_layout.rs chain_text
    "chain of bare containers": "\t7 > 8 (expanded) > 9 > 10 @",
    "single-column table row": "\t3 / 4 | 8 Bob | 9 | 7 text Rush; 10 @",  # line_layout.rs single_table_row
    "table row of several columns": "\t4 | 8 (3) | 9 > 7 text Rush ; 10 @ | 11 Now",  # line_layout.rs multi_table_row
    "alike controls": "\tElements [@]: 3, 8–11",  # line_layout.rs group_identical_leaves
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
    assert "button Open" in [e.words for line in shown.splitlines() for e in elements_on(line) if e.number == 10]
    with pytest.raises(InvalidStep, match="element 10 is 'button Open' in the tree"):
        plan(shown, label="button Close", **click)


@pytest.mark.parametrize("form", FORMS)
def test_typing_into_a_password_field_is_risky(form):
    shown = tree(form, "secure text field Code")
    assert is_secret_field(shown, 10) and has_secret_field(shown)
    typed = plan(shown, kind="type", text="x", label="secure text field Code", expect={"kind": "none"})
    assert typed.steps[0].risky


# The forms in which the line itself says that 10 is an element: not after a separator an app's text may hold too.
CERTAIN = [form for form, line in FORMS.items() if 10 in tree_elements(line.replace("@", "button Open"))]


@pytest.mark.parametrize("form", FORMS)
def test_a_checkbox_is_a_toggle(form):
    assert is_toggle(tree(form, "[x] checkbox Gift"), 10)


def test_rows_columns_and_records_say_for_certain_which_number_is_an_element():
    assert {"numbered row, known column", "numbered row, unknown column", "sparse logical row, later", "cell on its own line",
            "right-aligned column", "record's entry", "the record itself", "alike controls",
            "cell under a quoted column"} <= set(CERTAIN)


@pytest.mark.parametrize("form", CERTAIN)
def test_an_element_s_number_is_not_shown_text(form):
    assert count_shown("10", tree(form, "button Open")) == 0


def test_members_written_without_their_shared_role_take_it():
    """inline.rs write_grid: the numbers and the role, then the grid's cells at the same indent."""
    shown = HEAD + "\tElements 5–6, 10 [container (clickable)]\n\t5 Open | 6 Keep\n\t10 Delete account | 7 text Delete\n"
    assert asks(shown) and not asks(shown, "app.element(5).click()") and not asks(shown, "app.element(7).click()")


def test_an_element_that_heads_a_record_has_the_words_after_the_heading():
    assert elements_on("\tItem [element 10]: container Bob")[0] == Element(10, "container Bob", True, None)


def test_a_number_in_the_shared_role_is_not_a_member():
    assert shared_roles("\tElements 5–6, 10 [heading level 2 (clickable)]").keys() == {5, 6, 10}


def test_text_parts_are_elements_of_their_own():
    shown = HEAD + '\tText parts [static text]: 5 "Total, 7", 10 "Paid"\n'  # line_layout.rs text_part_line
    assert [(e.number, e.words) for e in elements_on(shown.splitlines()[-1])] == [
        (5, '"Total, 7", 10 "Paid"'), (10, '"Paid"')]


@pytest.mark.parametrize("line", [
    "\t12 text Total: 5 items", "\t12 text Total  5 items", "\t12 text Page [5 of 9]", '\t12 text "a | b; 5 button x"',
    "\t12 text A = 5 m", "\tSecondary Actions [elements 5–7]: \"Press\"", "\tWithin element 5:",
])
def test_a_number_in_an_app_s_text_is_not_an_element(line):
    assert 5 not in tree_elements(HEAD + line)


def test_each_element_of_a_line_has_its_own_words():
    line = '\tRow 2: C1 5 text field City [6 button Clear [x]], Value: "a; 9 button b" | C3 7 row Bob  8 button More'
    assert [(e.number, e.words) for e in elements_on(line)] == [
        (5, 'text field City [6 button Clear [x]], Value: "a; 9 button b"'), (6, "button Clear [x]"),
        (7, "row Bob  8 button More"), (8, "button More")]


def test_a_chain_of_containers_shows_each_of_them():
    assert [e.number for e in elements_on("\t7 > 8 (expanded) > 9 > 10 button Open")] == [7, 8, 9, 10]


def test_alike_controls_share_their_words():
    assert elements_on("Elements [button Delete]: 3, 4, 9")[2] == Element(9, "button Delete", True, None)


def test_a_set_of_numbers_is_read_up_to_a_bound():
    assert len(elements_on("Elements [button Delete]: 1–999999999")) == 5_000
    assert [e.number for e in elements_on("Elements [button Delete]: 3, 7–9, 12")] == [3, 7, 8, 9, 12]


@pytest.mark.parametrize("form", FORMS)
def test_the_words_of_the_tree_keep_everything_but_the_numbers(form):
    line = FORMS[form].replace("@", "button Open 10")
    kept = words_of(line)
    assert "button Open 10" in kept and count_shown("10", line) == (1 if form in CERTAIN else 2)
    assert kept.count("Rush") == line.count("Rush")


def test_a_number_in_an_app_s_text_is_taken_only_with_the_words_after_it():
    shown = HEAD + "\t12 text Total: 5 items\n"
    click = {"kind": "click", "title": "Press it", "element": 5, "expect": {"kind": "screen_change"}}
    with pytest.raises(InvalidStep, match="element 5 is 'items' in the tree"):
        read_plan({"app": "Safari", "steps": [{**click, "label": "button Open"}]}, shown)
    with pytest.raises(InvalidStep, match="element 6 is not in the app's tree now"):
        read_plan({"app": "Safari", "steps": [{**click, "element": 6, "label": "button Open"}]}, shown)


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
