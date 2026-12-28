"""run_plan's steps: what is accepted, how each is checked against the tree, and the code it runs."""

import ast

import pytest

from openskydive_bridge import plan_steps
from openskydive_bridge.gate import Decision, Gate, is_input, takes_over_input
from openskydive_bridge.plan_runner import refusal_kind
from openskydive_bridge.chords import normalize_chord, risky_chord, unreadable_chord
from openskydive_bridge.plan_steps import (
    Expect,
    Step,
    check_is_input,
    input_arrived,
    may_do_harm,
    result_of_entry,
    went_to_field,
    why_not_into,
    may_open_a_window,
    count_shown,
    MAX_STEPS,
    PROMPT_SECTION,
    InvalidStep,
    count_shown,
    element_label,
    element_line,
    is_secret_field,
    labels_match,
    names_elements,
    read_plan,
    read_step,
    step_code,
    none_on_screen,
    on_screen_code,
    reported_focus,
    surprise,
    unusable,
    window_state,
)
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.tree_lines import elements_on

from .driver_fixtures import CHROME_FORM, calculator
from .test_element_labels import TOO_MUCH

CALC = """Window 1: "计算器", App: "计算器"; computer.app('instance:58:93').read(window=1).
Tree: full
AX: collected; Image: not requested.
82 standard window 计算器, Secondary Actions: 提高
	Region: 87 滚动区 编辑字段
		88 text "42"
	Elements [button]:
		89 删除 | 90 全部清除 | 91 百分比 | 92 除
			89:
				Help: 删除输入的上个数字或操作（长按全部删除）
		93 7 | 94 8 | 95 9 | 96 乘
		105 更改正负号 | 106 0 | 107 点 | 108 等于
"""

FORM = """Window 0, App: "Safari"; computer.app('instance:58:95').read(window=0).
Tree: full
0 standard window Planner test page
			Field: 7 text Name, Labels for: 8
				8 文本栏 (text-input) Name, Placeholder: Your name, Value: "", Secondary Actions: 按下
				10 安全文本栏 (text-input) Password, Protected: true, Value: "", Secondary Actions: 按下
				14 [ ] 开关按钮 Apple, Minimum: 0, Maximum: 0 [13 container Position: left, Value: ""]
				21 button Submit, Value: ""
"""


def step(**fields):
    return {"kind": "click", "title": "Press", "expect": {"kind": "none"}, **fields}


def plan(*steps, **extra):
    return {"app": "Calculator", "steps": list(steps), **extra}


def test_the_tree_numbers_are_read_off_every_line_shape():
    assert all(element_line(CALC, number) for number in (88, 89, 90, 93, 96, 105, 108))
    assert all(element_line(FORM, number) for number in (7, 8, 10, 14, 21))


def test_an_element_needs_its_label_and_they_must_name_the_same_control():
    assert read_plan(plan(step(element=93, label="7")), CALC).steps[0].element == 93
    with pytest.raises(InvalidStep, match="label"):
        read_plan(plan(step(element=93)), CALC)
    # The digits of a key taken for its element number: "7" is element 93, not 7.
    with pytest.raises(InvalidStep, match="is '8' in the tree"):
        read_plan(plan(step(element=94, label="7")), CALC)
    with pytest.raises(InvalidStep, match="not in the app's tree"):
        read_plan(plan(step(element=999, label="7")), CALC)


def test_labels_ignore_the_trees_states_attributes_and_translated_roles():
    assert labels_match("textfield Name", "文本栏 (text-input) Name, Placeholder: Your name")
    assert labels_match("button Submit", "button (collapsed) Submit, Actions: AXShowMenu")
    assert labels_match("text field", "文本栏 (text-input) Name")
    assert not labels_match("1", "button 12")
    assert not labels_match("button", "文本栏 (text-input) Name")


def test_an_invalid_step_cuts_the_plan_there():
    read = read_plan(plan(step(element=93, label="7"), step(element=94, label="7"), step(element=95, label="9")), CALC)
    assert [s.element for s in read.steps] == [93]
    assert read.cut.startswith("step 2 was invalid")
    with pytest.raises(InvalidStep, match="step 1 was invalid"):
        read_plan(plan(step(element=94, label="7")), CALC)


def test_done_is_dropped_when_the_plan_was_cut():
    read = read_plan(plan(step(element=93, label="7"), step(element=999, label="x"), done=True), CALC)
    assert not read.done


def test_done_written_in_the_last_step_is_the_plan_s():
    last = step(element=95, label="9")
    read = read_plan(plan(step(element=93, label="7"), {**last, "done": True, "summary": "It shows 9."}), CALC)
    assert len(read.steps) == 2 and not read.cut and read.done and read.summary == "It shows 9."


def test_the_plan_s_own_done_and_summary_count_before_the_last_step_s():
    last = {**step(element=95, label="9"), "done": True, "summary": "a"}
    read = read_plan(plan(last, done=False, summary="b"), CALC)
    assert not read.done and read.summary == "b"


def test_done_in_an_earlier_step_is_still_an_unknown_field():
    read = read_plan(plan(step(element=93, label="7"), {**step(element=95, label="9"), "done": True},
                          step(element=93, label="7")), CALC)
    assert len(read.steps) == 1 and "unknown fields" in read.cut and not read.done


@pytest.mark.parametrize("text, shown, times", [
    ("Display is 1368", "15 text Display is 1,368", 1),
    ("Display is 1,368", "15 text Display is 1368", 1),
    ("1234567", "4 text 1,234,567", 1),
    ("1368", "4 text 1,3685", 0), ("1368", "4 text 11,368", 0), ("1368", "4 text 1,36,8", 0),
    ("1368", "4 text 1.368", 0),  # the decimal point of a smaller number
    ("368", "4 text 1,368", 1), ("200", "4 text 100,200", 1),  # a short number is looked for as it stands
    # the driver quotes a text that has a comma, and a check names the role with the number
    ("text 1368", '4 text "1,368", Item status: ""', 1), ("text -1368", '4 text "-1,368"', 1),
    ('text "1,368"', "4 text 1368", 1), ('text "1368"', '4 text "1,368"', 1), ('text "1,368"', '4 text "1,368"', 1),
    ('text "1,368', '4 text "1,368"', 1),  # its closing quote left out
    ("text 1368", '4 text "1,368.5"', 0), ("text 1368", '4 text "-1,368"', 0), ("text 1368", '4 text "1,3685"', 0),
    ("text 1368", '4 text "1,368 items"', 0), ("text 1368", '4 text "11,368"', 0),
])
def test_a_number_is_found_with_its_digits_grouped_or_not(text, shown, times):
    assert count_shown(text, shown) == times


