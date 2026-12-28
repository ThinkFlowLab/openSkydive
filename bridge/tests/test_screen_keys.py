"""A keypad reaches the model as one line that says it can be typed; its keys' numbers are there when needed."""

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
LINE = ("\t\t9 button Memory clear | 15 button Memory recall\n"
        "\t\t28 button Divide | 34 button Percentage\n"
        "\t\t30 button Subtract\n"
        "\t\t36 button Equals\n"
        '\t\ton-screen keys, typed all at once with app.type_text("...", window=0) as the characters of a keyboard, '
        "such as + - * / =, not as these button names: 7, 8, 9, 4, 5, 6, 1, 2, 3, 0 (read again to click one)")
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


def test_only_names_of_one_character_are_keys_and_the_other_buttons_stay_as_they_were():
    shown = _show(ScreenKeys(), HEAD + _row(*range(10), "+", "=", "00", "Pay now", "Delete all"))
    assert shown.startswith(HEAD + "\t13 button 00 | 14 button Pay now | 15 button Delete all\n\ton-screen keys")
    assert "0, 1, 2, 3, 4, 5, 6, 7, 8, 9, +, = (read again" in shown


PAD_NAMES = ("Seven", "Eight", "Nine", "Four", "Five", "Six", "One", "Two", "Three", "Zero")
PAD_FACES = "7894561230"


def _faced(names, faces, depth=2, first=61):
    """Buttons as Windows 11's Calculator lists them: a name in words, and under it the text drawn on the key."""
    tabs, numbers = "\t" * depth, range(first, first + 2 * len(names), 2)
    return "\n".join(f"{tabs}{n} button {name}, Visual label: {n + 1}\n{tabs}\t{n + 1} text (read-only) {face}"
                     for n, name, face in zip(numbers, names, faces, strict=True))


STORE_HEAD = "Window 0: \"Calculator\", App: \"Calculator\"; computer.app('application:e0').read(window=0).\nTree: full\n"
STORE_TOP = ('\t15 text (heading level 1) "Display is 0"\n\t33 container Display controls\n'
             + _faced(["Clear"], ["C"], first=38) + "\n\t60 container Number pad\n")
STORE_END = "\n\t49 container Standard operators\n" + _faced(["Plus", "Equals"], ["\ue948", "\ue94e"], first=90)


def _store(names=PAD_NAMES, faces=PAD_FACES):
    return STORE_HEAD + STORE_TOP + _faced(names, faces) + STORE_END


@pytest.mark.parametrize("names", [
    PAD_NAMES, ("Sieben", "Acht", "Neun", "Vier", "Fünf", "Sechs", "Eins", "Zwei", "Drei", "Null"),
])
def test_a_keypad_whose_digits_are_drawn_on_named_keys_is_one_line_in_any_language(names):
    shown = _show(ScreenKeys(), _store((*names, "Decimal separator"), PAD_FACES + "."))
    assert shown.startswith(STORE_HEAD + STORE_TOP + "\t\ton-screen keys, typed all at once")
    assert shown.endswith("7, 8, 9, 4, 5, 6, 1, 2, 3, 0, . (read again to click one)" + STORE_END)


def test_the_numbers_of_named_keys_come_back_on_a_second_look():
    keys = ScreenKeys()
    assert _show(keys, _store()) != _store()
    assert _show(keys, _store()) == _store()
    assert _show(keys, _store(), TYPE) != _store()


def test_named_keys_whose_drawn_text_is_no_character_to_type_keep_their_lines():
    """"C" on Clear is no letter to type, and a symbol such as a tick is no character of a keyboard."""
    others = _faced(["Clear", "Backspace", "Pay now", "Submit payment", "Delete everything"],
                    ["C", "\ue94f", "Pay", "\u2713", "\u00d7"], first=81)
    shown = _show(ScreenKeys(), STORE_HEAD + _faced(PAD_NAMES, PAD_FACES) + "\n" + others)
    assert shown.startswith(STORE_HEAD + others + "\n\t\ton-screen keys")
    assert "1, 2, 3, 0 (read again" in shown


