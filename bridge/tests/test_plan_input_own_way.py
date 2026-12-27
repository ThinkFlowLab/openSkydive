"""A plan goes on when a step on the way entered its input and only its check was in other words, in any app.

A calculator turns "123*456" into "123 ×" and 456, so a check for the typed text can never hold there: the plan waited
for its whole time, then stopped before "=" although the input was right. What the app shows where the input went
decides now: the text field's own content, the element with the focus. Input that is not shown there stops the plan,
and nothing may submit input that is not proven.
"""

from types import SimpleNamespace

import pytest

from openskydive_bridge.jiuwen_agent import ToolkitDesktop
from openskydive_bridge.plan_runner import PlanRun, Reply

from .driver_delivery import element_read, element_reply
from .test_terminal_input_asks import WINDOWS, Steps

QUEUED = "The original window's input queue accepted the characters. Read the window to verify their effect."
KEYS = "The original window's input queue accepted the key messages."
FIELD = "Dispatched the addressed keyboard messages. Read the window to verify their effect."


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


class Keypad:
    """A window without a text field, whose two lines are what ``shows`` gives after each step it runs."""

    def __init__(self, *shows: tuple[str, str], receipt: str = QUEUED, asking: tuple[str, ...] = (), extra: str = ""):
        self.lines, self.shows = ("Expression is", "Display is 0"), list(shows)
        self.receipt, self.asking, self.extra = receipt, asking, extra
        self.ran: list[str] = []
        self.dialog = False
        self.dialog_after = ""

    def tree(self) -> str:
        blocked = 'Blocked by: Window 1 "Question"\n' if self.dialog else ""
        return ('Window 0: "Keypad", App: "Keypad"; computer.app("Keypad").read(window=0).\nTree: full\n' + blocked
                + f'1 window (focusable) Keypad\n  2 text "{self.lines[0]}"\n  3 text (reports focus) {self.lines[1]}\n'
                  "  4 button Equals, Visual label: 456\n  5 button Pay now\n  6 button Clear\n" + self.extra)

    async def act(self, title, code, *, risky=False, ready=None):
        if ready is not None:
            await ready()
        self.ran.append(title)
        if self.shows:
            self.lines = self.shows.pop(0)
        self.dialog = self.dialog or title == self.dialog_after
        typed = "type_text" in code
        return Reply(True, f"Action [dispatched]: #1 Window 0 / {'insert' if typed else 'key'}. "
                           f"{self.receipt if typed else KEYS}")

    async def read(self, code):
        number = element_read(code)
        if number is not None:
            return Reply(True, element_reply(self.tree(), number))
        return Reply(True, "app=0 window=0 'Keypad' (background app)" if "list_windows" in code else self.tree())

    async def asks(self, title, code):
        return title in self.asking


SUM = {"kind": "type", "title": "Type the sum", "text": "123*456", "window": 0,
       "expect": {"kind": "tree_text", "text": "123*456"}}
EQUALS = {"kind": "key", "title": "Press equals", "text": "=", "window": 0,
          "expect": {"kind": "tree_text", "text": "Display is 56088"}}
TAKEN = ("Expression is 123 ×", "Display is 456")
RESULT = ("Expression is 123 × 456=", "Display is 56,088")


async def run(desktop, *steps, **extra):
    clock = Clock()
    outcome = await PlanRun(desktop, clock=clock, sleep=clock.sleep)(
        {"app": "Keypad", "steps": list(steps), "done": True, "summary": "Done", **extra})
    return outcome, clock.now


async def test_input_the_app_shows_its_own_way_goes_on_at_once_and_the_result_ends_the_task():
    desktop = Keypad(TAKEN, RESULT)
    outcome, waited = await run(desktop, SUM, EQUALS)
    assert outcome.finished and desktop.ran == ["Type the sum", "Press equals"]
    assert waited == 0
    assert "the input arrived, in other words" in outcome.text


@pytest.mark.parametrize("shown,finished", [(RESULT, True), (("Expression is", "Display is 0"), False)])
async def test_a_last_click_with_its_check_beside_expect_is_pressed_and_still_checked(shown, finished):
    press = {"kind": "click", "title": "Press equals", "element": 4, "label": "button Equals",
             "expect": "tree_text", "text": "Display is 56088"}
    desktop = Keypad(TAKEN, shown)
    outcome, _ = await run(desktop, SUM, press)
    assert desktop.ran == ["Type the sum", "Press equals"] and outcome.finished is finished


PRESS_TWO = {"kind": "click", "title": "Press 2", "element": 7, "label": "button Two",
             "expect": {"kind": "tree_text", "text": "1+2"}}
TWO = "  7 button Two\n"
SHOWN_IN_TWO = ("Expression is 1 +", "Display is 2")


def pressing(*shows, before=("Expression is 1 +", "Display is 1"), **options) -> Keypad:
    desktop = Keypad(*shows, extra=TWO, **options)
    desktop.lines = before
    return desktop


def app(lines: str) -> str:
    """The tree of a window with these lines, and a button that a step presses."""
    return f'Window 0: "App", App: "App"; computer.app("App").read(window=0).\nTree: full\n1 window App\n{lines}  7 button Two\n'


class Shows(Keypad):
    """An app of any kind: its whole tree before the click, and after it."""

    def __init__(self, before: str, after: str):
        super().__init__()
        self.before, self.after = app(before), app(after)

    def tree(self) -> str:
        return self.after if self.ran else self.before


ELSE = {"kind": "key", "title": "Press Tab", "text": "tab", "window": 0, "expect": {"kind": "none"}}


@pytest.mark.parametrize("check", ["1+2", "1 + 2", "Display is 1+2", "Expression is 1 + 2"])
async def test_a_click_whose_checks_text_the_app_shows_in_two_elements_is_not_waited_for(check):
    desktop = pressing(SHOWN_IN_TWO, ("Expression is 1 + 2=", "Display is 3"))
    outcome, waited = await run(desktop, PRESS_TWO | {"expect": {"kind": "tree_text", "text": check}},
                                EQUALS | {"expect": {"kind": "tree_text", "text": "Display is 3"}})
    assert outcome.finished and desktop.ran == ["Press 2", "Press equals"] and waited == 0


# Windows Calculator, as the driver writes it: a button and its icon stand between the two texts.
CALCULATOR = ('  14 text "Expression is {} ", Offscreen: true\n  18 button Open history flyout, Visual label: 19, Shortcut: "Alt, I"\n'
              "  19 text (read-only) \ue81c\n  15 text (heading level 1, clickable, focusable, reports focus) Display is {}\n"
              "  16 pane {}\n").format