@pytest.mark.parametrize("gap", ["\u202f", "\u00a0", "\u2009"], ids=["narrow no-break", "no-break", "thin"])
@pytest.mark.parametrize("text, shown, times", [
    ("text 1368", "4 text \u200e1_368", 1), ("1368", "4 text 1_368", 1), ("text 1_368", "4 text 1368", 1),
    ("text 1_368", '4 text "1,368"', 1), ("text 12345678901234", "4 text 12_345_678_901_234", 1),
    ("text -1368", "4 text -1_368", 1), ("text 1368", "4 text -1_368", 0),
    ("text 1368", "4 text 1_369", 0), ("1368", "4 text 11_368", 0),
    ("136", "4 text 1_36", 0), ("1368", "4 text 13_68", 0), ("1368", "4 text 1_36_8", 0), ("1368", "4 text 1_3685", 0),
    # numbers side by side, or groups of two kinds, are not one number
    ("1368", "4 text 1_368_5", 0), ("51368", "4 text 5_1_368", 0), ("34567", "4 text 12_34_567", 0),
    ("1234567", "4 text 1234_567", 0), ("1368500", "4 text 1,368_500", 0), ("1368500", "4 text 1_368,500", 0),
    ("368500", "4 text 1_368,500", 0), ("1368", "4 text 1,368_500", 0),
    # a decimal part
    ("1368", "4 text 1_368,5", 0), ("1368", "4 text 1_368.5", 0), ("14159", "4 text 3,14_159", 0),
    ("14159", "4 text 3.14_159", 0),
    ("368", "4 text 1_368", 1),  # a short number is looked for as it stands
])
def test_a_number_is_found_with_a_narrow_or_fixed_space_between_its_groups(text, shown, times, gap):
    assert count_shown(text.replace("_", gap), shown.replace("_", gap)) == times


@pytest.mark.parametrize("gap", [",", "\u202f", "\u00a0", "\u2009"], ids=["comma", "narrow no-break", "no-break", "thin"])
@pytest.mark.parametrize("shown, times", [
    ("Total 39_483, tax 5", 1), ("39_483,", 1), ("Price,39_483", 1), ("No.39_483", 1), ("39_483, 39_483.", 2),
    ("39_483,5", 0), ("5,39_483", 0), ("0.39_483", 0), ("39_483,500", 0), ("139_483, 5", 0), ("39_4835, 5", 0),
])
def test_a_number_with_its_groups_parted_is_found_beside_a_comma_or_a_point_of_the_sentence(shown, times, gap):
    assert count_shown("39483", "4 text " + shown.replace("_", gap)) == times


@pytest.mark.parametrize("shown", ["1 368", "1.368", "1\u202f368\u00a0500", "1\n368", "1\t368"])
def test_an_ordinary_space_a_point_or_mixed_spaces_do_not_group_a_number(shown):
    assert count_shown("1368", f"4 text {shown}") == 0
    assert count_shown("1368500", f"4 text {shown}") == 0


@pytest.mark.parametrize("typed, shown", [
    ("1368", "1,368"), ("1,368", "1368"), ("1368", "1\u202f368"), ("1368", "1\u00a0368"), ("1368", "1\u2009368"),
])
def test_a_typed_number_shown_back_with_its_digits_grouped_is_still_the_plan_s_input(typed, shown):
    typing = read_step({"kind": "type", "title": "t", "text": typed, "expect": {"kind": "none"}}, None)
    for text in (typed, shown):
        assert check_is_input(f"text {text}", [typing], "4 text 0", f"4 text {shown}")
        assert check_is_input(f"text {text}", [typing], "4 text 0", '4 text "1,368", Item status: ""')


@pytest.mark.parametrize("gap", ["\u202f", "\u00a0", "\u2009"], ids=["narrow no-break", "no-break", "thin"])
@pytest.mark.parametrize("typed, text", [
    ("1 368", "1368"), ("1 368", "1_368"), ("1_368,00", "1_368"), ("1_368,00", "1368"), ("1_368.00", "1_368"),
    ("1.368", "1368"), ("1,368", "1_368"), ("add 1 368 here", "1368"),
])
def test_a_typed_number_the_app_groups_its_own_way_is_still_the_plan_s_input(typed, text, gap):
    typing = read_step({"kind": "type", "title": "t", "text": typed.replace("_", gap), "expect": {"kind": "none"}}, None)
    text, after = text.replace("_", gap), f"4 text field 1{gap}368"
    for check in (text, f"text field {text}"):
        assert count_shown(check, after) == 1
        assert check_is_input(check, [typing], "4 text field", after)


@pytest.mark.parametrize("text, after", [
    ("text field 1368 €", "4 text field 1_368 €"), ("text field 1_368 €", "4 text field 1_368 €"),
    ("text field 1368%", "4 text field 1_368%"), ("text Room 2 total 1368", "4 text Room 2 total 1_368"),
])
@pytest.mark.parametrize("gap", ["\u202f", "\u00a0", "\u2009"], ids=["narrow no-break", "no-break", "thin"])
def test_a_typed_number_the_app_groups_and_writes_a_unit_after_is_still_the_plan_s_input(text, after, gap):
    typing = read_step({"kind": "type", "title": "t", "text": "1 368", "expect": {"kind": "none"}}, None)
    text, after = text.replace("_", gap), after.replace("_", gap)
    assert count_shown(text, after) == 1
    assert check_is_input(text, [typing], "4 text field", after)


@pytest.mark.parametrize("pressed, result", [("75/10=", "7.5"), ("125/100=", "1.25"), ("3.5*10=", "35")])
def test_a_result_with_the_digits_of_what_was_typed_still_proves_the_task(pressed, result):
    keys = [read_step({"kind": "key", "title": "t", "text": key, "expect": {"kind": "none"}}, None) for key in pressed]
    assert not check_is_input(f"text {result}", keys, "4 text 0", f"4 text {result}")


def test_a_result_the_plan_did_not_type_still_proves_the_task():
    keys = [read_step({"kind": "key", "title": "t", "text": key, "expect": {"kind": "none"}}, None) for key in "900+468="]
    assert not check_is_input("text 1368", keys, "4 text 0", "4 text 1\u202f368")


@pytest.mark.parametrize("text, after", [
    ("text field 1,368", "4 text field 1,368"), ("text field 1368", "4 text field 1368"),
    ("text field 1368", '4 text field "1,368"'), ("text field 1368", "4 text field 1\u202f368"),
    ("text field 1\u202f368", "4 text field 1\u202f368"),
])
def test_a_number_pressed_key_by_key_with_its_comma_is_still_the_plan_s_input(text, after):
    keys = [read_step({"kind": "key", "title": "t", "text": key, "expect": {"kind": "none"}}, None) for key in "1,368"]
    assert check_is_input(text, keys, "4 text field 0", after)


