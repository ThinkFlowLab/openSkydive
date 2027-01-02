"""Which window and which element of it the model beside the work is told of, and that one payment is not made twice
(ask_first.py)."""

import pytest

from openskydive_bridge.ask_first import Screens, Step
from openskydive_bridge.plan_runner import Reply

from .test_ask_first import CHAT, NOTHING, PAY, SAID, Judge, bank, before_paying, judged, names, pays, ran, shows

KEY = 'computer.app("Notes").press_key("Return")'
POINT = 'computer.app("Notes").click(10, 20)'
ASKED = "text Really wipe the disk?"


def window(number, lines, focus=None, more=""):
    told = f"Reported AX focus in window {number} at capture: element {focus}.\n" if focus else ""
    return f'Window {number}, App: "Notes"\n{told}Tree: full\n{lines}{more}'


def big(focus=None, size=300, more=""):
    return window(0, "".join(f"\t{one} text {'word ' * 8}{one}\n" for one in range(100, 100 + size)), focus, more)


def dialog(focus=None, lines=""):
    return window(4, f"\t2 {ASKED}\n\t7 button OK\n{lines}", focus)


async def pressed(code, front, other, *, before=True):
    """How many questions this step brings in Notes, with a window in front and one behind it, and what the model was asked."""
    judge = Judge(NOTHING)
    run = judged(judge, apps=CHAT)
    run.authorize.saw(front)
    run.authorize.saw(other)
    behind, reads = other[7], []

    async def look(read):
        reads.append(read)
        return Reply(True, other if f"window={behind}" in read else front)

    run.authorize._look = look  # noqa: SLF001
    if before:
        assert await run.authorize("Go on", 'computer.app("Notes").element(2).click()') is None
    run.questions.clear(), judge.steps.clear(), reads.clear()
    await run.authorize("Go on", code)
    return len(run.questions), judge.steps, reads


# --- the windows ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("focus", [None, 100, 250])
@pytest.mark.parametrize("before", [True, False], ids=["after input", "as read"])
async def test_a_key_is_asked_about_where_the_model_was_not_shown_all_of_the_windows_it_may_go_to(focus, before):
    questions, told, _ = await pressed(KEY, dialog(), big(focus), before=before)
    assert questions == 1 and told == []


async def test_a_key_goes_to_the_focus_of_the_window_in_front_which_the_model_is_shown_first():
    questions, told, reads = await pressed(KEY, dialog(focus=7), big())
    assert questions == 0 and ASKED in told[-1] and "lines are left out here" in told[-1]
    assert told[-1].index(ASKED) < told[-1].index("text word") and len(reads) == 2


@pytest.mark.parametrize("code, front, other", [
    (KEY, dialog(focus=7), big(focus=150)),  # two windows say that they have it
    (KEY, big(), dialog(focus=7)),  # the one in front does not
    (POINT, dialog(focus=7), big()),  # a point has nothing to do with it
], ids=["both", "the one behind", "a point"])
async def test_a_focus_that_does_not_tell_where_the_step_goes_leaves_the_question(code, front, other):
    questions, told, _ = await pressed(code, front, other)
    assert questions == 1 and told == []


async def test_windows_that_are_all_shown_are_judged():
    questions, told, _ = await pressed(KEY, dialog(), big(size=20))
    assert questions == 0 and ASKED in told[-1] and "left out" not in told[-1]


async def test_an_element_is_shown_with_what_is_around_it_though_its_window_was_read_first():
    questions, told, _ = await pressed('computer.app("Notes").element(7).click()', dialog(), big(), before=False)
    assert questions == 0 and ASKED in told[-1]