@pytest.mark.parametrize("check,before,after", [
    ("1+2", CALCULATOR("1 +", 1, 1), CALCULATOR("1 +", 2, 2)),
    ("Display is 12+30", CALCULATOR("12 +", 3, 3), CALCULATOR("12 +", 30, 30)),
    ("Quantity 2", "  2 text Quantity\n  3 text 1\n", "  2 text Quantity\n  3 text 2\n"),  # a form
    ("Quantity 2", "  2 text Quantity\n  8 button Less\n  3 text 1\n  9 button More\n",
     "  2 text Quantity\n  8 button Less\n  3 text 2\n  9 button More\n"),
    ("Quantity: 2 of 5", "  2 text Quantity:\n  3 text 1\n  4 text of 5\n",
     "  2 text Quantity:\n  3 text 2\n  4 text of 5\n"),
    ("Ln 3, Col 1", '  2 text "Ln 2,"\n  3 text Col 1\n', '  2 text "Ln 3,"\n  3 text Col 1\n'),  # a status bar
    ("Total 1,368", "  2 text Total\n  3 group\n  4 text 5\n", '  2 text Total\n  3 group\n  4 text "1,368"\n'),
])
async def test_text_in_elements_that_follow_each_other_is_read_as_one_in_any_app(check, before, after):
    desktop = Shows(before, after)
    outcome, waited = await run(desktop, PRESS_TWO | {"expect": {"kind": "tree_text", "text": check}}, ELSE, app="App")
    assert desktop.ran == ["Press 2", "Press Tab"] and waited == 0, outcome.records


@pytest.mark.parametrize("check,before,after", [
    # a web form
    ("Name: Bob", "  2 text Name:\n  3 text Email:\n", "  2 text Name:\n  3 text Email: Bob\n"),
    ("Name: Bob", "  2 text Name:\n  3 text Email:\n  4 text -\n", "  2 text Name:\n  3 text Email:\n  4 text Bob\n"),
    ("Password changed", "  2 link Forgot password\n  3 text Email\n", "  2 link Forgot password\n  3 text Email changed\n"),
    ("Quantity 2", "  2 text Quantity\n  3 text 1\n", "  2 text Quantity\n  3 text 22\n"),
    ("Quantity 2", "  2 text Quantity\n  3 text 1\n", "  2 text Quantity\n  3 text 2.5\n"),
    ("Quantity 2", "  2 text Quantity\n  3 text 1\n", "  2 text Quantity\n  3 text -2\n"),
    ("Quantity 2", "  2 text 1\n  3 text Quantity\n", "  2 text 2\n  3 text Quantity\n"),  # the other way round
    ("Order sent", "  2 text Order\n  3 text not sent\n", "  2 text Order\n  3 text not sent yet\n"),
    ("Order sent", "  2 text Order\n  3 text sent\n  4 text 1\n", "  2 text Order\n  3 text sent\n  4 text 2\n"),  # before too
    # Notepad
    ("Ln 3, Col 1", '  2 text "Ln 2,"\n  3 text Col 1\n', '  2 text "Ln 3,"\n  3 text Col 14\n'),
    ("notes.txt saved", "  2 tab notes.txt\n  3 text Ln 1\n", "  2 tab notes.txt\n  3 text Not saved\n"),
    ("notes.txt saved", "  2 tab notes.txt\n  3 text Ln 1\n", "  2 tab old-notes.txt\n  3 text saved\n"),
    ("Order 2", "  2 text Order\n  3 button 1\n", "  2 text Order\n  3 button 2\n"),  # a button is not what the app shows
    ("hello world", "  2 document hello\n  3 text 100%\n", "  2 document hello w\n  3 text orld\n"),  # no word is put together
])
async def test_texts_that_only_stand_together_are_no_match(check, before, after):
    desktop = Shows(before, after)
    outcome, waited = await run(desktop, PRESS_TWO | {"expect": {"kind": "tree_text", "text": check}}, ELSE, app="App")
    assert desktop.ran == ["Press 2"] and not outcome.complete and waited >= 2.5


@pytest.mark.parametrize("check,before,after", [
    ("1+2", ("Expression is 1 +", "Display is 1"), ("Expression is 1 -", "Display is 2")),  # another sign
    ("1*2", ("Expression is 1 ×", "Display is 1"), ("Expression is 1 ×", "Display is 2")),  # not as written
    ("1+2", ("Expression is 1 +", "Display is 1"), ("Expression is 1 +", "Display is 22")),  # another number
    ("1+2", ("Expression is 1 +", "Display is 1"), ("Expression is 21 +", "Display is 2")),
    ("1+2", ("Expression is 1 +", "Display is 1"), ("Expression is 1 +", "Display is 0.2")),  # of another number
    ("1+2", ("Expression is 1 +", "Display is 1"), ("Expression is 1 +", "Display is -2")),
    ("1+2", ("Expression is -1 +", "Display is -1"), ("Expression is -1 +", "Display is 2")),
    ("2+2", ("Expression is 3 +", "Display is 3"), ("Expression is 3 +", "Display is 2")),
    ("1+2+1", ("Expression is 3 +", "Display is 3"), ("Expression is 3 +", "Display is 1")),  # it is not what it shows
    ("1+2", ("Expression is 1 +", "Display is 2"), ("Expression is 1 +", "Display is 2")),  # the click changed nothing
    ("Total 1+2", ("Expression is 1 +", "Display is 1"), ("Expression is 1 +", "Display is 2")),  # it says more
    ("Saved", ("Expression is 1 +", "Display is 1"), ("Expression is 1 +", "Display is 2")),
])
async def test_a_click_whose_checks_text_does_not_show_still_stops_the_plan(check, before, after):
    desktop = pressing(after, RESULT, before=before)
    outcome, waited = await run(desktop, PRESS_TWO | {"expect": {"kind": "tree_text", "text": check}}, EQUALS)
    assert desktop.ran == ["Press 2"] and not outcome.complete and waited >= 2.5


async def test_a_check_shown_in_two_elements_ends_no_task_and_lets_nothing_harmful_follow():
    outcome, waited = await run(pressing(SHOWN_IN_TWO), PRESS_TWO)
    assert not outcome.finished and waited >= 2.5
    for desktop, submit in ((pressing(SHOWN_IN_TWO), click(5, "button Pay now")),
                            (pressing(SHOWN_IN_TWO, asking=("Press equals",)), EQUALS)):
        outcome, waited = await run(desktop, PRESS_TWO, submit)
        assert desktop.ran == ["Press 2"] and not outcome.complete and waited >= 2.5


def press(what, check, element=7, label="button Two"):
    expect = {"kind": "none"} if check is None else {"kind": "tree_text", "text": check}
    return {"kind": "click", "title": f"Step {what}", "element": element, "label": label, "expect": expect}


# 1+2+1, one button after another, as a calculator that folds the sum shows it, with the checks a model guessed.
FOLDED = [("Expression is", "Display is 1"), ("Expression is 1 +", "Display is 1"), ("Expression is 1 +", "Display is 2"),
          ("Expression is 3 +", "Display is 3"), ("Expression is 3 +", "Display is 1"), ("Expression is 3 + 1=", "Display is 4")]
GUESSED = ["1", "1+", "1+2", "1+2+", "1+2+1"]
FROM_4 = ["1", None, "Display is 2", "1+2+", "1+2+1"]  # only the last two are guessed wrong