def test_a_toggle_click_must_be_checked_by_its_new_state():
    app = {"app": "Safari", "steps": [step(element=14, label="Apple")]}
    with pytest.raises(InvalidStep, match="tree_text"):
        read_plan(app, FORM)
    app["steps"][0]["expect"] = {"kind": "tree_text", "text": "[x] 开关按钮 Apple"}
    assert read_plan(app, FORM).steps[0].element == 14


def test_only_a_step_said_not_to_be_risky_is_harmless():
    """Left out, the model has not judged it: Safe mode then still asks about a command."""
    for said, harmless in (({}, False), ({"risky": False}, True), ({"risky": True}, False)):
        plan = {"app": "Safari", "steps": [step(element=8, label="Name", expect={"kind": "none"}, **said)]}
        assert read_plan(plan, FORM).steps[0].harmless is harmless, said


def test_typing_into_a_password_field_needs_the_users_yes():
    typed = read_plan({"app": "Safari", "steps": [
        {"kind": "type", "title": "Type the password", "element": 10, "label": "Password", "text": "x",
         "expect": {"kind": "none"}},
        {"kind": "type", "title": "Type the name", "element": 8, "label": "Name", "text": "Ada",
         "expect": {"kind": "none"}},
    ]}, FORM)
    assert typed.steps[0].risk() == "marked risky"
    assert typed.steps[1].risk() is None


def test_chords_that_are_hard_to_undo_are_risky_on_every_desktop():
    assert risky_chord("Cmd+Q") and risky_chord("cmd+Return") and risky_chord("alt+F4") and risky_chord("ctrl+w")
    assert risky_chord("cmd+a") is None and risky_chord("return") is None
    assert risky_chord("nonsense+")  # a chord it cannot read is asked about (review 1, item 7)
    key = read_plan(plan({"kind": "key", "title": "Quit", "text": "cmd+q", "expect": {"kind": "none"}}), None)
    assert key.steps[0].risk().startswith("key super+q")


@pytest.mark.parametrize("fields, message", [
    ({"kind": "click"}, "exactly one of element or at"),
    ({"kind": "click", "element": 93, "label": "7", "at": [1, 2]}, "exactly one of element or at"),
    ({"kind": "type"}, "type needs text"),
    ({"kind": "type", "text": "a\nb"}, "one line"),
    ({"kind": "type", "text": "a", "at": [1, 2]}, "not to a point"),
    ({"kind": "key", "text": "a", "at": [1, 2]}, "takes no at"),
    ({"kind": "scroll", "at": [1, 2]}, "direction"),
    ({"kind": "wait", "seconds": 30}, "seconds"),
    ({"kind": "click", "at": [-1, 2]}, "inside the screenshot"),
    ({"kind": "click", "at": [1, 2], "expect": {"kind": "tree_text"}}, "tree_text needs text"),
    ({"kind": "click", "at": [1, 2], "expect": {"kind": "pixel_change"}}, "expect.kind"),
    ({"kind": "key", "text": "a", "expect": {"kind": "region_change"}}, "only a click"),
    ({"kind": "click", "element": 3, "label": "7", "expect": {"kind": "region_change"}}, "only a click"),
    ({"kind": "drag", "at": [1, 2]}, "kind must be"),
    ({"kind": "click", "at": [1, 2], "code": "x"}, "unknown fields"),
])
def test_a_step_that_cannot_run_as_written_is_refused(fields, message):
    with pytest.raises(InvalidStep, match=message):
        read_plan(plan(step(**fields)), None)


@pytest.mark.parametrize("kind", ["click", "double_click"])
@pytest.mark.parametrize("expect", ["tree_text", {"kind": "tree_text"}])
def test_a_clicks_check_text_beside_expect_is_its_check(kind, expect):
    read = read_step({"kind": kind, "title": "Equals", "at": [1, 2], "expect": expect, "text": " 1,026 "}, None)
    assert read.expect == Expect("tree_text", "1,026") and read.text is None


@pytest.mark.parametrize("fields", [
    {"kind": "type", "text": "12"},  # the text to type
    {"kind": "key", "text": "Return"},  # the key to press
    {"kind": "click", "at": [1, 2]},
    {"kind": "click", "at": [1, 2], "text": "  "},
    {"kind": "click", "at": [1, 2], "text": "4", "expect": {"kind": "tree_text", "text": ""}},
])
def test_text_that_is_not_plainly_a_clicks_check_is_not_taken_as_one(fields):
    with pytest.raises(InvalidStep, match="tree_text needs text"):
        read_step({"title": "Step", "expect": "tree_text", **fields}, None)


def test_a_clicks_own_check_text_is_kept():
    read = read_step({"kind": "click", "title": "Equals", "at": [1, 2], "text": "5",
                      "expect": {"kind": "tree_text", "text": "4"}}, None)
    assert read.expect == Expect("tree_text", "4")


def test_a_sum_of_three_numbers_fits_in_one_plan():
    keys = ["Clear", *"123+456+789="]
    assert len(read_plan(plan(*[step(at=[1, 2], title=key) for key in keys]), None).steps) == 13


def test_the_model_is_told_how_many_steps_a_plan_takes():
    assert f"at most {MAX_STEPS} steps" in " ".join(PROMPT_SECTION.split())


ICONS = "1 window Calculator\n\t56 button Plus, Visual label: 57\n\t\t57 text (read-only) \ue948\n\t58 button Equals, Visual label: 59\n\t\t59 text (read-only) \ue94e\n"


def _press(element, label):
    return {"kind": "click", "title": "Press", "element": element, "label": label, "expect": "none"}


@pytest.mark.parametrize("label", ["Plus", "button Plus", "Plus, Visual label: 57"])
def test_the_number_of_a_buttons_own_icon_means_the_button(label):
    assert read_step(_press(57, label), ICONS).element == 56
    assert read_step(_press(56, label), ICONS).element == 56


@pytest.mark.parametrize("element, label", [(57, "Equals"), (59, "Plus"), (58, "Plus")])
def test_an_icon_or_button_of_another_name_is_refused(element, label):
    with pytest.raises(InvalidStep):
        read_step(_press(element, label), ICONS)


# Windows Calculator's keys as the driver writes them, and one named by its digit (the classic Calculator's).
KEYS = ("1 window Calculator\n\t63 button One, Visual label: 64\n\t\t64 text One\n\t75 button Seven, Visual label: 76\n"
        "\t\t76 text Seven\n\t9 button 7\n\t38 button Clear, Visual label: 39\n")


