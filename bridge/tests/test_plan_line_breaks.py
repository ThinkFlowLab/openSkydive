"""A type step with a text of several lines (Windows): it is pasted, and a terminal may run it."""

import json
from dataclasses import replace

import pytest

from openskydive_bridge.code_loop import PLAN_TYPE_HINT, plan_limit_note, plan_paused_note
from openskydive_bridge.plan_steps import (
    MAX_PASTE_CHARS,
    MAX_TYPE_CHARS,
    Expect,
    InvalidStep,
    Step,
    check_is_input,
    clicked_field,
    focus_may_be_secret,
    input_arrived,
    is_entry,
    may_open_a_window,
    read_plan,
    read_step,
    step_code,
    text_rule,
)

from .test_foreground_shortcut import authorizer_for
from .test_plan_runner import Calculator, opens_a_sheet, plan, press, runner

TWO = "one\ntwo"
SECRET = "Tree: full\n0 window Sign in\n\t2 text field Name\n\t3 secure text field Password"


@pytest.fixture(autouse=True)
def windows(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.plan_steps.sys.platform", "win32")


def typing(text: str, **fields) -> dict:
    return {"kind": "type", "title": "Type the lines", "text": text, **fields}


def typed(text: str, element: int | None = None) -> Step:
    return Step("type", "Type", Expect(), element=element, text=text)


@pytest.mark.parametrize("breaks", ["\n", "\r\n", "\r"])
def test_a_text_with_line_breaks_is_one_step_on_windows(breaks):
    text = breaks.join(f"line {n}" for n in range(1, 21))
    [step] = read_plan(plan(typing(text)), None).steps
    assert step.text == text and step.expect.kind == "screen_change"  # no tree shows a text of several lines as typed
    assert step_code("Notepad", step) == f"computer.app(\"Notepad\").paste({json.dumps(text)})"
    assert step_code("Notepad", replace(step, window=1)).endswith(", window=1)")
    assert ".type_text(" in step_code("Notepad", replace(step, text="one line"))


def test_several_lines_may_be_longer_than_a_line_that_is_typed():
    longest = "a\n" * (MAX_PASTE_CHARS // 2)
    assert read_plan(plan(typing(longest)), None).steps[0].text == longest
    for text, most in ((longest + "a", MAX_PASTE_CHARS), ("a" * (MAX_TYPE_CHARS + 1), MAX_TYPE_CHARS)):
        with pytest.raises(InvalidStep, match=str(most)):
            read_plan(plan(typing(text)), None)
        with pytest.raises(InvalidStep, match=str(most)):
            read_step(typing(text, expect={"kind": "none"}), None)


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_elsewhere_the_driver_types_one_line_only(monkeypatch, platform):
    monkeypatch.setattr("openskydive_bridge.plan_steps.sys.platform", platform)
    with pytest.raises(InvalidStep, match="one line"):
        read_step(typing(TWO, expect={"kind": "none"}), None)


@pytest.mark.parametrize("text", ["a\tb", "a\x1bb", "a\x00b"])
def test_other_control_characters_are_refused(text):
    with pytest.raises(InvalidStep, match="control"):
        read_step(typing(text, expect={"kind": "none"}), None)


def test_the_model_is_told_what_a_text_may_hold():
    assert "line breaks" in text_rule("win32")
    assert not any("line breaks" in text_rule(platform) for platform in ("darwin", "linux"))


def test_several_lines_may_change_more_than_the_field():
    lines, line = typed(TWO), typed("one")
    assert may_open_a_window(lines) and not is_entry(lines)
    assert not may_open_a_window(line) and is_entry(line)


def test_input_to_the_focus_after_unchecked_lines_is_not_run():
    save = {"kind": "key", "title": "Save", "text": "ctrl+s", "expect": {"kind": "screen_change"}}
    unchecked = read_plan(plan(typing(TWO, expect={"kind": "none"}), save), None)
    assert len(unchecked.steps) == 1 and "may have opened a dialog" in unchecked.cut
    assert not read_plan(plan(typing(TWO, expect={"kind": "screen_change"}), save), None).cut


def test_after_lines_the_focus_is_not_known():
    assert focus_may_be_secret(SECRET, [typed(TWO, element=2)])
    assert not focus_may_be_secret(SECRET, [typed("one", element=2)])
    click = Step("click", "Name", Expect(), element=2, label="text field Name")
    assert clicked_field([click, typed("one", element=2)]) is click
    assert clicked_field([click, typed(TWO, element=2)]) is None


def test_a_check_for_one_of_the_typed_lines_is_the_plans_own_input():
    assert check_is_input("two", [typed(TWO)], "4 text field", "4 text field two")


@pytest.mark.parametrize("shown", ["1\n2\n3", "1\\n2\\n3", "1\\r2\\r3", "1\\r\\n2\\r\\n3", "1 2 3"])
def test_a_check_for_all_the_typed_lines_is_the_plans_own_input(shown):
    """The driver writes a document's text as JSON, and Notepad's line breaks as \\r (Windows 12-29)."""
    assert check_is_input(shown, [typed("1\n2\n3")], "2 document", f'2 document Document text: "{shown}"')
    assert not check_is_input("Saved", [typed("1\n2\n3")], "2 document", "2 document Saved")


def test_a_check_for_indented_lines_is_the_plans_own_input():
    shown = "a\\r  b\\r  c"
    assert check_is_input(shown, [typed("a\n  b\n  c")], "2 document", f'2 document Document text: "{shown}"')


async def test_lines_said_to_be_harmless_are_judged_again_where_a_return_is():
    """A terminal may show a question after a screen change, and a line answers it."""
    change = press(17, "1") | {"expect": {"kind": "screen_change"}}
    tab = {"kind": "key", "title": "Next", "text": "tab", "expect": {"kind": "none"}}
    lines, line = (typing(text, risky=False, expect={"kind": "none"}) for text in (TWO, "one"))
    for steps, harmless in (([change, lines], False), ([tab, lines], False), ([lines], True), ([change, line], True)):
        desktop, words = Calculator(), []
        act = desktop.act

        async def noted(title, code, *, ready=None, act=act, words=words, **word):
            words.append(word)
            return await act(title, code, ready=ready)

        desktop.act = noted
        await runner(desktop)(plan(*steps))
        assert words[-1] == ({"harmless": True} if harmless else {})


def test_a_cut_step_with_lines_says_that_part_of_the_text_may_be_there():
    code = step_code("Notepad", typed(TWO))
    assert PLAN_TYPE_HINT in plan_limit_note(15, code=code) and PLAN_TYPE_HINT in plan_paused_note(code=code)


def test_lines_are_not_said_to_have_arrived():
    before, after = "Tree: full\n2 text field Name, Value: a", "Tree: full\n2 text field Name, Value: one two"
    step = Step("type", "Type", Expect("tree_text", "one two"), element=2, text=TWO)
    assert input_arrived(step, [step], before, before, after, True, False) is None


async def test_lines_for_a_dialog_that_opened_are_asked_about_as_a_line_is():
    for text in (TWO, "one"):
        desktop = Calculator()
        desktop.after_press = opens_a_sheet
        await runner(desktop)(plan(press(17, "1") | {"expect": {"kind": "screen_change"}},
                                   typing(text, expect={"kind": "none"})))
        assert desktop.risky == [False, True]


async def test_the_log_has_no_text():
    desktop = Calculator()
    outcome = await runner(desktop)(plan(typing(TWO, expect={"kind": "none"})))
    assert outcome.records[0]["text_len"] == len(TWO) and "two" not in str(outcome.records)


@pytest.mark.parametrize("app", ["cmd", "notepad"])
@pytest.mark.parametrize("confirm", [True, False])
async def test_lines_are_asked_about_where_a_return_is(app, confirm):
    allow, _, questions = authorizer_for(confirm=confirm)
    code = step_code(app, read_step(typing("dir\nwhoami", window=0, expect={"kind": "none"}), None))
    await allow("Type the lines", code)
    returned, _, pressed = authorizer_for(confirm=confirm)
    await returned("Go on", f'computer.app("{app}").press_key("Return", window=0)')
    assert bool(questions) is bool(pressed) is (app == "cmd" and confirm)


@pytest.mark.parametrize("text, asked", [("\n", True), ("\r\n", True), ("\ndir", True), (" \ndir", True), ("dir\nwhoami", False)])
async def test_harmless_lines_do_not_run_what_stands_at_the_prompt_unasked(text, asked):
    """An empty first line is a Return alone: it runs a command that the step does not show."""
    allow, _, questions = authorizer_for(confirm=True)
    await allow("Type", step_code("cmd", typed(text)), harmless=True)
    assert bool(questions) is asked


# A zero-width space, a byte order mark, a direction mark, a soft hyphen, a tag, a variation selector, an accent on
# nothing, an unassigned character, an empty Braille cell, the four fillers of Hangul, two blank hieroglyphs and an
# empty notehead.
@pytest.mark.parametrize("unseen", ["\u200b", "\ufeff", "\u200e", "\u00ad", "\U000e0041", "\ufe0f", "\u0301", "\u0378",
                                    "\u2800", "\u3164", "\u115f", "\u1160", "\uffa0",
                                    "\U00013441", "\U00013442", "\U0001d159", " \u200b\u2800 "], ids=ascii)
async def test_text_that_nobody_sees_does_not_run_what_stands_at_the_prompt_unasked(unseen):
    in_window = Step("type", "Type", Expect(), window=0, text=unseen)
    steps = ([replace(in_window, text=f"{unseen}\n")], [replace(in_window, text=f"{unseen}\r\ndir")],
             [in_window, Step("key", "Go on", Expect(), window=0, text="return")])
    for sent in steps:
        allow, _, questions = authorizer_for(confirm=True)
        for step in sent:
            await allow(step.title, step_code("cmd", step), harmless=True)
        assert len(questions) == 1, sent


@pytest.mark.parametrize("text", ["\u200bdir", "e\u0301cho", "echo \u4f60\u597d", "\u4f60\u597d", "\U0001f600", ".", "dir\u200b\n"], ids=ascii)
async def test_a_harmless_command_that_shows_is_not_asked_about(text):
    allow, _, questions = authorizer_for(confirm=True)
    await allow("Type", step_code("cmd", typed(text)), harmless=True)
    assert not questions