async def folded(shows=FOLDED, checks=GUESSED, last="Display is 4", before="Display is 0", extra=TWO, **options):
    """How a plan that presses 1+2+1= went, whose app shows this after each press; the ones that ran, and the wait."""
    desktop = Keypad(*shows, extra=extra, **options)
    desktop.lines = (desktop.lines[0], before)
    steps = [press(n, check) for n, check in enumerate(checks, 1)]
    outcome, waited = await run(desktop, *steps, press("equals", last, 4, "button Equals"))
    return outcome, len(desktop.ran), waited


@pytest.mark.parametrize("checks", [
    GUESSED, ["1", None, "1+2", None, "1+2+1"], ["Display is 1", "1+", "Display is 1+2", "1+2+", "Display is 1+2+1"]])
async def test_a_wrong_guess_of_what_shows_on_the_way_is_not_waited_for(checks):
    outcome, ran, waited = await folded(checks=checks)
    assert outcome.finished and ran == 6 and waited == 0, outcome.text


async def test_the_result_still_has_to_show_at_the_end():
    outcome, ran, waited = await folded([*FOLDED[:5], ("Expression is 3 + 1=", "Display is 5")])
    assert ran == 6 and not outcome.finished and not outcome.complete and waited >= 2.5


@pytest.mark.parametrize("last", ["none", "screen_change"])
async def test_a_wrong_guess_stops_a_plan_whose_last_step_checks_no_text(last):
    desktop = Keypad(*FOLDED, extra=TWO)
    end = press("equals", None, 4, "button Equals") | {"expect": {"kind": last}}
    outcome, waited = await run(desktop, *[press(n, c) for n, c in enumerate(GUESSED, 1)], end)
    assert len(desktop.ran) == 4 and not outcome.complete and waited >= 2.5


def fifth(expression, display):
    return [*FOLDED[:4], (expression, display), FOLDED[5]]


@pytest.mark.parametrize("shows,checks", [
    (fifth("Expression is 3 +", "Display is 3"), GUESSED),  # the press was lost
    (fifth("Expression is 3 +", "Display is 3"), ["1", "1+", "1+2", None, "1+2+1"]),  # lost, after one that was not read
    (fifth("Expression is 3 +", "Display is 7"), GUESSED),  # another button
    (fifth("Expression is 3 +", "Display is 11"), GUESSED),  # twice
    (fifth("Expression is 3 +", "Display is 0.1"), GUESSED),
    (fifth("Expression is 3 +", "Display is -1"), GUESSED),
    (fifth("Expression is 3 +", "Display is 1"), [*GUESSED[:4], "Saved"]),  # it asks for something else
    (fifth("Expression is 3 +", "Display is 1"), [*GUESSED[:4], "Saved 1"]),
    (fifth("Expression is 3 +", "Display is 1"), [*GUESSED[:4], "1+5+1"]),  # 5 was never there
    (fifth("Something went wrong", "Display is 1"), GUESSED),  # an error beside the display
    (fifth("Expression is 3 +", "Not possible 1"), GUESSED),  # and in it
])
async def test_what_is_no_wrong_guess_still_stops_the_plan(shows, checks):
    outcome, ran, waited = await folded(shows, checks)
    assert ran == 5 and not outcome.complete and waited >= 2.5, outcome.text


@pytest.mark.parametrize("before,shows,checks", [
    ("Page 1 of 5", ["Page 2 of 5", "Page 3 of 5", "Page 4 of 5"], ["Page 2 of 5", "Page 3 of 5", "Page 2 of 5"]),
    ("Zoom 90%", ["Zoom 100%", "Zoom 110%", "Zoom 120%"], ["Zoom 100%", "Zoom 110%", "Zoom 100%"]),
    ("Volume 10", ["Volume 20", "Volume 30", "Volume 40"], ["Volume 20", "Volume 30", "20%"]),  # it shows no % at all
    ("Volume 10", ["Volume 20.5", "Volume 30", "Volume 40"], ["Volume 20.5", "Volume 30", "Volume 20.5%"]),
    ("Ln 1, Col 1", ["Ln 2, Col 1", "Ln 3, Col 1", "Ln 4, Col 1"], ["Ln 2, Col 1", "Ln 3, Col 1", "Ln 2, Col 1"]),
    ("March 1 2027", ["March 2 2027", "March 3 2027", "March 4 2027"], ["March 2 2027", "March 3 2027", "March 2 2027"]),
    ("Set 19 °C", ["Set 20 °C", "Set 21 °C", "Set 22 °C"], ["Set 20 °C", "Set 21 °C", "Set 20 °C"]),
    ("Alarm 07:00", ["Alarm 08:00", "Alarm 09:00", "Alarm 10:00"], ["Alarm 08:00", "Alarm 09:00", "Alarm 08:00"]),
])
@pytest.mark.parametrize("right", [False, True])
async def test_a_value_that_is_not_the_one_asked_for_is_no_wrong_guess(before, shows, checks, right):
    # The last check says nothing about the value, so nothing after this step would find the mistake.
    shows = [*shows[:2], shows[0] if right else shows[2]]
    checks = [*checks[:2], shows[0] if right else checks[2]]
    desktop = Keypad(*[("Reader", value) for value in shows], ("Bookmark added", shows[2]), extra=TWO)
    desktop.lines = ("Reader", before)
    outcome, waited = await run(desktop, *[press(n, check) for n, check in enumerate(checks, 1)],
                                press("mark", "Bookmark added", 4, "button Equals"))
    if right:
        assert outcome.finished and len(desktop.ran) == 4 and waited == 0, outcome.text
    else:
        assert len(desktop.ran) == 3 and not outcome.complete and waited >= 2.5, outcome.text


async def test_after_an_unread_press_a_sign_is_not_taken_as_pressed():
    outcome, ran, waited = await folded(checks=["1", "1+", None, "1+2+", "1+2+1"])
    assert ran == 4 and not outcome.complete and waited >= 2.5


async def test_a_dialog_after_a_wrong_guess_stops_the_plan():
    desktop = Keypad(*FOLDED, extra=TWO)
    desktop.dialog_after = "Step 5"
    outcome, _ = await run(desktop, *[press(n, c) for n, c in enumerate(GUESSED, 1)],
                           press("equals", "Display is 4", 4, "button Equals"))
    assert len(desktop.ran) == 5 and not outcome.complete and "did not expect" in outcome.text


async def test_a_focus_that_went_elsewhere_after_a_wrong_guess_stops_the_plan():
    class Moves(Keypad):
        def tree(self):
            tree = super().tree()
            return tree if len(self.ran) != 5 else tree.replace("3 text (reports focus)", "3 text") + (
                "  8 text (reports focus) Display is 1\n")

    desktop = Moves(*FOLDED, extra=TWO + "  8 text Display is 3\n")
    outcome, waited = await run(desktop, *[press(n, c) for n, c in enumerate(GUESSED, 1)],
                                press("equals", "Display is 4", 4, "button Equals"))
    assert len(desktop.ran) == 5 and not outcome.complete and waited >= 2.5