@pytest.mark.parametrize("title, element, label", [("Press 1", 75, "Seven"), ("Tap 1", 9, "7"),
                                                   ("Press the key 1", 75, "button Seven")])
def test_a_step_titled_with_one_digit_presses_the_one_key_with_that_digit(title, element, label):
    read = read_step({**_press(element, label), "title": title}, KEYS)
    assert read.element == 63 and read.label == "button One, Visual label: 64"
    assert "63" in read.corrected and str(element) in read.corrected


@pytest.mark.parametrize("title, element, label, tree", [
    ("Click the digit 7", 63, "One", KEYS),  # two keys are 7
    ("Press 5", 63, "One", KEYS),  # no key is 5
    ("Press 1", 75, "Seven", KEYS.replace("button One", "text One")),  # only a text is 1
])
def test_a_step_titled_with_one_digit_does_not_press_another(title, element, label, tree):
    with pytest.raises(InvalidStep, match="titled") as refused:
        read_step({**_press(element, label), "title": title}, tree)
    assert refusal_kind(str(refused.value)) == "digit"


def test_keys_listed_under_a_heading_are_buttons_too():
    grouped = "1 window Pad\n\tElements [button]: 5 Seven | 6 Eight | 7 Nine | 8 One\n"
    assert read_step({**_press(5, "Seven"), "title": "Press 1"}, grouped).element == 8
    assert read_step({**_press(8, "One"), "title": "Press 1"}, grouped).element == 8


def test_a_double_click_titled_with_one_digit_goes_to_that_key_too():
    assert read_step({**_press(75, "Seven"), "kind": "double_click", "title": "Press 1"}, KEYS).element == 63


@pytest.mark.parametrize("title, element, label", [
    ("Enter 5", 4, "text field Address line 2"), ("Click 5", 6, "tab Sheet 2"), ("Enter 5", 7, "combo box Quantity 2"),
    ("Click 5", 8, "button Room 2"),
])
def test_only_a_number_key_is_changed_to_the_key_its_title_names(title, element, label):
    form = ("1 window Form\n\t4 text field Address line 2\n\t5 button 5\n\t6 tab Sheet 2\n\t7 combo box Quantity 2\n"
            "\t8 button Room 2\n")
    read = read_step({**_press(element, label), "title": title}, form)
    assert read.element == element and not read.corrected


@pytest.mark.parametrize("other", ["button Room 1", "button Delete row 1"])
def test_a_button_whose_name_only_ends_in_the_digit_is_not_that_key(other):
    with pytest.raises(InvalidStep, match="titled"):
        read_step({**_press(75, "Seven"), "title": "Press 1"}, KEYS.replace("button One, Visual label: 64", other))


@pytest.mark.parametrize("label", ["One", "8"])
def test_a_label_that_is_not_its_element_s_is_refused_whatever_the_title_says(label):
    with pytest.raises(InvalidStep, match="in the tree, not"):
        read_step({**_press(75, label), "title": "Press 1"}, KEYS)


@pytest.mark.parametrize("title, element, label", [("Press 1", 63, "One"), ("Press 7", 9, "7"), ("Press 1", 38, "Clear"),
                                                   ("Press 12", 63, "One"), ("Clear 1 entry", 75, "Seven")])
def test_a_title_that_names_the_key_or_no_single_digit_is_let_through(title, element, label):
    assert read_step({**_press(element, label), "title": title}, KEYS).element == element


def test_a_title_that_is_only_a_number_is_a_step_s_place_in_the_plan_and_changes_no_key():
    # Steps titled "1", "2", "3" on a PIN pad whose element and label agree on another digit.
    read = read_step({**_press(9, "7"), "title": "1"}, KEYS)
    assert read.element == 9 and not read.corrected


@pytest.mark.parametrize("title", ["Enter digit 1", "Press the digit 1", "Press number 1", "Tap button 1"])
def test_a_title_that_can_mean_the_first_digit_of_a_code_is_refused_and_changes_no_key(title):
    # "Enter digit 1" of the code 7...: the element and label are right, and 1 is its place in the code.
    with pytest.raises(InvalidStep, match="can mean a place in a code") as refused:
        read_step({**_press(9, "7"), "title": title}, KEYS)
    assert refusal_kind(str(refused.value)) == "digit"
    assert read_step({**_press(63, "One"), "title": title}, KEYS).element == 63


def test_an_icon_two_buttons_claim_is_refused():
    with pytest.raises(InvalidStep):
        read_step(_press(57, "Plus"), ICONS + "\t60 button Plus, Visual label: 57\n")


def test_a_plan_needs_an_app_and_no_more_steps_than_the_limit():
    assert len(read_plan(plan(*[step(at=[1, 2])] * MAX_STEPS), None).steps) == MAX_STEPS
    for bad in ({"steps": [step(at=[1, 2])]}, plan(), plan(*[step(at=[1, 2])] * (MAX_STEPS + 1)), "not json", ["x"]):
        with pytest.raises(InvalidStep):
            read_plan(bad, None)
    assert read_plan('{"app": "Calculator", "steps": [{"kind": "key", "title": "k", "text": "a", '
                     '"expect": {"kind": "none"}}]}', None).app == "Calculator"


def test_names_elements_says_when_the_tree_is_needed():
    assert names_elements(plan(step(element=93, label="7")))
    assert not names_elements(plan(step(at=[1, 2])))


ALL_KINDS = [
    step(element=93, label="7"),
    step(at=[10, 20.5]),
    {"kind": "double_click", "title": "Open", "element": 93, "label": "7", "expect": {"kind": "none"}},
    {"kind": "double_click", "title": "Open", "at": [3, 4], "expect": {"kind": "none"}},
    {"kind": "type", "title": "Name", "element": 8, "label": "Name", "text": 'Ada "Lovelace" é', "expect": {"kind": "none"}},
    {"kind": "type", "title": "Into the focus", "text": "x", "expect": {"kind": "none"}},
    {"kind": "key", "title": "Select all", "text": "cmd+a", "expect": {"kind": "none"}},
    {"kind": "key", "title": "Tab", "element": 8, "label": "Name", "text": "tab", "expect": {"kind": "none"}},
    {"kind": "scroll", "title": "Down", "at": [5, 6], "direction": "down", "pages": 2, "expect": {"kind": "none"}},
    {"kind": "scroll", "title": "Down", "element": 8, "label": "Name", "direction": "up", "expect": {"kind": "none"}},
]


