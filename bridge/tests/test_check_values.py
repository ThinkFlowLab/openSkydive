"""A tree_text check of a number a control holds: the driver writes the same value as ``Value: 84`` or as
``Value: "84 "``, and a check written in one form must find the other, but never another number."""

from types import SimpleNamespace

import pytest

from openskydive_bridge.plan_runner import _shows_new
from openskydive_bridge.plan_steps import check_is_input

from .test_plan_runner import Calculator, plan, press, runner


def result(value: str, rest: str = "") -> str:
    return f"Tree: full\n\t7 text (read-only) Result, Value: {value}{rest}\n\t8 button Clear\n"


@pytest.mark.parametrize("text, value", [
    ('Value: "84 "', "84"),
    ('Value: "84"', "84"),
    ('Result, Value: "84', "84"),  # as the model wrote it on Windows: no closing quote
    ('Result, Value: "84 ', "84"),
    ('Value: "84"', '"84 "'),
    ("Value: 84", '"84 "'),
    ("Value: 0", '"0 "'),
    ('Result, Value: "-1,234.50 "', "-1,234.50"),
])
@pytest.mark.parametrize("rest", ["", ", Secondary Actions: Copy", ", help: x", ", 描述: x",
                                  ", Row 2: x", " | 9 button Clear", "   | 9 button Clear",
                                  " [9 button Clear]"])
def test_a_number_is_found_in_either_form_the_driver_writes(text, value, rest):
    assert _shows_new(text, result("7", rest), result(value, rest))


@pytest.mark.parametrize("text", ["Value: 84", 'Value: "84"', 'Value: "84 "', 'Value: "84'])
@pytest.mark.parametrize("value", [
    "184", '"184 "', "84.5", '"84.5 "', "3.84", '"3.84 "', "-84", '"-84 "', "840", "84,000", '"84,000 "',
    '"84 + "', "84 +", '"8 4 "', "84%", "84/2", "８４", '"８４ "', '"84\u00a0"', '"84\u3000"', "“84”", "'84'",
    '"\\"84\\""', "84, Main St, Actions: Copy",
])
def test_another_value_is_not_the_number(text, value):
    assert not _shows_new(text, result("7"), result(value))


@pytest.mark.parametrize("text, value", [
    ("Value: 1", "1,234"), ("Value: 1", '"1,234 "'), ("Value: 1000", '"1,000 "'), ("Value: 3.5", '"3.50 "'),
    ("Value: 7", '"007 "'), ('Value: "25 + "', "25"), ('Value: "8 4"', "84"),
    ("Value: Ada", '"Ada "'), ('Value: "Ada "', '"Ada"'), ('Value: "Ada"', '"ada"'), ('Value: “84”', "84"),
])
def test_a_value_is_not_rewritten_to_fit(text, value):
    assert not _shows_new(text, result(""), result(value))


@pytest.mark.parametrize("before, after", [("84", '"84 "'), ('"84 "', "84"), ("57", "57"), ('"84 "', '"84 "')])
@pytest.mark.parametrize("text", ["Value: 84", 'Value: "84 "', "Result, Value: 57"])
@pytest.mark.parametrize("rest", ["", ", Secondary Actions: Copy", ", help: x", ", 描述: x"])
def test_the_same_value_written_another_way_is_not_new(text, before, after, rest):
    assert not _shows_new(text, result(before, rest), result(after, rest))


def test_a_wider_column_is_not_a_new_value():
    assert not _shows_new("Value: 84", result("84", "  | 9 button Clear"), result("84", " | 9 button Clear"))


def inline(value: str) -> str:
    return f"\t5 slider Volume [6 container Position: left, Value: {value}]\n"


@pytest.mark.parametrize("text", ["Value: 84", 'Value: "84 "', 'Value: "84'])
@pytest.mark.parametrize("value", ["84", '"84 "'])
def test_a_number_at_the_end_of_a_child_written_in_its_parents_line(text, value):
    own_line = f"\t5 slider Volume\n\t\t6 container Position: left, Value: {value}\n"
    assert _shows_new(text, inline("7"), inline(value))
    assert not _shows_new(text, inline("84"), inline('"84 "'))
    assert not _shows_new(text, inline('"84 "'), inline("84"))
    assert not _shows_new(text, inline(value), own_line)
    assert not _shows_new(text, inline("7"), inline("84.5"))


@pytest.mark.parametrize("text", ["Value: 84", 'Value: "84 "'])
def test_a_field_whose_name_only_ends_in_value_is_not_the_value(text):
    assert not _shows_new(text, "\t7 text MaxValue: 7\n", "\t7 text MaxValue: 84\n")


def test_another_control_with_the_number_is_not_the_one_named():
    other = "\t8 text (read-only) Memory, Value: {}\n"
    assert not _shows_new('Result, Value: "84 "', result("7") + other.format("1"), result("7") + other.format("84"))


@pytest.mark.parametrize("text, value", [
    ("Value: 84", "84"), ('Value: "84 "', '"84 "'), ('"84 "', '"84 "'), ('Value: "Ada "', '"Ada "'),
    ("Value: 84, Secondary", "84, Secondary Actions: Copy"), ('Value: "84', '"84 "'), ("Result", "84"),
])
def test_text_as_the_tree_writes_it_is_still_found(text, value):
    assert _shows_new(text, None, result(value))


def presses(keys: str) -> list:
    return [SimpleNamespace(kind="click", label=f"button {key}", text=None) for key in keys]


@pytest.mark.parametrize("text, value", [('Value: "84 "', "84"), ("Value: 84", '"84 "'), ('Value: "84', "84")])
def test_a_result_in_the_other_form_proves_the_task_and_the_plans_own_digits_do_not(text, value):
    assert not check_is_input(text, presses("12×7="), result("0"), result(value))
    assert check_is_input(text, presses("84"), result("0"), result(value))


class ValueCalculator(Calculator):
    """Its result is also a named field, as Windows Calculator writes it."""

    def tree(self) -> str:
        return super().tree() + f"\t99 text (read-only) Result, Value: {self.display}\n"


@pytest.mark.parametrize("text, finished", [('Value: "56 "', True), ('Value: "5 "', False)])
async def test_a_plan_whose_last_check_is_in_the_other_form_finishes(text, finished):
    last = press(24, "等于") | {"expect": {"kind": "tree_text", "text": text}}
    outcome = await runner(ValueCalculator(), timeouts={"tree_text": 0.05, "screen_change": 0.05, "none": 0})(
        plan(press(9, "7"), press(12, "乘"), press(10, "8"), last, done=True, summary="It shows 56."))
    assert bool(outcome.finished) is finished