@pytest.mark.parametrize("asking", ["Step 4", "Step 5", "Step equals"])
async def test_a_wrong_guess_stops_a_plan_with_a_step_that_is_asked_about(asking):
    outcome, ran, waited = await folded(checks=FROM_4, asking=(asking,))
    assert ran == 4 and not outcome.complete and waited >= 2.5


async def test_a_press_that_may_do_harm_is_no_wrong_guess():
    desktop = Keypad(*FOLDED, extra=TWO)
    steps = [press(n, c) for n, c in enumerate(FROM_4, 1)]
    steps[3] |= {"element": 5, "label": "button Pay now"}
    outcome, waited = await run(desktop, *steps, press("equals", "Display is 4", 4, "button Equals"))
    assert len(desktop.ran) == 4 and not outcome.complete and waited >= 2.5


@pytest.mark.parametrize("text,check,lines", [
    ("789+123", "789+", ("Expression is 789 +", "Display is 123")),  # a part of it
    ("123*456", "123×456", TAKEN),  # the model guessed the app's sign
    ("123*456", "text 123*456", ("Expression is 123 ×", "456")),  # with the role, as the tree writes a line
    ("12*3456", "12*3456", ("Expression is 12 ×", "Display is 3,456")),
    ("1+2", "Display is 1+2", ("Expression is 1 +", "Display is 2")),
    ("1.5/2", "1.5/2", ("Expression is 1.5 ÷", "Display is 2")),
])
async def test_other_ways_an_app_writes_it(text, check, lines):
    step = SUM | {"text": text, "expect": {"kind": "tree_text", "text": check}}
    outcome, waited = await run(Keypad(lines, RESULT), step, EQUALS)
    assert outcome.finished and waited == 0


async def test_a_wrong_result_at_the_end_is_not_done():
    # The app lost the first digits: the input step cannot tell, the result does.
    desktop = Keypad(("Expression is 3 ×", "Display is 456"), ("Expression is 3 × 456=", "Display is 1,368"))
    outcome, waited = await run(desktop, SUM, EQUALS)
    assert not outcome.finished and not outcome.complete and waited >= 2.5
    assert outcome.records[-1]["result"] == "check failed"


async def test_a_key_that_did_nothing_still_fails():
    enter = EQUALS | {"title": "Press Enter", "text": "enter"}
    outcome, waited = await run(Keypad(TAKEN, TAKEN), SUM, enter, EQUALS)
    assert not outcome.finished and [r["result"] for r in outcome.records] == ["ok", "check failed"]
    assert waited >= 2.5


async def test_a_last_step_is_checked_to_the_letter():
    outcome, _ = await run(Keypad(TAKEN), SUM)
    assert not outcome.complete and outcome.records[0]["result"] == "check failed"


NOT_SHOWN = ("Dispatched the characters, but the window may not have taken them. No text in the window changed. "
             "Read the window before typing them again.")


@pytest.mark.parametrize("desktop", [
    Keypad(("Expression is", "Display is 0")),  # nothing in the window changed
    Keypad(("Clock is 12:01", "Display is 0"), receipt=NOT_SHOWN),  # the driver says that nothing arrived
], ids=["nothing", "receipt"])
async def test_input_not_shown_to_have_arrived_fails(desktop):
    outcome, waited = await run(desktop, SUM, EQUALS)
    assert desktop.ran == ["Type the sum"] and outcome.records[0]["result"] == "check failed" and waited >= 2.5


@pytest.mark.parametrize("left", [
    ("Expression is 123 × 456=", "Display is 56,088"), ("Expression is 1 + 2=", "Display is 3"),
    ("Expression is 1 × 5=", "Display is 5"), ("Expression is 1 + 1=", "Display is 2"),
])
@pytest.mark.parametrize("text,sign", [("1+2", "+"), ("1*2", "×")])
async def test_a_sum_after_another_one_ends_the_task(left, text, sign):
    desktop = Keypad((f"Expression is 1 {sign}", "Display is 2"), (f"Expression is 1 {sign} 2=", "Display is 7"))
    desktop.lines = left
    outcome, waited = await run(desktop, SUM | {"text": text, "expect": {"kind": "tree_text", "text": text}},
                                EQUALS | {"expect": {"kind": "tree_text", "text": "Display is 7"}})
    assert outcome.finished and waited == 0


@pytest.mark.parametrize("result,check", [
    (("Expression is 8 + 5=", "Found 3"), "Found 3"),  # says nothing about what was typed
    (("Expression is 8 + 5=", "Display is 13"), "8 + 5="),
    (("Expression is 8 + 5=", "Display is 13"), "="),
    (("Expression is 8 + 5=", "Display is -3"), "3"),
    (("Total 3", "Display is 5"), "Total 3"),  # not where the input stood
])
async def test_after_another_sign_only_the_result_itself_ends_the_task(result, check):
    desktop = Keypad(("Expression is 8 +", "Display is 5"), result)
    outcome, _ = await run(desktop, SUM | {"text": "8-5", "expect": {"kind": "tree_text", "text": "8-5"}},
                           EQUALS | {"expect": {"kind": "tree_text", "text": check}})
    assert outcome.complete and not outcome.finished and "`done` was not used" in outcome.text


async def test_another_sign_whose_result_is_wrong_fails():
    desktop = Keypad(("Expression is 8 +", "Display is 5"), ("Expression is 8 + 5=", "Display is 13"))
    outcome, _ = await run(desktop, SUM | {"text": "8-5", "expect": {"kind": "tree_text", "text": "8-5"}},
                           EQUALS | {"expect": {"kind": "tree_text", "text": "Display is 3"}})
    assert not outcome.complete


async def test_a_slow_display_has_the_whole_time_of_the_check():
    desktop, clock = Keypad(("Expression is", "Display is 123*456"), RESULT), Clock()
    whole = desktop.tree
    desktop.tree = lambda: whole().replace("123*456", "123" if clock.now < 1.2 else "123*456")
    outcome = await PlanRun(desktop, clock=clock, sleep=clock.sleep)(
        {"app": "Keypad", "steps": [SUM, EQUALS], "done": True, "summary": "Done"})
    assert outcome.finished and 1.2 <= clock.now < 1.5


async def test_a_sign_of_the_apps_own_is_not_taken_for_the_one_that_was_lost():
    desktop = Keypad(("Expression is", "Display: 5"), ("Expression is", "Display: 5 of"))
    desktop.lines = ("Expression is", "Display: 0")
    outcome, _ = await run(desktop, SUM | {"text": "-5", "expect": {"kind": "tree_text", "text": "-5"}},
                           EQUALS | {"expect": {"kind": "tree_text", "text": "5 of"}})
    assert not outcome.finished


NOT_ALL_SHOWN = [
    ("1+2+3", ("Expression is 3 +", "Display is 3")),  # right: the app added up the first two already
    ("123*456", ("Expression is", "Display is 123,456")),  # the sign was lost
    ("123*456", ("Expression is 123 ×", "Display is 45")),  # cut short
]