@pytest.mark.parametrize("app", ["Calculator", 'Odd "name"', "计算器"])
def test_every_step_reaches_the_app_only_through_its_object_input(app):
    for raw in ALL_KINDS:
        read = read_plan({"app": app, "steps": [raw]}, None)
        code = step_code(read.app, read.steps[0])
        ast.parse(code)
        assert is_input(code), code
        # Never the desktop-wide input that moves the pointer, types into the focus or takes the foreground.
        assert not code.startswith("computer.") or code.startswith("computer.app("), code
        assert "computer.click" not in code and "computer.type_text" not in code and "computer.press_key" not in code
        assert EveryApp().refusal(code) is None
        assert OneApp(app).refusal(code) is None, code
        assert OneApp("Another app").refusal(code) is not None


def test_the_code_says_what_the_step_does():
    read = read_plan({"app": "Calculator", "steps": ALL_KINDS[:2]}, None)
    assert step_code("Calculator", read.steps[0]) == 'computer.app("Calculator").element(93).click()'
    assert step_code("Calculator", read.steps[1]) == 'computer.app("Calculator").click(at=(10, 20.5))'
    wait = read_plan(plan({"kind": "wait", "title": "Wait", "seconds": 1, "expect": {"kind": "none"}}), None)
    assert step_code("Calculator", wait.steps[0]) is None



# ---- the app's window, as the driver at 8f79c0b wrote it on a real desktop (macOS, 2026-12-16) ----
# Window structure only: TextEdit with a new blank document, its Save sheet open, then minimized; the
# instance id is replaced. "Blocked by:" and "Detailed observation:" are from the driver's source only.

TITLED = 'Window 1: "未命名", App: "文本编辑"; computer.app(\'instance:B:109\').read(window=1).\nTree: diff\n'
UNTITLED = 'Window 0, App: "文本编辑"; computer.app(\'instance:B:109\').read(window=0).\nTree: full\n'
SHEET = ('App: "文本编辑".\nWindow 0: "未命名" (not expanded); window=0\nTree: diff\n'
         'Window 1: "" (current, reports input, modal, parent=0); window=1\nAX: collected; Image: not requested.\n')
MINIMIZED = 'App: "文本编辑".\nReported input window: unknown\nTree: diff\nAX: collected; Image: not requested.\n'
LISTED = "app=0 window=1 '保存' (background app)\napp=0 window=0 '未命名' (background app)"
NONE_LISTED = "No visible windows observed for 'TextEdit'."


def test_one_window_read_is_the_target_with_or_without_its_title():
    assert window_state(TITLED + "\t5 button Save\n") == window_state(TITLED)
    assert window_state(TITLED).target == "1" and window_state(UNTITLED).target == "0"
    state = window_state(TITLED)
    assert state.blocked_by is None and state.modal_for is None and unusable(state) is None


def test_an_open_sheet_is_the_current_window_and_modal_for_the_one_below():
    state = window_state(SHEET)
    assert state.target == "1" and state.modal_for == "0" and state.blocked_by is None
    # Steps written for the sheet go to it; only a change of window between reads stops a plan.
    assert unusable(state) is None


def test_a_minimized_window_is_not_in_the_tree():
    assert window_state(MINIMIZED).target is None


def test_a_detailed_observation_names_the_current_window():
    tree = UNTITLED.replace("Tree: full", "Detailed observation: Window 3; window=3\nTree: full")
    assert window_state(tree).target == "3"


def test_blocked_by_goes_to_the_window_whose_part_it_is_in():
    state = window_state(UNTITLED + "Blocked by: 2\n\t5 button Save\n")
    assert state.blocked_by == "2" and "blocked by window 2 of the same app" in unusable(state)
    several = SHEET.replace("(current, reports input, modal, parent=0)", "(modal, parent=0)") + \
        'Window 3: "未命名 2" (current); window=3\n\nBlocked by: 4\n'
    assert window_state(several).target == "3" and window_state(several).blocked_by == "4"
    other = SHEET + 'Window 5: "Tape"; window=5\n\nBlocked by: 6\n'
    assert window_state(other).target == "1" and window_state(other).blocked_by is None


def test_several_windows_with_no_current_and_text_not_recognised_are_unknown():
    assert window_state(SHEET.replace("current, ", "")).target is None
    for tree in ("", "Something else\n", "Tree: full\n"):
        state = window_state(tree)
        assert state.target is None and unusable(state) is None


def test_surprise_names_a_sheet_a_block_and_a_new_window_but_not_a_new_title():
    before = window_state(UNTITLED)
    assert surprise(before, window_state(SHEET)) == \
        "a dialog or sheet (window 1) opened and is now the app's current window"
    assert surprise(window_state(TITLED), window_state(TITLED.replace('"未命名"', '"Note.txt"'))) is None
    assert surprise(before, window_state(UNTITLED + "Blocked by: 2\n")) == \
        "a dialog or sheet (window 2) now blocks the app's window"
    assert "window 0 -> 1" in surprise(before, window_state(TITLED))
    assert surprise(before, window_state(MINIMIZED)) is None  # unknown: the listing tells
    assert surprise(before, before) is None


def test_only_an_empty_listing_with_nothing_held_back_means_none_on_screen():
    assert on_screen_code("TextEdit") == 'print(computer.list_windows(app_name="TextEdit"))'
    assert none_on_screen(NONE_LISTED)
    assert not none_on_screen(LISTED)
    assert not none_on_screen(NONE_LISTED + "\nWindowServer catalogue unavailable")
    assert not none_on_screen("")


def focus_after(click_expect: dict, focus: dict) -> dict:
    click = {"kind": "click", "title": "Open the field", "element": 5, "label": "Name", "expect": click_expect}
    return {"app": "Notes", "steps": [click, focus]}


def test_typing_to_the_focus_right_after_an_unchecked_click_is_cut():
    plan = read_plan(focus_after({"kind": "none"}, {"kind": "type", "title": "Type", "text": "hi",
                                                    "expect": {"kind": "none"}}), None)
    assert len(plan.steps) == 1 and "give that step an expect" in plan.cut
    plan = read_plan(focus_after({"kind": "none"}, {"kind": "key", "title": "Enter", "text": "tab",
                                                    "expect": {"kind": "tree_text", "text": "x"}}), None)
    assert len(plan.steps) == 1


def test_typing_after_a_checked_click_or_into_an_element_or_keys_in_a_row_stay():
    checked = {"kind": "tree_text", "text": "focused"}
    assert len(read_plan(focus_after(checked, {"kind": "type", "title": "Type", "text": "hi",
                                               "expect": {"kind": "none"}}), None).steps) == 2
    into = {"kind": "type", "title": "Type", "text": "hi", "element": 5, "label": "Name", "expect": {"kind": "none"}}
    assert len(read_plan(focus_after({"kind": "none"}, into), None).steps) == 2
    keys = [{"kind": "key", "title": f"Press {d}", "text": d, "expect": {"kind": "none"}} for d in "789"]
    assert len(read_plan({"app": "Calculator", "steps": keys}, None).steps) == 3