@pytest.mark.parametrize("text", [
    _store((*PAD_NAMES, "Ten"), (*PAD_FACES, "10")),                                 # a grade from 0 to 10
    _store(PAD_NAMES[:-1], PAD_FACES[:-1]),                                          # no zero
    _store([f"Open channel {face}" for face in PAD_FACES]),                          # a name that says more
    _store().replace("Visual label: 62", "Visual label: 99"),                        # the text is not that key's
    _store().replace("Visual label: 62", 'Visual label: 62, Shortcut: "Alt, 7"'),    # a key that says more
])
def test_other_named_buttons_are_left_alone(text):
    assert _show(ScreenKeys(), text) == text


def test_a_read_cut_off_after_a_named_key_stays_as_it_is():
    text = STORE_HEAD + _faced(PAD_NAMES, PAD_FACES).rsplit("\n", 1)[0]
    assert _show(ScreenKeys(), text) == text


@pytest.mark.parametrize("pad", [
    _faced(PAD_NAMES[:-1], PAD_FACES[:-1]) + "\n\t\t90 button 0",
    "\t\t60 button 7\n" + _faced(PAD_NAMES[1:], PAD_FACES[1:]),
])
def test_a_keypad_of_named_and_plain_keys_is_one_line_and_loses_nothing_beside_it(pad):
    shown = _show(ScreenKeys(), STORE_HEAD + STORE_TOP + pad + STORE_END)
    assert shown.startswith(STORE_HEAD + STORE_TOP + "\t\ton-screen keys")
    assert shown.endswith("7, 8, 9, 4, 5, 6, 1, 2, 3, 0 (read again to click one)" + STORE_END)


def test_a_sum_left_open_on_a_keypad_of_named_keys_is_told():
    keys = ScreenKeys()
    _show(keys, _store())
    _show(keys, TYPED.replace("application:1a", "application:e0"), _code("99-42"))
    assert _show(keys, _store().replace("Display is 0", "Display is 42")).endswith(SAID)
    assert _show(keys, _store().replace('(heading level 1) "Display is 0"', "(42)")).endswith(SAID)


def test_text_that_is_no_window_is_left_alone():
    assert _show(ScreenKeys(), KEYS) == KEYS


TYPED = ("Window 0: \"Calculator\", App: \"win32calc\"; computer.app('application:1a').read(window=0).\n"
         "Tree: not requested\n\n"
         "Action [dispatched]: #1 Window 0 / insert. The original window's input queue accepted the characters. "
         "Read the window to verify their effect.")
KEY = "\nAction [dispatched]: #2 Window 0 / key. The original window's input queue accepted the key messages."
SAID = ('\n\nNothing shows yet that "99-42", typed last, was worked out: it did not end with = or Return, and the 42 '
        "in the window is the last number typed.")


def _display(history, result):
    """The display as the driver read it, in a run that then reported 99 - 42 = 42."""
    return (f'\t\t\t4 text (read-only) Running History, Value: "{history}"\n\t\t\t5 text Memory\n'
            f'\t\t\t6 text (read-only, reports focus) Result, Value: "{result} "\n\t\t\t7 text {result}\n')


def _calc(history, result):
    return HEAD + "\t3 dialog\n" + _display(history, result) + "\t8 dialog\n" + KEYS + TAIL


def _code(text, then=""):
    return "computer_use", json.dumps({"code": f'app.type_text("{text}", window=0){then}'})


def _after(call, reply, screen, look=READ):
    keys = ScreenKeys()
    _show(keys, CALC)
    return _show(keys, reply, call), _show(keys, screen, look)