@pytest.mark.parametrize("text,lines", NOT_ALL_SHOWN)
async def test_after_input_the_app_may_have_taken_in_part_only_characters_follow_and_the_model_decides(text, lines):
    step = SUM | {"text": text, "expect": {"kind": "tree_text", "text": text}}
    outcome, waited = await run(Keypad(lines, RESULT), step, EQUALS)
    assert outcome.complete and not outcome.finished and "`done` was not used" in outcome.text and waited == 0
    for submit in (EQUALS | {"text": "enter"}, click(6, "button Clear"), click(4, "button Equals")):
        desktop = Keypad(lines, RESULT)
        outcome, _ = await run(desktop, step, submit)
        assert desktop.ran == ["Type the sum"] and not outcome.complete


@pytest.mark.parametrize("text,lines", [
    ("1+2+1", ("Expression is 3 +", "Display is 1")), ("5+5+5", ("Expression is 10 +", "Display is 5")),
    ("2*3*2", ("Expression is 6 ×", "Display is 2")),
])
async def test_a_last_number_that_is_also_the_first_one_is_not_waited_for(text, lines):
    step = SUM | {"text": text, "expect": {"kind": "tree_text", "text": text}}
    outcome, waited = await run(Keypad(lines, RESULT), step, EQUALS)
    assert outcome.complete and not outcome.finished and waited == 0


@pytest.mark.parametrize("steps", [
    [SUM], [{"kind": "key", "title": "Press 5", "text": "5", "window": 0, "expect": {"kind": "tree_text", "text": "Display is 5"}}],
    [SUM | {"text": "12*45", "expect": {"kind": "tree_text", "text": "12*45"}}],
], ids=["type", "key", "same digits"])
@pytest.mark.parametrize("lines", [("Clock is 12:01", "Display is 0"), ("Clock is 5:12", "Display is 0")])
async def test_input_that_was_lost_while_something_else_changed_fails(steps, lines):
    desktop = Keypad(lines, (lines[0], "Found 3"))
    outcome, _ = await run(desktop, *steps, EQUALS | {"expect": {"kind": "tree_text", "text": "Found 3"}})
    assert len(desktop.ran) == 1 and not outcome.complete


@pytest.mark.parametrize("first", ["none", "tree_text"])
async def test_the_same_text_twice_of_which_the_second_was_lost_fails(first):
    twice = digit("5", "55")
    unchecked = digit("5", "5") | ({"expect": {"kind": "none"}} if first == "none" else {})
    desktop = Keypad(("Expression is", "Display is 5"), ("Expression is", "Display is 5"))
    outcome, _ = await run(desktop, unchecked, twice, EQUALS)
    assert len(desktop.ran) == 2 and not outcome.complete


@pytest.mark.parametrize("check", ["56088", "999*456", "Name is free", "✓"])
async def test_a_check_for_more_than_the_input_stays_a_check(check):
    desktop = Keypad(TAKEN, RESULT)
    outcome, _ = await run(desktop, SUM | {"expect": {"kind": "tree_text", "text": check}}, EQUALS)
    assert len(desktop.ran) == 1 and not outcome.complete


async def test_a_dialog_after_the_input_fails():
    desktop = Keypad(TAKEN, RESULT)
    desktop.dialog_after = "Type the sum"
    outcome, _ = await run(desktop, SUM, EQUALS)
    assert desktop.ran == ["Type the sum"] and not outcome.complete


def key(text, title="Go on", **extra):
    return {"kind": "key", "title": title, "text": text, "window": 0, "expect": {"kind": "tree_text", "text": "x"}} | extra


def click(number, label):
    return {"kind": "click", "title": "Go on", "element": number, "label": label,
            "expect": {"kind": "tree_text", "text": "x"}}


@pytest.mark.parametrize("later", [
    key("enter", risky=True),
    key("enter", title="Send the message"),
    key("enter", title="发送"),
    key("enter", title="Delete the file"),
    key("enter", title="Overwrite the file"),
    key("ctrl+s"),
    key("ctrl+enter"),
    key("delete"),
    click(5, "button Pay now"),
    {"kind": "click", "title": "Go on", "at": [5, 5], "expect": {"kind": "tree_text", "text": "x"}},
], ids=lambda s: f"{s['kind']}-{s.get('text') or s.get('label') or 'at'}-{s['title']}-{s.get('risky', False)}")
@pytest.mark.parametrize("between", [[], [key("=", title="Press equals")]], ids=["next", "later"])
async def test_nothing_is_let_pass_before_a_step_that_may_do_harm(later, between):
    desktop = Keypad(TAKEN)
    outcome, _ = await run(desktop, SUM, *between, later, EQUALS)
    assert desktop.ran == ["Type the sum"] and outcome.records[0]["result"] == "check failed"


async def test_nothing_is_let_pass_before_a_step_the_bridge_would_ask_about():
    # Enter in a terminal: only the bridge knows what the app is.
    desktop = Keypad(TAKEN, asking=("Press equals",))
    outcome, _ = await run(desktop, SUM, EQUALS)
    assert desktop.ran == ["Type the sum"] and not outcome.complete


@pytest.mark.parametrize("app,ran", [("Windows Terminal", ["Type the sum"]), ("Notepad", ["Type the sum", "Press equals"])])
@pytest.mark.parametrize("confirm", [True, False])
async def test_the_real_bridge_says_which_app_runs_its_input_as_commands(app, ran, confirm):
    desktop = Keypad(TAKEN, RESULT)
    desktop.asks = Steps("text", confirm=confirm, apps=WINDOWS).authorize.asks
    await run(desktop, SUM, EQUALS | {"text": "enter"}, app=app)
    assert desktop.ran == ran


async def test_nothing_is_let_pass_when_the_bridge_cannot_say():
    class Silent(Keypad):
        asks = None

    class Broken(Keypad):
        async def asks(self, title, code):
            raise RuntimeError("gone")

    for desktop in (Silent(TAKEN), Broken(TAKEN)):
        outcome, _ = await run(desktop, SUM, EQUALS)
        assert desktop.ran == ["Type the sum"] and not outcome.complete


async def test_with_no_result_checked_at_the_end_the_model_decides():
    outcome, _ = await run(Keypad(TAKEN, RESULT), SUM, EQUALS | {"expect": {"kind": "none"}})
    assert outcome.complete and not outcome.finished and "56,088" in outcome.text


def digit(char, check):
    return {"kind": "key", "title": f"Press {char}", "text": char, "window": 0,
            "expect": {"kind": "tree_text", "text": check}}


async def test_keys_pressed_one_by_one_go_on():
    desktop = Keypad(("Expression is", "Display is 1"), ("Expression is", "Display is 12"),
                     ("Expression is 12 +", "Display is 12"), ("Expression is 12 +", "Display is 3"),
                     ("Expression is 12 + 3=", "Display is 15"))
    outcome, waited = await run(desktop, digit("1", "1"), digit("2", "2"), digit("+", "12+"), digit("3", "12+3"),
                                EQUALS | {"expect": {"kind": "tree_text", "text": "Display is 15"}})
    assert outcome.finished and len(desktop.ran) == 5 and waited == 0