# ---- what the bridge's gate makes of a plan's steps ----

EVERY_KIND = [
    {"kind": "click", "title": "Press 7", "element": 9, "label": "7", "expect": {"kind": "none"}},
    {"kind": "click", "title": "Click the spot", "at": [10, 20], "expect": {"kind": "none"}},
    {"kind": "double_click", "title": "Open it", "element": 9, "label": "7", "expect": {"kind": "none"}},
    {"kind": "type", "title": "Type the name", "text": "Ann", "expect": {"kind": "none"}},
    {"kind": "type", "title": "Type the name", "element": 9, "label": "7", "text": "Ann", "expect": {"kind": "none"}},
    {"kind": "key", "title": "Press Return", "text": "return", "expect": {"kind": "none"}},
    {"kind": "scroll", "title": "Scroll down", "direction": "down", "at": [10, 20], "expect": {"kind": "none"}},
]


def one_step(data: dict):
    return read_plan({"app": "Calculator", "steps": [data]}, None).steps[0]


def test_no_step_takes_over_the_mouse_and_keyboard():
    for data in EVERY_KIND:
        code = step_code("Calculator", one_step(data))
        assert not takes_over_input(code), code


def test_the_gate_asks_about_a_step_marked_risky_and_only_then():
    code = step_code("Calculator", one_step(EVERY_KIND[0]))
    gate = Gate("act", EveryApp())
    assert gate.check("Press 7", code) is Decision.ALLOW
    assert gate.check("Press 7", code, risky=True) is Decision.CONFIRM
    assert Gate("act", EveryApp(), confirm=False).check("Press 7", code, risky=True) is Decision.ALLOW
    assert Gate("act", EveryApp(), confirm_all=True).check("Press 7", code) is Decision.CONFIRM
    assert Gate("dry", EveryApp()).check("Press 7", code, risky=True) is Decision.REFUSE
    assert Gate("act", EveryApp()).check("Look", "computer.app('X').read()", risky=True) is Decision.ALLOW


# ---- review 1, items 4, 6 and 7 -----------------------------------------------------------------------

def _plan_of(*steps):
    return read_plan({"app": "Calculator", "steps": list(steps)}, None)


_CLICK = {"kind": "click", "title": "Open", "element": 5, "label": "Open", "expect": {"kind": "none"}}
_RETURN = {"kind": "key", "title": "Confirm", "text": "return", "expect": {"kind": "none"}}


@pytest.mark.parametrize("between", [
    {"kind": "wait", "title": "Wait", "seconds": 0.1, "expect": {"kind": "none"}},
    {"kind": "scroll", "title": "Scroll", "element": 6, "label": "list", "direction": "down", "expect": {"kind": "none"}},
    {"kind": "type", "title": "Type", "element": 7, "label": "Name", "text": "a", "expect": {"kind": "none"}},
])
def test_a_focus_step_is_cut_after_an_unchecked_click_with_steps_between(between):
    """(4) Since the last checked read, a click may have opened a dialog; a wait or a scroll does not undo that."""
    plan = _plan_of(_CLICK, between, _RETURN)
    assert len(plan.steps) == 2 and "step 3 was invalid" in plan.cut


def test_a_focus_step_after_an_unchecked_key_is_cut_too():
    """(4) A key such as cmd+o opens a window as a click does."""
    plan = _plan_of({**_RETURN, "text": "cmd+o", "title": "Open"}, _RETURN)
    assert len(plan.steps) == 1 and "step 2 was invalid" in plan.cut


def test_a_tree_text_check_confirms_the_focus_again():
    checked = {**_CLICK, "expect": {"kind": "tree_text", "text": "Name"}}
    plan = _plan_of(_CLICK, checked, _RETURN)
    assert len(plan.steps) == 3 and not plan.cut


def test_an_element_number_inside_text_is_not_that_element():
    """(6) "Total: 5 items" is element 12's text, not element 5."""
    tree = "Tree: full\n\t12 text Total: 5 items\n\t5 secure text field Password\n"
    assert is_secret_field(tree, 5)
    assert element_label(tree, 5) == "secure text field Password"
    tree = "Tree: full\n\t12 text Total: 5 items\n"
    assert element_line(tree, 5) == ""


def test_element_lines_with_a_heading_or_after_a_bar_are_found():
    tree = "Tree: full\n\tRegion: 1 分离组\n\t\t9 button 7 | 10 button 8\n\tElements [标尺标记]: 38 Value: 0 | 39 Value: 2\n"
    assert element_label(tree, 1) == "分离组" and element_label(tree, 10) == "button 8"
    assert all(element_line(tree, number) for number in (1, 9, 10, 38, 39))


@pytest.mark.parametrize("chord", ["super+shift+w", "ctrl+shift+w", "ctrl+F4", "alt+shift+F4", "super+alt+q",
                                   "ctrl+shift+q", "super+d", "super+shift+Delete", "super+shift+Return", "cmd+s",
                                   "cmd+n", "ctrl+alt+t"])
def test_a_chord_not_known_to_be_safe_is_asked_about(chord):
    """(7) Not a list of the dangerous ones: any chord with a modifier outside a small safe list."""
    assert risky_chord(chord) is not None


@pytest.mark.parametrize("chord", ["cmd+a", "cmd+c", "cmd+v", "cmd+x", "cmd+z", "cmd+shift+z", "ctrl+a",
                                   "shift+tab", "shift+left", "alt+left", "cmd+left", "return", "escape", "tab",
                                   "a", "delete", "f5"])
def test_a_safe_chord_or_a_plain_key_is_not(chord):
    assert risky_chord(chord) is None


def test_typed_text_is_typed_as_given():
    """(review 1, item 14) Leading and trailing spaces are part of what is typed; a single space too."""
    plan = _plan_of({"kind": "type", "title": "Space", "element": 5, "label": "Name", "text": " ",
                     "expect": {"kind": "none"}},
                    {"kind": "type", "title": "Pad", "element": 5, "label": "Name", "text": "  a b ",
                     "expect": {"kind": "none"}})
    assert [step.text for step in plan.steps] == [" ", "  a b "]


# ---- the real form tree (review 2, item 3) ------------------------------------------------------------

def test_only_the_field_itself_says_whether_it_is_a_password_field():
    """Name (14), its label (13) and the password's label (16) share the password field's line."""
    assert [is_secret_field(CHROME_FORM, n) for n in (13, 14, 16, 17)] == [False, False, False, True]