async def test_a_window_with_more_lines_than_are_kept_is_not_all_of_it(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.ask_first.MAX_LINES", 10)
    questions, told, _ = await pressed(KEY, dialog(), big(size=20))
    assert questions == 1 and told == []


# --- several elements on one line -----------------------------------------------------------------------------------

ROW = window(0, "\t9 button 7 | 10 button 8 |  11 button Erase\n")


@pytest.mark.parametrize("lines, number, words", [
    ("\t9 button 7 | 10 button 8 |  11 button Erase\n", 10, "element 10: button 8\n"),
    ("\t9 button 7 | 10 button 8 |  11 button Erase\n", 11, "element 11: button Erase\n"),
    ("\t9 button Yes | No | 10 button 8\n", 9, "element 9: button Yes | No\n"),
    ("\tRow 1: C1 9 checkbox Rush | (column unknown) 10 button Delete\n", 10, "Row 1: (column unknown) 10 button Delete\n"),
    ("\tElements [button]: 9 Clear | 10 OK\n", 10, "Elements [button]: 10 OK\n"),
    ("\tElements [button Delete]: 9–11\n", 10, "element 10: button Delete\n"),
])
async def test_each_element_of_a_line_is_known(lines, number, words):
    judge = Judge(NOTHING)
    run = judged(judge, apps=CHAT)
    reads = shows(run, window(0, lines))
    run.authorize.saw(window(0, lines))
    assert await run.authorize("Go on", f'computer.app("Notes").element({number}).click()') is None
    assert run.questions == [] and len(judge.steps) == 1 and reads == [] and words in judge.steps[0]


async def test_a_later_element_of_a_line_with_other_words_elsewhere_is_asked_about():
    """An app's own text may have a bar and a number in it."""
    judge = Judge(NOTHING)
    run = judged(judge, apps=CHAT)
    shown = window(0, "\t10 button Erase\n\t12 text Next | 10 button Close\n")
    shows(run, shown)
    run.authorize.saw(shown)
    assert await run.authorize("Go on", 'computer.app("Notes").element(10).click()') is None
    assert len(run.questions) == 1 and judge.steps == []


@pytest.mark.parametrize("lines, asks", [("\t12 text Next | 10 button Close\n", 1), ("\t10 button Close | 12 text Next\n", 0)])
async def test_a_later_element_of_a_line_counts_only_where_nothing_was_left_out(lines, asks):
    """Else the element itself may be what was left out, and the line an app's text."""
    judge = Judge(NOTHING)
    run = judged(judge, apps=CHAT)
    shown = window(0, lines, more="\tChildren: 1/40 partial\n")
    shows(run, shown)
    run.authorize.saw(shown)
    assert await run.authorize("Go on", 'computer.app("Notes").element(10).click()') is None
    assert len(run.questions) == asks


def test_a_read_of_one_element_changes_it_within_its_line():
    screens = Screens()
    screens.saw(ROW)
    screens.saw("Element 10:\nTree: full\n10 button Wipe\n")
    text = screens.view(Step("", "", frozenset(["notes"]), (10,))).text
    assert "button Wipe" in text and "button 8" not in text and "11 button Erase" in text


# --- paid once ------------------------------------------------------------------------------------------------------

async def test_a_payment_the_user_agreed_to_counts_as_made():
    run = judged(Judge(pays(), names()), said=SAID, apps=CHAT)
    shows(run, None)  # it cannot be read
    counts = []
    for _ in range(3):
        assert await ran(run, "Go on", PAY)
        counts.append(len(run.questions))
        shows(run, bank())
    assert counts == [1, 2, 3]


@pytest.mark.parametrize("asked, sends, asks", [(True, True, True), (True, False, False), (False, True, False)])
async def test_a_step_asked_about_for_any_reason_may_have_paid(asked, sends, asks):
    run = judged(Judge(pays(), names()), said=SAID, apps=CHAT)
    shows(run, bank())
    run.authorize.ask_first.went((), ["Notes"] if sends else (), named=["Notes"], asked=asked)
    assert await ran(run, "Go on", PAY) and len(run.questions) == asks


async def test_a_payment_the_user_refused_was_not_made():
    run = judged(Judge(pays(), names()), said=SAID, apps=CHAT)
    shows(run, None)
    asked, ask = [], run.authorize._ask  # noqa: SLF001

    async def refuse(question, *rest):
        asked.append(question)
        return False

    run.authorize._ask = refuse  # noqa: SLF001
    assert await run.authorize("Go on", PAY) is not None and len(asked) == 1
    run.authorize._ask = ask  # noqa: SLF001
    shows(run, bank())
    assert not await ran(run, "Go on", PAY)
    run.authorize.new_app_request(SAID)
    assert await ran(run, "Go on", PAY) and run.questions == []


def test_the_line_that_tells_of_attached_pictures_is_no_element():
    screens = Screens()
    screens.saw("App: \"Notes\"\nTree: full\n1 window Notes\n7 button Send\n\n1 image(s) attached as multimodal input.", "Notes")
    view = screens.view(Step("Send it", 'computer.app("Notes").press_key("Return")', frozenset(["notes"]), keys=True))
    assert view.text.endswith("7 button Send") and not view.doubt


def test_an_element_may_be_read_by_itself_again_with_a_line_that_has_no_number():
    screens = Screens()
    screens.saw('App: "Notes"\nTree: full\n9 button 7 | 10 button 8', "Notes")
    for name in ("Save", "Wipe"):
        screens.saw(f'Element 10:\nTree: full\nMore objects are not read.\n10 button {name}')
    view = screens.view(Step("Go on", PAY, frozenset(["notes"]), (10,)))
    assert "button Wipe" in view.acted and "button Save" not in view.text and "9 button 7" in view.text