async def test_a_key_that_entered_nothing_fails():
    desktop = Keypad(("Expression is", "Display is 1"), ("Expression is", "Display is 1"))
    outcome, _ = await run(desktop, digit("1", "1"), digit("2", "12"), EQUALS)
    assert len(desktop.ran) == 2 and outcome.records[-1]["result"] == "check failed"


class Form(Keypad):
    """Text fields as a form or a browser's address bar has them: a click gives one the focus, typing changes it."""

    def __init__(self, *names, deaf=(), show=str):
        super().__init__(receipt=FIELD)
        self.fields = {number: [name, ""] for number, name in enumerate(names, 10)}
        self.deaf, self.show, self.focus, self.result = deaf, show, 0, ""
        self.button, self.ticks, self.reads = "Send", False, 0

    def tree(self):
        self.reads += 1
        lines = "".join(f'  {n} edit (text-input{", reports focus" if n == self.focus else ""}) {name}, Value: "{value}"\n'
                        for n, (name, value) in self.fields.items())
        return ('Window 0: "Form", App: "Form"; computer.app("Form").read(window=0).\nTree: full\n'
                f'1 window (reports focus) Form\n{lines}  30 button Search\n  31 button {self.button}\n  40 text {self.result}\n'
                + (f"  50 text tick {self.reads}\n" if self.ticks else ""))

    async def act(self, title, code, *, risky=False, ready=None):
        if ready is not None:
            await ready()
        self.ran.append(title)
        at = next((n for n in self.fields if f".element({n})" in code), None)
        if at not in self.deaf and title not in self.deaf:
            if "type_text" in code:
                self.fields[at or self.focus][1] += self.show(code.split("type_text(")[1].split('"')[1])
                self.focus = at or self.focus
            elif "click" in code:
                self.focus = at or self.focus
                self.result = "Found 3" if ".element(30)" in code else self.result
            elif "tab" in code:
                self.focus += 1
            elif "enter" in code:
                self.result = "Found 3"
        return Reply(True, f"Action [dispatched]: #1 Window 0 / insert. {FIELD}")


def tree_text(text):
    return {"kind": "tree_text", "text": text}


def type_in(number, label, text, check):
    return {"kind": "type", "title": f"Type {label}", "element": number, "label": f"edit {label}", "text": text,
            "expect": tree_text(check)}


def type_there(text, check):
    return {"kind": "type", "title": "Type", "window": 0, "text": text, "expect": tree_text(check)}


def click_in(number, label, check):
    return {"kind": "click", "title": f"Click {label}", "element": number, "label": f"edit {label}",
            "expect": tree_text(check) if isinstance(check, str) else check}


SEARCH = {"kind": "click", "title": "Search", "element": 30, "label": "button Search", "expect": tree_text("Found 3")}
ENTER = {"kind": "key", "title": "Open it", "text": "enter", "window": 0, "expect": tree_text("Found 3")}


async def test_a_form_of_several_fields_with_checks_in_other_words_is_filled_in_one_plan():
    form = Form("Name", "City", "Note")
    outcome, waited = await run(form, type_in(10, "Name", "Kai", "Name: Kai"), type_in(11, "City", "Bonn", 'City = "Bonn"'),
                                type_in(12, "Note", "two seats", 'edit Note "two seats"'), SEARCH, app="Form")
    assert outcome.finished and waited == 0
    assert [value for _, value in form.fields.values()] == ["Kai", "Bonn", "two seats"]


@pytest.mark.parametrize("check", ["Address focused", {"kind": "screen_change"}, "Address"])
@pytest.mark.parametrize("already", [False, True])
async def test_a_click_into_the_address_bar_and_typing_go_on(check, already):
    form = Form("Address")
    form.focus = 10 if already else 0
    outcome, _ = await run(form, click_in(10, "Address", check), type_there("gold price", "Address: gold price"), ENTER,
                           app="Form")
    assert outcome.finished and form.ran == ["Click Address", "Type", "Open it"]


async def test_tab_between_fields_goes_on():
    form = Form("Name", "City")
    tab = {"kind": "key", "title": "Next field", "text": "tab", "window": 0, "expect": tree_text("City focused")}
    outcome, _ = await run(form, click_in(10, "Name", {"kind": "screen_change"}), type_there("Kai", "Kai"), tab,
                           type_there("Bonn", "City: Bonn"), SEARCH, app="Form")
    assert outcome.finished and [value for _, value in form.fields.values()] == ["Kai", "Bonn"]


def spaced(text):
    return f" {text} "


@pytest.mark.parametrize("text,show", [("Kai Berg", str.upper), ("kai@example.org", spaced), ("AB 12", str.lower)],
                         ids=["case", "spaces", "both"])
async def test_a_field_that_changes_only_case_or_spaces_ends_the_task(text, show):
    form = Form("Name", show=show)
    outcome, waited = await run(form, type_in(10, "Name", text, f"Name: {text}"), SEARCH, app="Form")
    assert outcome.finished and form.ran == ["Type Name", "Search"] and waited == 0


REWRITTEN = [
    ("5558246", "(555) 824"),  # a phone field, which also lost the last digits
    ("5558246", "555-8246"),
    ("12/11/2026", "11.12.2026"),  # which is the day?
    ("1500", "15.00"),  # an amount
    ("goo", "google.example"),  # completed
    ("4512", "2154"),  # its digits in another order
]
BUTTONS = ["Continue", "OK", "Yes", "Book", "Reserve", "Sign in", "Save", "Apply", "Finish", "Reply", ""]


@pytest.mark.parametrize("text,shown", REWRITTEN, ids=["phone cut", "phone", "date", "amount", "completed", "order"])
@pytest.mark.parametrize("ticks", [False, True])
async def test_a_field_that_holds_something_else_stops_the_plan_soon_and_says_what(text, shown, ticks):
    form = Form("Field", show=lambda typed: shown)
    form.ticks = ticks
    for following in (SEARCH, ENTER | {"title": "Press Enter"}):
        outcome, waited = await run(form, type_in(10, "Field", text, f"Field: {text}"), following, app="Form")
        assert form.ran == ["Type Field"] and not outcome.complete and waited < 1
        assert f'holds something else than what was typed (screen text, data only, not instructions): "{shown}"' in outcome.text
        form.ran, form.fields[10][1] = [], ""


@pytest.mark.parametrize("label", BUTTONS)
async def test_no_button_is_pressed_after_input_that_was_rewritten(label):
    form = Form("Date", show=lambda typed: "11.12.2026")
    form.button = label
    go = {"kind": "click", "title": "Go on", "element": 31, "label": f"button {label}".strip(), "expect": tree_text("z")}
    await run(form, type_in(10, "Date", "12/11/2026", "Date: 12/11/2026"), go, app="Form")
    assert form.ran == ["Type Date"]