def test_a_sum_that_was_not_worked_out_is_told_from_a_result():
    typed, read = _after(_code("12*7=25+18=99-42"), TYPED, _calc("99 - ", "42"))
    assert typed == TYPED  # nothing on the screen was read yet
    assert read.endswith(SAID)


@pytest.mark.parametrize("printed", [
    "['\\t\\t\\t6 text (read-only, reports focus) Result, Value: \"42 \"']",
    "~\t\t\t7 text 42",
    "7 text Display is 42",
])
def test_what_the_code_printed_of_the_window_is_enough(printed):
    assert _after(_code("99-42"), TYPED, printed)[1] == printed + SAID


def test_a_clear_key_typed_first_changes_nothing():
    assert '"C99-42", typed last, was worked out' in _after(_code("C99-42"), TYPED, _calc("99 - ", "42"))[1]


@pytest.mark.parametrize(("typed", "result"), [("6-3", "3"), ("4/2", "2")])
def test_a_result_that_is_the_last_number_is_not_called_wrong(typed, result):
    """An app that works sums out as they are typed shows the same: nothing tells the two apart."""
    said = _after(_code(typed), TYPED, _calc("", result))[1].split("\n\n")[-1]
    assert said == (f'Nothing shows yet that "{typed}", typed last, was worked out: it did not end with = or Return, '
                    f"and the {result} in the window is the last number typed.")


def test_typing_and_reading_in_one_call_is_told_at_once():
    reply = _calc("99 - ", "42") + "\n\n" + TYPED
    assert _after(_code("99-42", "\\nprint(app.read())"), reply, "")[0].endswith(SAID)


def test_a_plan_that_ends_with_typing_is_told_too():
    call = "run_plan", {"steps": [{"kind": "type", "text": "12*7="}, {"kind": "type", "text": "99-42"}]}
    ran = "1. first -> ok (run 9 ms)\n2. last -> ok (run 9 ms)\n\nThe app now:\n\n"
    assert _after(call, ran + _calc("99 - ", "42"), "")[0].endswith(SAID)
    stopped = "1. first -> ran, but the check failed\nSteps after 1 were not run.\n\nThe app now:\n\n"
    assert "typed last" not in _after(call, stopped + _calc("99 - ", "42"), "")[0]


def _step(kind, text=None, **extra):
    return {"kind": kind, "title": kind, "expect": {"kind": "none"}, **({"text": text} if text else {}), **extra}


def _plan(*steps):
    return "run_plan", {"app": "Calculator", "steps": list(steps)}


OK = "ok: the app shows '3' (run 1 ms, check 1 ms)"
SENT = "sent, not verified (run 1 ms, check 0 ms)"
NO = "Not run: the user chose Skip. Do something else, or finish."


def _ran(steps, *results, screen):
    """A plan's reply: a line for each step it came to, and the app now."""
    lines = [f"{n}. {step['title']} -> {result}" for n, (step, result) in enumerate(zip(steps, results), 1)]
    return "\n".join(lines) + f"\n\nThe app now:\n\n{screen}"


@pytest.mark.parametrize("ran", [OK, SENT])
@pytest.mark.parametrize("typed_by", ["code", "plan"])
@pytest.mark.parametrize("works_it_out", [_step("key", "return"), _step("click", element=36, label="Equals")])
def test_a_later_plan_that_works_the_sum_out_ends_it(typed_by, works_it_out, ran):
    keys = ScreenKeys()
    _show(keys, CALC)
    types = _step("type", "6-3")
    call, reply = (_code("6-3"), TYPED) if typed_by == "code" else (
        _plan(types), _ran([types], ran, screen=_calc("6 - ", "3")))
    _show(keys, reply, call)
    assert "typed last" in _show(keys, _calc("6 - ", "3"))
    assert "typed last" not in _show(keys, _ran([works_it_out], ran, screen=_calc("", "3")), _plan(works_it_out))
    assert "typed last" not in _show(keys, _calc("", "3"))


