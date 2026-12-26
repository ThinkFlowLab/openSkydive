"""A plan goes on when an app without a text field took the text of a step and shows it its own way.

A calculator turns "123*456" into "123 ×" and 456, so a check for the typed text can never hold there: the plan waited
for its whole time, then stopped before "=" although the input was right. Only the driver knows that the app itself
interprets the characters (scripts/computer-use-patches/0033); its receipt says so.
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
    assert "shows it its own way" in outcome.text


@pytest.mark.parametrize("text,check,lines", [
    ("789+123", "789+", ("Expression is 789 +", "Display is 123")),  # a part of it
    ("123*456", "123×456", TAKEN),  # the model guessed the app's sign
    ("123*456", "text 123*456", ("Expression is 123 ×", "456")),  # with the role, as the tree writes a line
    ("12*3456", "12*3456", ("Expression is 12 ×", "Display is 3,456")),
    ("1+2+3", "1+2+3", ("Expression is 3 +", "Display is 3")),  # the app added up the first two already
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


@pytest.mark.parametrize("desktop", [
    Keypad(("Expression is", "Display is 0")),  # nothing taken
    Keypad(("Expression is", "Display is 123,456")),  # the sign was lost
    Keypad(("Expression is 123 ×", "Display is 45")),  # cut short
    Keypad(("Expression is", "Clock is 12")),  # something else changed
    Keypad(TAKEN, receipt=FIELD),  # a text field shows what is typed, so another text there is wrong
], ids=["nothing", "joined", "cut", "other", "field"])
async def test_input_not_shown_to_have_arrived_fails(desktop):
    outcome, _ = await run(desktop, SUM, EQUALS)
    assert desktop.ran == ["Type the sum"] and outcome.records[0]["result"] == "check failed"


@pytest.mark.parametrize("check", ["56088", "Saved 123*456", "999*456", "Display is 7"])
async def test_a_check_for_something_other_than_the_input_fails(check):
    desktop = Keypad(TAKEN, RESULT)
    outcome, _ = await run(desktop, SUM | {"expect": {"kind": "tree_text", "text": check}}, EQUALS)
    assert desktop.ran == ["Type the sum"] and not outcome.complete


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


async def test_nothing_is_let_pass_when_no_result_is_checked_at_the_end():
    desktop = Keypad(TAKEN)
    await run(desktop, SUM, EQUALS | {"expect": {"kind": "none"}})
    assert desktop.ran == ["Type the sum"]


async def test_the_agents_desktop_asks_the_bridge():
    asked = []

    async def asks(title, code):
        asked.append((title, code))
        return True

    desktop = ToolkitDesktop(SimpleNamespace(call=None), None, asks=asks)
    assert await desktop.asks("Press Enter", "code") and asked == [("Press Enter", "code")]
    assert ToolkitDesktop(SimpleNamespace(call=None), None).asks is None