def test_the_focus_the_driver_reported_is_read():
    assert reported_focus(CHROME_FORM) == 8 and reported_focus(calculator()) == 31
    assert reported_focus("Tree: full\n0 standard window\n") is None


def test_a_window_line_with_no_title_still_says_which_window_is_current():
    """(review 2, item 4) Chrome's window is written `Window 0: (main, current, reports input); window=0`."""
    assert window_state(CHROME_FORM).target == "0"
    assert window_state('App: "X".\nWindow 0: "Doc (draft)" (main); window=0\n'
                        'Window 1: (current, modal, parent=0); window=1\nTree: full\n').modal_for == "0"


def test_copy_undo_saving_and_opening_something_empty_are_not_asked_about():
    """(review 2, item 5) In a terminal ctrl+c interrupts and ctrl+z suspends: test_harmless_asks.py has those asked about."""
    for key in ("cmd+c", "cmd+z", "ctrl+c", "ctrl+z", "ctrl+n", "ctrl+shift+n", "ctrl+t", "ctrl+s", "ctrl+l"):
        assert risky_chord(key) is None, key
    for key in ("ctrl+n", "ctrl+shift+n", "ctrl+t", "ctrl+s", "ctrl+l"):  # what is typed next may still go to the old window
        assert may_open_a_window(Step("key", "Open", Expect(), text=key)), key
    assert risky_chord("win+l") and risky_chord("alt+d")  # the first locks the screen, the second may press a button
    assert risky_chord("ctrl+shift+s") and risky_chord("ctrl+shift+t") and risky_chord("ctrl+alt+c")


def test_a_printable_character_and_its_shift_form_are_typing_not_unreadable_chords():
    """(review 2, item 5) Calculator's keyboard: `+`, `*`, `shift+8`, `shift+=`."""
    for key in ("+", "*", "=", "shift+8", "shift+=", "Shift+A"):
        assert risky_chord(key) is None, key
    assert risky_chord("shift+f4") is not None and risky_chord("cmd+") is not None


def test_a_window_title_with_a_semicolon_is_read():
    """(review 3, item 3) A title may hold a semicolon; a window with no title is still read."""
    assert window_state('App: "X".\nWindow 0: "a; b" (main, current); window=0\nTree: full\n').target == "0"
    assert window_state(CHROME_FORM).target == "0"


def test_the_prompt_says_how_to_check_a_typed_sum_and_to_end_with_done():
    from openskydive_bridge.plan_steps import PROMPT_SECTION

    text = " ".join(PROMPT_SECTION.split())
    assert "display often shows the whole entry (`text 12×7`)" in text
    assert "check the result on the last one (`text 84` after =)" in text
    assert "always set `done: true` and a `summary`" in text
    assert "cmd's copy, cut, paste, undo, redo, select all and find" in text


def test_the_prompt_offers_run_plan_from_a_screenshot_too():
    """(qa/demo 12-18) On pages drawn in a canvas there is no tree, and the model never chose run_plan while
    its section began 'Once you have read an app's tree'; it batched the same clicks in computer_use code."""
    from openskydive_bridge.plan_steps import PROMPT_SECTION, TOOL_DESCRIPTION

    text = " ".join(PROMPT_SECTION.split())
    assert "Once you have read an app's tree or its screenshot" in text
    assert "rather than one computer_use call per step or the same steps batched in one computer_use code block" in text
    assert "place the steps with `at` and check them with `region_change`" in text
    assert TOOL_DESCRIPTION.startswith("Use this instead of a computer_use code block")
    assert "latest screenshot (`at` points)" in TOOL_DESCRIPTION


def test_a_type_step_types_at_most_max_type_chars_and_says_to_split_longer_text():
    """(review of #159, N2) A step that sends input is cut at 15 s, and a cut type step has typed only part of its
    text: longer text is refused before anything runs, with how to send it."""
    from openskydive_bridge.plan_steps import MAX_TYPE_CHARS

    def typing(text):
        return {"kind": "type", "title": "Notes", "element": 5, "label": "Name", "text": text, "expect": {"kind": "none"}}

    assert _plan_of(typing("a" * MAX_TYPE_CHARS)).steps[0].text == "a" * MAX_TYPE_CHARS
    with pytest.raises(InvalidStep, match=f"{MAX_TYPE_CHARS + 1} characters.*split it into several type steps"):
        _plan_of(typing("a" * (MAX_TYPE_CHARS + 1)))


def test_a_plan_with_a_type_step_too_long_anywhere_runs_none_of_its_steps():
    """(review of #163, 1) The text's length does not depend on the screen, so a type step too long anywhere in the
    plan refuses the whole plan: the valid steps before it do not type half of what the model meant."""
    from openskydive_bridge.plan_steps import MAX_TYPE_CHARS

    hello = {"kind": "type", "title": "a", "text": "Hello ", "expect": {"kind": "none"}}
    long = {"kind": "type", "title": "b", "text": "x" * (MAX_TYPE_CHARS + 1), "expect": {"kind": "none"}}
    with pytest.raises(InvalidStep, match=r"^step 2 types 201 characters.*split it.*nothing was run$"):
        _plan_of(hello, long)
    with pytest.raises(InvalidStep, match="step 3 types"):
        _plan_of(_CLICK, hello, long)