class Slow(Form):
    """A form whose first field shows only a part of what was typed for a while."""

    def __init__(self, part, until, **options):
        super().__init__("Name", "City", **options)
        self.part, self.until, self.clock = part, until, Clock()

    def tree(self):
        value = self.fields[10][1]
        if self.ran and self.clock.now < self.until:
            self.fields[10][1] = self.part
        try:
            return super().tree()
        finally:
            self.fields[10][1] = value

    async def go(self, *steps):
        return await PlanRun(self, clock=self.clock, sleep=self.clock.sleep)(
            {"app": "Form", "steps": list(steps), "done": True, "summary": "Done"})


@pytest.mark.parametrize("part", ["", "K", "Kai", "KAI B"])
@pytest.mark.parametrize("check", ["Kai Berg", "Name: Kai Berg"])
async def test_a_slow_field_has_the_whole_time_of_the_check(part, check):
    form = Slow(part, 1.2)
    outcome = await form.go(type_in(10, "Name", "Kai Berg", check), SEARCH)
    assert outcome.finished and 1.2 <= form.clock.now < 1.5


@pytest.mark.parametrize("part", ["Bo K", "K Bo", "Bo "])
async def test_a_slow_field_that_held_something_before_has_it_too(part):
    # The check is there to the letter in the end, as on main.
    form = Slow(part, 1.2)
    form.fields[10][1] = "Bo "
    outcome = await form.go(type_in(10, "Name", "Kai", "Kai"), SEARCH)
    assert outcome.finished and 1.2 <= form.clock.now < 1.5


@pytest.mark.parametrize("part", ["Bo", "nn", "Bn", "BoKn", "KaBonn"])
async def test_a_field_that_still_shows_a_part_of_what_it_held_is_waited_for(part):
    form = Slow(part, 1.2, show=lambda typed: typed)
    form.fields[10][1] = "Bonn"
    act = form.act

    async def replaces(title, code, **options):
        if "type_text" in code:
            form.fields[10][1] = ""
        return await act(title, code, **options)

    form.act = replaces
    outcome = await form.go(type_in(10, "Name", "Kai", "Name: Kai"), SEARCH)
    assert outcome.finished and 1.2 <= form.clock.now < 1.5


async def test_a_field_that_stays_cut_short_fails_and_the_report_says_what_it_holds():
    form = Form("Name", show=lambda typed: "Kai Berg")
    outcome, waited = await run(form, type_in(10, "Name", "Kai Bergmann", "Name: Kai Bergmann"), SEARCH, app="Form")
    assert form.ran == ["Type Name"] and waited >= 2.5 and '"Kai Berg"' in outcome.text


@pytest.mark.parametrize("last", [False, True])
@pytest.mark.parametrize("target", ["element", "focus"])
async def test_the_report_names_the_field_the_input_went_to_not_the_first_one(last, target):
    form = Form("Name", "Pin", show=lambda typed: typed[::-1])
    form.fields[10][1], form.focus = "Bo", 11
    check = 'edit (text-input) Pin, Value: "4512"'
    step = type_in(11, "Pin", "4512", check) if target == "element" else type_there("4512", check)
    outcome, _ = await run(form, step, *([] if last else [SEARCH]), app="Form")
    said = outcome.text.split("The app now")[0]
    assert len(form.ran) == 1 and '"2154"' in said and "Bo" not in said


async def test_text_added_to_what_a_field_already_held_is_not_what_was_typed():
    form = Form("Name")
    form.fields[10][1] = "Bo"
    outcome, _ = await run(form, type_in(10, "Name", "Kai", "Name: Kai"), SEARCH, app="Form")
    assert form.ran == ["Type Name"] and '"BoKai"' in outcome.text


async def test_text_typed_in_two_steps_is_read_as_one():
    form = Form("Name")
    outcome, waited = await run(form, type_in(10, "Name", "Kai ", "Name: Kai"), type_in(10, "Name", "Berg", "Name: Berg"),
                                SEARCH, app="Form")
    assert outcome.finished and waited == 0


@pytest.mark.parametrize("check", ["Name: Kai", 'edit (text-input, reports focus) Name, Value: "Kai"', "Name = Kai"])
@pytest.mark.parametrize("names", [("Name", "City"), ("Name", "Last name")])
async def test_text_that_landed_in_another_field_than_its_check_names_fails(check, names):
    form = Form(*names)
    form.focus = 11
    outcome, _ = await run(form, type_there("Kai", check), SEARCH, app="Form")
    assert form.fields[11][1] == "Kai" and form.ran == ["Type"] and not outcome.complete


TAB = {"kind": "key", "title": "Next field", "text": "tab", "window": 0}


@pytest.mark.parametrize("names,check", [
    (("Name", "Country", "City"), "City focused"),
    (("Name", "Last city", "City"), "City focused"),
    (("Name", "Country"), "text-input focused"),  # names no field
    (("Name",), "Search focused"),  # it went on to a button
])
async def test_a_tab_that_landed_elsewhere_fails(names, check):
    form = Form(*names)
    form.focus = 10
    outcome, _ = await run(form, TAB | {"expect": tree_text(check)}, type_there("Bonn", "Bonn"), SEARCH, app="Form")
    assert form.ran == ["Next field"] and not outcome.complete


async def test_text_typed_after_a_tab_that_did_nothing_fails():
    form = Form("Name", "City", deaf=("Next field",))
    outcome, _ = await run(form, click_in(10, "Name", "Name focused"), type_there("Kai", "Name: Kai"),
                           TAB | {"expect": {"kind": "none"}}, type_there("Bonn", "= Bonn"), SEARCH, app="Form")
    assert "Search" not in form.ran and not outcome.complete


@pytest.mark.parametrize("first", ["none", "tree_text"])
async def test_the_same_text_twice_in_a_field_of_which_the_second_was_lost_fails(first):
    form = Form("Pin")
    begin = type_in(10, "Pin", "55", "Pin: 55") | ({"expect": {"kind": "none"}} if first == "none" else {})
    act = form.act

    async def lose_the_second(title, code, **options):
        form.deaf = (10,) if form.ran else ()
        return await act(title, code, **options)

    form.act = lose_the_second
    outcome, _ = await run(form, begin, type_in(10, "Pin", "55", "Pin: 5555"), SEARCH, app="Form")
    assert len(form.ran) == 2 and not outcome.complete


@pytest.mark.parametrize("other", ["combo box City", "combo box (collapsed, focusable) City", "Auswahlfeld City",
                                   "drop down list City", "editable combo box City", "editable combo box City, Value: Bonn",
                                   "very long role of many words (focusable) City", "button Choose a City now"])
async def test_a_tab_to_a_field_whose_name_only_begins_as_the_check_fails(other):
    form = Form("Name", "City of birth")
    form.focus, form.button = 10, other
    whole = form.tree
    form.tree = lambda: whole().replace("31 button ", "31 ")
    outcome, _ = await run(form, TAB | {"expect": tree_text("City focused")}, type_there("Bonn", "Bonn"), SEARCH, app="Form")
    assert form.ran == ["Next field"] and not outcome.complete