@pytest.mark.parametrize("end", ["\r", "\r\n", "\n", "="])
def test_every_way_to_end_a_sum_in_a_plans_text_counts(end):
    steps = [_step("type", f"6-3{end}")]
    assert "typed last" not in _after(_plan(*steps), _ran(steps, OK, screen=_calc("", "3")), "")[0]


@pytest.mark.parametrize("result", [
    NO, "not run: window 0 is not the app's current window, which is window 3", "shown to the user, not run",
    "failed: the driver did not answer in time; this step may or may not have run",
    "ran, but no text in the window changed: it may not have taken effect. Read the app before trying it again.",
])
def test_text_a_plan_did_not_surely_type_is_not_called_typed(result):
    steps = [_step("key", "escape"), _step("type", "99-42")]
    assert "typed last" not in _after(_plan(*steps), _ran(steps, OK, result, screen=_calc("", "42")), "")[0]


def test_what_was_typed_before_a_step_that_did_not_run_was_typed_last():
    steps = [_step("type", "99-42"), _step("wait", seconds=1), _step("click", element=36, label="Equals")]
    assert _after(_plan(*steps), _ran(steps, OK, OK, NO, screen=_calc("99 - ", "42")), "")[0].endswith(SAID)
    late = "failed: the driver did not answer in time; this step may or may not have run"
    assert "typed last" not in _after(_plan(*steps), _ran(steps, OK, OK, late, screen=_calc("", "42")), "")[0]


def test_a_plan_that_did_nothing_leaves_what_was_typed_before_it():
    keys, steps = ScreenKeys(), [_step("type", "=")]
    _show(keys, CALC)
    _show(keys, TYPED, _code("99-42"))
    assert _show(keys, _ran(steps, NO, screen=_calc("99 - ", "42")), _plan(*steps)).endswith(SAID)


def test_it_is_said_until_the_sum_is_worked_out():
    keys = ScreenKeys()
    _show(keys, CALC)
    _show(keys, TYPED, _code("99-42"))
    assert _show(keys, _calc("99 - ", "42")).endswith(SAID)
    assert _show(keys, _calc("99 - ", "42")).endswith(SAID)
    assert "typed last" not in _show(keys, TYPED + KEY, ("computer_use", {"code": 'app.press_key("Return", window=0)'}))
    assert "typed last" not in _show(keys, _calc("0 + ", "42"))


@pytest.mark.parametrize(("call", "reply", "screen"), [
    (_code("12*7=25+18=99-42="), TYPED, _calc("", "57")),
    (_code("99-42\\\\n"), TYPED, _calc("", "57")),
    (_code("0+42="), TYPED, _calc("", "42")),                             # a result that is the last number
    (_code("99-42", '\\napp.press_key("Return")'), TYPED + KEY, _calc("", "57")),
    (_code("99-42"), TYPED, _calc("", "57")),                             # worked out as it is typed
    (_code("99-42"), TYPED, _calc("99 - 42", "57")),
    (_code("5550142"), TYPED, _calc("", "5550142")),                      # one number is no sum
    (_code("99-42"), TYPED, "Window 1, App: \"notes\"; computer.app('application:2b').read(window=1).\n\t7 text 42"),
    (_code("99-42"), TYPED.replace("application:1a", "application:2b"), "7 text 42"),  # typed into no keypad
    (_code("99-42"), NOT_SHOWN + TYPED, _calc("", "42")),
    (("computer_use", {"code": 'for s in ("12*7", "99-42"): app.type_text(s)'}), TYPED, _calc("99 - ", "42")),
])
def test_nothing_is_said_of_other_entries(call, reply, screen):
    assert not any("typed last" in text for text in _after(call, reply, screen))


def test_the_next_task_does_not_hear_of_it():
    keys = ScreenKeys()
    _show(keys, CALC)
    _show(keys, TYPED, _code("99-42"))
    keys.forget()
    assert "typed last" not in _show(keys, _calc("99 - ", "42"))