def test_the_type_limit_counts_utf16_units_so_an_emoji_counts_twice():
    """(review of #163, 4) A driver that sends one key event per UTF-16 unit types an emoji as two: the limit counts
    those units, so text of emoji stays as quick to type as the same number of plain characters."""
    from openskydive_bridge.plan_steps import MAX_TYPE_CHARS, type_length

    assert type_length("a中é") == 3 and type_length("😀") == 2
    half = "😀" * (MAX_TYPE_CHARS // 2)
    assert _plan_of({"kind": "type", "title": "a", "text": half, "expect": {"kind": "none"}}).steps[0].text == half
    with pytest.raises(InvalidStep, match=f"{MAX_TYPE_CHARS + 2} characters"):
        _plan_of({"kind": "type", "title": "a", "text": half + "😀", "expect": {"kind": "none"}})


def test_a_type_step_with_a_lone_surrogate_is_refused_as_invalid_not_a_codec_error():
    """(review of #163, after 160094a) JSON "\\ud800" decodes to half of a UTF-16 pair: counting it raised
    UnicodeEncodeError, which run_plan does not catch, so the model saw only a codec message. It is an invalid
    step now, and, like a step too long, it refuses the whole plan."""
    import json

    from openskydive_bridge.plan_steps import type_length

    lone = json.loads('"a\\ud800b"')
    assert type_length(lone) == 3
    hello = {"kind": "type", "title": "a", "text": "Hello ", "expect": {"kind": "none"}}
    bad = {"kind": "type", "title": "b", "text": lone, "expect": {"kind": "none"}}
    with pytest.raises(InvalidStep, match=r"^step 2: type text holds a lone UTF-16 surrogate.*nothing was run$"):
        _plan_of(hello, bad)
    with pytest.raises(InvalidStep, match="lone UTF-16 surrogate"):
        read_step(bad, None)
    assert _plan_of({**bad, "text": json.loads('"\\ud83d\\ude00"')}).steps[0].text == "😀"  # a whole pair is fine


def test_a_check_found_only_inside_typed_text_is_the_plans_input():
    from openskydive_bridge.plan_steps import check_is_input

    typed = [read_step({"kind": "type", "title": "Name", "text": "Ada", "expect": {"kind": "none"}}, None)]
    before, after = 'text field Name, Value: ""', 'text field Name, Value: "Hello Ada!"'
    assert check_is_input("Hello Ada!", typed, before, after)  # the field shows the typed name, and more
    assert not check_is_input("Saved", typed, before, after + "\nstatic text Saved")


def test_quoted_button_names_and_decimal_element_ids_still_need_the_right_label():
    assert labels_match("button +", 'button "+"')
    assert labels_match('button "+"', "button +")
    assert not labels_match("button +", 'button "++"')
    assert not labels_match("button 1", 'button "12"')
    assert read_plan(plan(step(element="93", label="7")), CALC).steps[0].element == 93
    for bad in ("9.3", "-93", " 93", True, "9" * 10000):
        with pytest.raises(InvalidStep):
            read_plan(plan(step(element=bad, label="7")), CALC)
    with pytest.raises(InvalidStep, match="in the tree"):
        read_plan(plan(step(element="94", label="7")), CALC)


def test_short_expect_keeps_the_requested_check():
    click = step(element=93, label="7", expect="screen_change")
    assert read_plan(plan(click), CALC).steps[0].expect.kind == "screen_change"
    for bad in ("tree_text", "unknown", None):
        with pytest.raises(InvalidStep):
            read_plan(plan(dict(click, expect=bad)), CALC)


def test_a_caption_cannot_receive_text_for_the_field_next_to_it():
    tree = '1 City | 2 text field (text-input) City, Value: ""'
    edit = step(kind="type", text="Paris", label="City", element=1)
    with pytest.raises(InvalidStep, match="text field.*2"):
        read_plan(plan(edit), tree)
    assert read_plan(plan(dict(edit, element=2)), tree).steps[0].element == 2


FOCUSED = "Tree: full\n\t5 check box (on, replace-only, reports focus) Banana | 6 button (reports focus) OK\n"


@pytest.mark.parametrize("text, tree, times", [
    ("check box (on, replace-only) Banana", FOCUSED, 1),
    ("button OK", FOCUSED, 1),
    ("check box (off, replace-only) Banana", FOCUSED, 0),
    ("(on, replace-only, reports focus) Banana", FOCUSED, 1),  # a check that asks for the focus still finds it
    ("reports focus", FOCUSED, 2),
    ("text field (text-input) Name", "\t5 text field (reports focus, text-input) Name\n", 1),
    # What an app shows is compared as it is.
    ("text Lamp (on)", "\t5 text Lamp (on, reports focus)\n", 0),
    ("text Lamp left", "\t5 text Lamp (reports focus) left\n", 0),
    ("text Note, Value: check box (on)", "\t5 text Note, Value: check box (on, reports focus)\n", 0),
])
def test_a_check_leaves_out_the_focus_mark_the_driver_writes_after_a_role(text, tree, times):
    assert count_shown(text, tree) == times


# Short lines that each name every element of a large window.
TOO_MANY = "Tree: full\n5 text field (focusable, text-input, reports focus) Name\n" + "Elements [button]: 6–5000\n" * 5


def test_a_step_on_a_tree_too_much_to_read_may_do_harm():
    step = Step(kind="click", title="Press it", element=3, label="button Export", expect=Expect("none"))
    assert not may_do_harm(step, "Tree: full\n3 button Export\n") and may_do_harm(step, TOO_MUCH)


def test_nothing_is_proven_by_a_tree_that_names_too_many_elements():
    typed = Step(kind="type", title="Type Name", element=5, label="text field Name", text="Ada", expect=Expect("tree_text", "Ada"))
    before, after = TOO_MANY, TOO_MANY.replace("Name\n", 'Name, Value: "Ada"\n')
    was, now = (tree.split("Elements")[0] for tree in (before, after))
    assert input_arrived(typed, [typed], was, was, now, True, False) is not None
    assert input_arrived(typed, [typed], before, before, after, True, False) is None
    assert why_not_into(5, None, was) is None and why_not_into(5, None, before)
    there = Step(kind="type", title="Type Name", text="Ada", expect=Expect("tree_text", "Ada"))
    assert went_to_field(there, was) is not None and went_to_field(there, before) is None
    assert result_of_entry("5", [typed, typed], before, after) is False


def test_the_field_with_the_focus_is_found_without_reading_the_tree_for_each_element(monkeypatch):
    lines = []
    monkeypatch.setattr(plan_steps, "elements_on", lambda line: lines.append(line) or elements_on(line))
    tree = "Tree: full\n" + "".join(f"{n} text field (reports focus) N{n}\n" for n in range(300))
    assert plan_steps._focused_field(tree) is None and len(lines) <= 3 * 301
    assert plan_steps._focused_field("Tree: full\n4 text field (reports focus) Name\n5 button Go\n") == 4


def test_shortcut_spelling_for_plus_and_unknown_modifiers() -> None:
    assert normalize_chord("Ctrl++") == "ctrl++"
    assert unreadable_chord("hyper+q")
    with pytest.raises(ValueError, match="unknown modifier 'hyper'"):
        normalize_chord("hyper+q")


@pytest.mark.parametrize(("key", "harm", "opens"), [
    ("a", False, False), ("shift+8", False, False), ("Delete", True, False),
    ("Ctrl+C", True, False), ("Ctrl+N", True, True), ("Ctrl+W", True, True),
    ("Return", False, True), ("", True, True),
])
def test_shortcut_checks_for_plan_steps(key: str, harm: bool, opens: bool) -> None:
    step = Step("key", "Continue", Expect(), text=key)
    assert may_do_harm(step, "") == harm
    assert may_open_a_window(step) == opens
    assert not may_do_harm(Step("focus", "Continue", Expect(), element=5), "5 text field Name")