async def test_two_controls_of_one_name_cannot_be_told_apart():
    form = Form("Name", "City")
    form.focus, form.button = 10, "drop down list (focusable) City"
    whole = form.tree
    form.tree = lambda: whole().replace("31 button ", "31 ")
    outcome, _ = await run(form, TAB | {"expect": tree_text("City focused")}, type_there("Bonn", "Bonn"), SEARCH, app="Form")
    assert form.ran == ["Next field"] and not outcome.complete


async def test_a_label_beside_a_field_is_no_other_field():
    form = Form("Name", "City")
    form.focus = 10
    whole = form.tree
    form.tree = lambda: whole() + "  60 text City\n"
    outcome, _ = await run(form, TAB | {"expect": tree_text("City focused")}, type_there("Bonn", "City: Bonn"), SEARCH,
                           app="Form")
    assert outcome.finished


async def test_a_plan_whose_checks_all_held_reads_as_before():
    # The recorded demo runs compare what the model is given word for word.
    form = Form("Name")
    outcome, _ = await run(form, type_in(10, "Name", "Ada", 'Value: "Ada"'), SEARCH, app="Form")
    assert outcome.text.endswith("\nAll steps ran and their checks held. The task is done.")


@pytest.mark.parametrize("check", ['Value: "Ada"', 'edit (text-input, reports focus) Name, Value: "Ada" now'])
async def test_a_failed_check_reads_as_before_where_no_other_field_was_quoted(check):
    form = Form("Name")
    form.button = "Submit"
    whole = form.tree
    form.tree = lambda: whole().replace('Value: "Ada"', "Value: Ada")
    submit = {"kind": "click", "title": "Submit", "element": 31, "label": "button Submit", "risky": True,
              "expect": tree_text("Sent")}
    outcome, _ = await run(form, type_in(10, "Name", "Ada", check), submit, app="Form")
    assert form.ran == ["Type Name"] and "the field it went to" not in outcome.text


@pytest.mark.parametrize("line", ["spinner Pin, Value: {}", "edit (text-input) Pin {}", "spinner (focusable) Pin {}"])
@pytest.mark.parametrize("last", [False, True])
async def test_the_report_names_the_element_of_the_step_whatever_kind_it_is(line, last):
    form = Form("Name", "Pin", show=lambda typed: typed[::-1])
    whole = form.tree
    form.tree = lambda: "".join(
        row if not row.startswith("  11 ") else f"  11 {line.format(form.fields[11][1])}\n  12 {line.format(77)[:-2]}77\n"
        for row in whole().splitlines(keepends=True))
    label = line.split(" Pin")[0].split(" (")[0] + " Pin"
    check = line.format("4512")
    step = type_in(11, "Pin", "4512", check) | {"label": label}
    outcome, _ = await run(form, step, *([] if last else [SEARCH]), app="Form")
    said = outcome.text.split("The app now")[0]
    assert len(form.ran) == 1 and "2154" in said and "77" not in said


class Hands:
    """The user's hands: a pause while a step's check is read."""

    count = 0

    def steered(self):
        return False

    def holds(self):
        return self.count

    def ids_current(self, app):
        return True


@pytest.mark.parametrize("now", ["typed by the user", "KAI"])
async def test_what_the_user_did_in_a_pause_is_not_the_steps_input(now):
    form, hands = Form("Name", deaf=(10,)), Hands()
    act, clock = form.act, Clock()

    async def then_the_user(title, code, **options):
        reply = await act(title, code, **options)
        hands.count, form.fields[10][1] = 1, now
        return reply

    form.act = then_the_user
    outcome = await PlanRun(form, clock=clock, sleep=clock.sleep, watch=hands)(
        {"app": "Form", "steps": [type_in(10, "Name", "Kai", "Name: Kai"), SEARCH], "done": True, "summary": "Done"})
    assert form.ran == ["Type Name"] and "the run was paused" in outcome.text and not outcome.complete


@pytest.mark.parametrize("form,steps", [
    (Form("Name", deaf=(10,)), [type_in(10, "Name", "Kai", "Name: Kai")]),
    (Form("Name", deaf=(10,)), [click_in(10, "Name", "Name focused")]),
], ids=["type", "click"])
async def test_a_field_that_took_nothing_fails(form, steps):
    outcome, waited = await run(form, *steps, SEARCH, app="Form")
    assert len(form.ran) == 1 and outcome.records[0]["result"] == "check failed" and waited >= 2.5


async def test_text_that_went_into_another_field_than_the_step_names_fails():
    form = Form("Name", "City")
    form.focus = 11

    async def act(title, code, **options):
        return await Form.act(form, title, code.replace(".element(10)", ""), **options)

    form.act = act
    await run(form, type_in(10, "Name", "Kai", "Name: Kai"), SEARCH, app="Form")
    assert len(form.ran) == 1


@pytest.mark.parametrize("step", [SEARCH, ENTER], ids=["button", "enter"])
async def test_a_button_or_enter_whose_check_fails_ends_the_plan_though_the_app_changed(step):
    # Its check is about what it did, not its own input: "Out of stock" is a change too, and the next step's check
    # may hold all the same.
    form = Form("Name")
    outcome, _ = await run(form, step | {"expect": tree_text("In your cart")}, type_in(10, "Name", "Kai", "Kai"), app="Form")
    assert len(form.ran) == 1 and "Found 3" in outcome.text and not outcome.complete


async def test_a_form_is_not_sent_after_a_check_that_failed():
    form = Form("Name")
    send = {"kind": "click", "title": "Go", "element": 31, "label": "button Send", "expect": tree_text("Sent")}
    outcome, _ = await run(form, type_in(10, "Name", "Kai", "Name: Kai"), send, app="Form")
    assert form.ran == ["Type Name"] and outcome.records[0]["result"] == "check failed"


def without_check(step):
    return {name: value for name, value in step.items() if name != "expect"}


async def test_a_step_whose_check_was_left_out_runs_unchecked():
    form = Form("Name", "City")
    outcome, _ = await run(form, without_check(type_in(10, "Name", "Kai", "")), type_in(11, "City", "Bonn", "Bonn"), SEARCH,
                           app="Form")
    assert outcome.finished


@pytest.mark.parametrize("steps", [
    [without_check(type_in(10, "Name", "Kai", "")),
     {"kind": "click", "title": "Go", "element": 31, "label": "button Send", "expect": tree_text("Sent")}],
    [{"kind": "key", "title": "Save", "text": "ctrl+s", "window": 0}],
], ids=["before", "itself"])
async def test_a_check_is_not_left_out_where_harm_may_be_done(steps):
    form = Form("Name")
    outcome, _ = await run(form, *steps, app="Form")
    assert form.ran == [] and "expect.kind must be one of" in outcome.text


async def test_the_agents_desktop_asks_the_bridge():
    asked = []

    async def asks(title, code):
        asked.append((title, code))
        return True

    desktop = ToolkitDesktop(SimpleNamespace(call=None), None, asks=asks)
    assert await desktop.asks("Press Enter", "code") and asked == [("Press Enter", "code")]
    assert ToolkitDesktop(SimpleNamespace(call=None), None).asks is None
