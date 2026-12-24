"""A keypad reaches the model as one line that says it can be typed; its keys' numbers are there when they are needed."""

import json

import pytest

from openskydive_bridge.screen_keys import ScreenKeys

HEAD = "Window 0, App: \"win32calc\"; computer.app('application:1a').read(window=0).\nTree: full\n0 window Calculator\n"
KEYS = ("\t\t9 button Memory clear | 15 button Memory recall\n"
        "\t\t11 button 7 | 17 button 8 | 22 button 9 | 28 button Divide     | 34 button Percentage\n"
        "\t\t12 button 4 | 18 button 5 | 23 button 6 | 30 button Subtract   | \n"
        "\t\t13 button 1 | 19 button 2 | 24 button 3\n"
        "\t\t14 button 0 | 36 button Equals")
TAIL = '\n\t40 button Minimize | 41 button (reported disabled) Maximize | 42 button Close'
CALC = HEAD + "\t8 dialog\n" + KEYS + TAIL
LINE = ('\t\ton-screen keys, typed all at once with app.type_text("...", window=0): Memory clear, Memory recall, 7, 8, 9, '
        "Divide, Percentage, 4, 5, 6, Subtract, 1, 2, 3, 0, Equals (read again to click one)")
SHORT = HEAD + "\t8 dialog\n" + LINE + TAIL
NOT_SHOWN = ("Action [dispatched]: win32calc / insert. Dispatched the characters, but the window may not have taken "
             "them. No text in the window changed. Read it before typing again.\n\n")
READ = ("computer_use", {"code": "print(app.read())"})
TYPE = ("computer_use", {"code": 'app.type_text("12*7=", window=0)'})


def _show(keys, text, call=READ):
    return "".join(keys.show([text], *call))


def _row(*names, depth=1):
    return "\t" * depth + " | ".join(f"{i} button {name}" for i, name in enumerate(names, 1))


def test_a_keypad_is_one_line_and_the_rest_of_the_window_stays():
    assert _show(ScreenKeys(), CALC) == SHORT


def test_a_second_look_lists_the_keys_with_their_numbers():
    keys = ScreenKeys()
    _show(keys, CALC)
    assert _show(keys, CALC) == CALC
    assert _show(keys, CALC) == CALC


@pytest.mark.parametrize("call", [
    TYPE,
    ("run_plan", {"steps": [{"kind": "type", "text": "12*7="}]}),
    ("run_plan", json.dumps({"steps": [{"kind": "type", "text": "12*7="}]})),
])
def test_after_typing_that_arrived_the_keypad_is_one_line_again(call):
    keys = ScreenKeys()
    _show(keys, CALC)
    assert _show(keys, CALC, call) == SHORT


@pytest.mark.parametrize("call", [
    ("run_plan", {"steps": [{"kind": "click", "title": "type 5", "element": 18}]}),
    ("run_plan", "not json"),
    ("run_plan", {"steps": ["type"]}),
    ("run_plan", None),
])
def test_a_plan_that_only_clicks_gets_the_numbers(call):
    keys = ScreenKeys()
    _show(keys, CALC)
    assert _show(keys, CALC, call) == CALC


def test_typing_that_did_not_arrive_gives_the_numbers():
    keys = ScreenKeys()
    _show(keys, CALC)
    assert _show(keys, NOT_SHOWN + CALC, TYPE) == NOT_SHOWN + CALC


def test_two_trees_in_one_reply_are_both_short():
    assert ScreenKeys().show([CALC, "\n\n", CALC], *READ) == [SHORT, "\n\n", SHORT]


def test_another_window_and_the_next_task_begin_with_one_line():
    keys = ScreenKeys()
    _show(keys, CALC)
    other = CALC.replace("application:1a", "application:2b")
    assert LINE in _show(keys, other)
    keys.forget()
    assert _show(keys, CALC) == SHORT


@pytest.mark.parametrize("row", [
    _row(*range(0, 11)),                                     # a grade from 0 to 10
    _row(*range(0, 16)),                                     # floors
    _row(*range(1, 32)),                                     # a calendar
    _row(*range(1, 10)),                                     # no zero
    _row(*range(0, 9), "9, Value: 1"),                       # a digit with a value of its own
    _row(*range(0, 9)) + "\n" + _row("9", depth=2),          # not side by side
])
def test_other_buttons_are_left_alone(row):
    assert _show(ScreenKeys(), HEAD + row + TAIL) == HEAD + row + TAIL


def test_a_double_zero_is_a_key():
    assert "0, 00, 1" in _show(ScreenKeys(), HEAD + _row("0", "00", *range(1, 10)))


def test_text_that_is_no_window_is_left_alone():
    assert _show(ScreenKeys(), KEYS) == KEYS
