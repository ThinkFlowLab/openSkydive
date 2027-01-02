"""The last step typed all of its text and only its check was wrong: the plan stops once the app stands still.

"456" in Notepad with a check for "Document: 456", or "135*566=" with a check for a wrong product: the check can never
hold, yet the plan waited for its whole time before the model saw the app (2.5 s). It does not count as held, and what
is not known to be there whole is waited for as before.
"""

import json

import pytest

from openskydive_bridge.plan_runner import FIELD_SETTLE, TIMEOUTS, PlanRun, Reply
from openskydive_bridge.plan_steps import Expect, Step, presses_again, shows_all_typed

from .driver_delivery import element_read, element_reply
from .test_plan_input_own_way import FIELD, KEYS, QUEUED, Clock

WHOLE = TIMEOUTS["tree_text"]
NATIVE = "Native current-selection text edit dispatched to the original Edit. Read to verify text."
NOT_SEEN = "No change was seen in the field"


def shown(text: str) -> str:
    """As the driver writes a text: quoted when it is empty or holds a comma, a quote or a line break."""
    return json.dumps(text, ensure_ascii=False) if not text or set(text) & set(',"\\\n\r>') else text


def editor(text: str, *, label: str = "Document text", role: str = "document (text-input, reports focus) Text editor",
           more: str = "") -> str:
    return ('Window 0: "Notes", App: "Notes"; computer.app("Notes").read(window=0).\nTree: full\n'
            f"1 window (focusable) Notes\n\tRegion: 2 {role}, {label}: {shown(text)}\n\t3 text Line 1\n{more}")


def keypad(above: str, display: str) -> str:
    return ('Window 0: "Keypad", App: "Keypad"; computer.app("Keypad").read(window=0).\nTree: full\n'
            f'1 window (focusable) Keypad\n  2 text "{above}"\n  3 text (reports focus) {display}\n  4 button Equals\n')


class App:
    """An app that shows ``before``, and ``after`` as (seconds since the text was typed, tree)."""

    def __init__(self, before: str, *after, receipt: str = NATIVE, clock: Clock | None = None):
        self.before, self.receipt, self.clock = before, receipt, clock or Clock()
        self.after = [(0.0, tree) if isinstance(tree, str) else tree for tree in after]
        self.at: float | None = None
        self.ran: list[str] = []

    def tree(self) -> str:
        if self.at is None:
            return self.before
        return [tree for at, tree in self.after if self.clock.now - self.at >= at - 1e-9][-1]

    async def act(self, title, code, *, risky=False, ready=None):
        if ready is not None:
            await ready()
        self.ran.append(title)
        typed = "type_text" in code or "paste" in code
        if typed:
            self.at = self.clock.now
        return Reply(True, f"Action [dispatched]: #1 Window 0 / {'insert' if typed else 'key'}. "
                           f"{self.receipt if typed else KEYS}")

    async def read(self, code):
        number = element_read(code)
        if number is not None:
            return Reply(True, element_reply(self.tree().replace("Region: ", ""), number))
        return Reply(True, "app=0 window=0 'Notes' (background app)" if "list_windows" in code else self.tree())

    async def asks(self, title, code):
        return False


def typing(text: str, check: str = "nowhere", **more) -> dict:
    return {"kind": "type", "title": "Type it", "text": text, "window": 0,
            "expect": {"kind": "tree_text", "text": check}, **more}


async def run(app: App, *steps):
    outcome = await PlanRun(app, clock=app.clock, sleep=app.clock.sleep)(
        {"app": "Notes", "steps": list(steps), "done": True, "summary": "Done"})
    return outcome, app.clock.now


def soon(outcome, waited: float) -> bool:
    """The plan stopped early, said that the text is there, and did not count the check as held."""
    assert not outcome.finished and not outcome.complete
    told = "all of the typed text" in outcome.text
    assert told is (waited < WHOLE) is (outcome.records[-1].get("why") == "arrived_other_check"), outcome.text
    assert not told or FIELD_SETTLE <= waited <= FIELD_SETTLE + 0.3
    assert outcome.records[-1]["result"] == "check failed"
    return told


@pytest.mark.parametrize("before,typed,after", [
    ("", "456", "456"),
    ("", "one, two, three", "one, two, three"),
    ("", 'say "yes", then', 'say "yes", then'),
    ("abc", "456", "456abc"),
    ("abc", "456", "a456bc"),
    ("abc", "456", "abc456"),
    ("first\rsecond", "456", "first\rsecond456"),
])
async def test_text_that_is_all_in_the_editor_is_not_waited_for(before, typed, after):
    outcome, waited = await run(App(editor(before), editor(after)), typing(typed))
    assert soon(outcome, waited)
    assert "nowhere" in outcome.text and "type it again" in outcome.text


@pytest.mark.parametrize("before,typed,after", [
    ("", "456", ""),  # nothing came
    ("", "456", "45"),  # a part came
    ("", "one, two", "one"),  # up to the comma
    ("", "456", "465"),
    ("", "Abc", "abc"),
    ("456", "456", "456"),  # was it there before?
    ("4", "44", "44"),  # the first 4 beside the old one, or both in its place
    ("abc", "456", "abc45"),
    ("abc", "456", "ab456"),  # something else went away
])
async def test_text_that_is_not_known_to_be_there_whole_is_waited_for(before, typed, after):
    outcome, waited = await run(App(editor(before), editor(after)), typing(typed))
    assert not soon(outcome, waited)


@pytest.mark.parametrize("first,goes_to", [
    ({"kind": "click", "title": "Click the editor", "element": 2, "label": "Text editor", "expect": {"kind": "none"}},
     {"window": None, "element": 2, "label": "Text editor"}),
    ({"kind": "key", "title": "Select all", "text": "ctrl+a", "window": 0, "expect": {"kind": "none"}}, {}),
])
async def test_after_a_click_on_the_editor_or_select_all(first, goes_to):
    last = {name: value for name, value in typing("456", **goes_to).items() if value is not None}
    outcome, waited = await run(App(editor("abc"), editor("456")), first, last)
    assert not outcome.finished and "all of the typed text" in outcome.text and waited < WHOLE


def test_after_another_step_since_the_tree_was_read_it_is_not_known():
    step = Step("type", "Type it", Expect("tree_text", "nowhere"), text="456", window=0)
    before, after = editor("abc"), editor("ab456c")
    assert shows_all_typed(step, (), before, after, False)
    for key, known in (("ctrl+a", True), ("backspace", False), ("tab", False)):
        earlier = Step("key", "Press it", Expect("none"), text=key, window=0)
        assert shows_all_typed(step, (earlier,), before, after, False) is known


@pytest.mark.parametrize("before,after", [
    (editor("", label="Value"), editor("456", label="Value")),  # a search field: its results may still come
    (editor("", role="secure text field (text-input, reports focus) Password"),
     editor("456", role="secure text field (text-input, reports focus) Password")),
    (editor("", more="\t4 edit (text-input) Password, Protected: true\n"),
     editor("456", more="\t4 edit (text-input) Password, Protected: true\n")),
    (editor(""), editor("456").replace("Document text:", "Document text preview:")),
    (editor(""), editor("456", role="document (text-input) Text editor")),  # the focus went elsewhere
    (editor("x", role='document (text-input, reports focus) "a, Document text: b"'),
     editor("x", role='document (text-input, reports focus) "a, Document text: 456"')),  # its name, not its text
])
async def test_other_fields_are_waited_for(before, after):
    outcome, waited = await run(App(before, after), typing("456"))
    assert not soon(outcome, waited)


@pytest.mark.parametrize("receipt", [
    "Dispatched the characters, but the window may not have taken them. No text in the window changed.",
    f"{FIELD} {NOT_SEEN}.",
])
async def test_a_receipt_that_doubts_the_text_is_waited_for(receipt):
    outcome, waited = await run(App(editor(""), editor("456"), receipt=receipt), typing("456"))
    assert not soon(outcome, waited)


@pytest.mark.parametrize("typed,above,display,early", [
    ("135*566=", "Expression is 135 × 566=", "Display is 76,410", True),
    ("84/4=", "Expression is 84 ÷ 4=", "Display is 21", True),
    ("9-4=", "Expression is 9 − 4=", "Display is 5", True),
    ("9-4=", "Expression is 9 + 4=", "Display is 13", False),
    ("9/4=", "Expression is 9 × 4=", "Display is 36", False),
    ("135*566=", "Expression is 135 × 56=", "Display is 7,560", False),
    ("135*566=", "Expression is", "Display is 0", False),
    ("ABC", "Expression is abc", "Display is abc", False),
])
async def test_a_window_without_a_field(typed, above, display, early):
    app = App(keypad("Expression is", "Display is 0"), keypad(above, display), receipt=QUEUED)
    outcome, waited = await run(app, typing(typed, "Display is 76320"))
    assert soon(outcome, waited) is early


async def test_a_right_check_holds_at_once():
    outcome, waited = await run(App(editor(""), editor("456")), typing("456", "456"))
    assert waited == 0 and outcome.records[-1]["result"] == "ok"


async def test_a_result_that_comes_late_still_counts():
    app = App(keypad("Expression is", "Display is 0"), keypad("Expression is 135 × 566=", "Display is 0"),
              (0.3, keypad("Expression is 135 × 566=", "Display is 76,410")), receipt=QUEUED)
    outcome, _ = await run(app, typing("135*566=", "Display is 76410"))
    assert outcome.finished


async def test_an_app_that_keeps_changing_is_waited_for():
    busy = [(n / 10, editor("456", more=f"\t4 text Tick {n}\n")) for n in range(40)]
    outcome, waited = await run(App(editor(""), *busy), typing("456"))
    assert not soon(outcome, waited)


async def test_a_dialog_ends_the_plan_as_before():
    dialog = editor("456").replace("Tree: full\n", 'Tree: full\nBlocked by: Window 1 "Question"\n')
    outcome, _ = await run(App(editor(""), (0, editor("456")), (0.3, dialog)), typing("456"))
    assert "all of the typed text" not in outcome.text and "did not expect" in outcome.text


async def test_a_pause_while_it_waits_leaves_unsaid_who_wrote_the_text():
    app = App(editor(""), editor("456"))
    plan = PlanRun(app, clock=app.clock, sleep=app.clock.sleep)
    plan._watch.holds = lambda: 0 if app.at is None else 1
    outcome = await plan({"app": "Notes", "steps": [typing("456")], "done": True, "summary": "Done"})
    assert "all of the typed text" not in outcome.text and not outcome.finished


async def test_text_of_several_lines_is_waited_for(monkeypatch):
    monkeypatch.setattr("sys.platform", "win32")
    outcome, _ = await run(App(editor(""), editor("a\nb")), typing("a\nb"))
    assert "all of the typed text" not in outcome.text


# ---- a typing step on the way


class Unsure(App):
    """Nobody can say beforehand whether a step would be asked about, as where a model judges each one."""

    async def asks(self, title, code):
        return True


def key(text: str, check: str | None = None) -> dict:
    expect = {"kind": "none"} if check is None else {"kind": "tree_text", "text": check}
    return {"kind": "key", "title": "Go on", "text": text, "window": 0, "expect": expect}


START = keypad("Expression is", "Display is 0")


async def on_the_way(app: App, typed: str, check: str | None, *more):
    first = {**typing(typed, check or ""), **({} if check else {"expect": None})}
    plan = PlanRun(app, clock=app.clock, sleep=app.clock.sleep)
    outcome = await plan({"app": "Notes", "steps": [{k: v for k, v in first.items() if v is not None}, *more]})
    return outcome, app.ran[1:], outcome.records[0]


@pytest.mark.parametrize("typed,check,above,display", [
    ("135*565", None, "Expression is", "Display is 135 × 565"),
    ("135*565", "135 × 565", "Expression is", "Display is 135 ∗ 565"),
    ("84/4+", "84/4+", "Expression is 84 ÷ 4 +", "Display is 21"),
    ("1234567*2+", None, "Expression is 1,234,567 × 2 +", "Display is 2,469,134"),
])
async def test_text_that_is_all_there_is_not_waited_for_before_another_step(typed, check, above, display):
    """The next step runs at once where no later step may do harm. Else the plan stops, as it did after the whole wait."""
    after = keypad(above, display)
    outcome, went_on, record = await on_the_way(App(START, after, receipt=QUEUED), typed, check, key("5"))
    assert went_on == ["Go on"] and record["check_ms"] == 0, outcome.text
    outcome, went_on, record = await on_the_way(Unsure(START, after, receipt=QUEUED), typed, check, key("5"))
    assert not went_on and record["result"] == "check failed" and record["why"] == "arrived_other_check"
    assert FIELD_SETTLE * 1000 <= record["check_ms"] <= FIELD_SETTLE * 1000 + 300
    assert "type it again" in outcome.text and "Steps after 1 were not run." in outcome.text


@pytest.mark.parametrize("above,display", [
    ("Expression is", "Display is 0"),  # nothing came
    ("Expression is", "Display is 135 × 56"),
    ("Expression is", "Display is 135 + 565"),
    ("Expression is", "Display is 1,355 × 65"),
])
async def test_no_step_runs_while_the_text_is_not_all_there(above, display):
    outcome, went_on, record = await on_the_way(Unsure(START, keypad(above, display), receipt=QUEUED), "135*565", None, key("5"))
    assert not went_on and record["result"] == "check failed" and "why" not in record
    assert record["check_ms"] >= WHOLE * 1000 and "Steps after 1 were not run." in outcome.text


async def test_text_that_comes_late_is_waited_for():
    app = Unsure(START, keypad("Expression is", "Display is 135 ×"), (1.0, keypad("Expression is", "Display is 135 × 565")),
                 receipt=QUEUED)
    _, _, record = await on_the_way(app, "135*565", None, key("5"))
    assert record["why"] == "arrived_other_check" and 1500 <= record["check_ms"] <= 1800


@pytest.mark.parametrize("app,typed,check", [
    (Unsure(START, keypad("Expression is", "Display is 135 × 565"), receipt=QUEUED), "135*565", "Saved 135*565"),
    (Unsure(editor(""), editor("456")), "456", "Saved"),
])
async def test_a_check_that_says_more_than_the_text_stops_the_plan_early_and_nothing_after_it_runs(app, typed, check):
    outcome, went_on, record = await on_the_way(app, typed, check, key("5"))
    assert not went_on and record["result"] == "check failed" and record["why"] == "arrived_other_check"
    assert record["check_ms"] <= FIELD_SETTLE * 1000 + 300 and "Steps after 1 were not run." in outcome.text


@pytest.mark.parametrize("sure", [App, Unsure])
async def test_a_key_whose_result_is_there_already_is_not_pressed_again(sure):
    """135*565= and then the key "=" again, which would multiply once more (1-1, the real Calculator)."""
    app = sure(START, keypad("Expression is 135 × 565=", "Display is 76,275"), receipt=QUEUED)
    outcome, went_on, record = await on_the_way(app, "135*565=", None, key("=", "76,275"))
    assert not went_on and record["why"] == "arrived_other_check" and "76,275" in outcome.text


async def test_the_next_step_runs_when_its_check_names_only_the_text_that_is_there():
    app = App(START, keypad("Expression is", "Display is 135 × 565"), receipt=QUEUED)
    _, went_on, _ = await on_the_way(app, "135*565", None, key("right", "135 × 565"))
    assert went_on


LISTED = "\t4 list Recent\n\t\t5 text gold price\n"


def bar(focus: bool, text: str, more: str = "") -> str:
    return ('Window 0: "Notes", App: "Notes"; computer.app("Notes").read(window=0).\nTree: full\n'
            f"1 window (focusable) Notes\n\t2 edit (text-input{', reports focus' if focus else ''}) Address, Value: {text}\n{more}")


class Bar(App):
    """An address bar that lists earlier searches once it is clicked."""

    def tree(self) -> str:
        return bar(bool(self.ran), "gold price" if self.at is not None else "", LISTED if self.ran else "")


@pytest.mark.parametrize("check", [None, "gold price"])
@pytest.mark.parametrize("sure", [True, False])
async def test_the_text_to_type_may_stand_in_a_list_that_the_click_opened(sure, check):
    app = Bar("")
    app.asks = lambda title, code: answered(not sure)
    click = {"kind": "click", "title": "Click the address bar", "element": 2, "label": "Address",
             "expect": {"kind": "tree_text", "text": "Address focused"}}
    enter = {k: v for k, v in typing("gold price", check or "").items() if check or k != "expect"}
    outcome, waited = await run(app, click, enter, key("right"))
    assert app.ran == (["Click the address bar", "Type it", "Go on"] if sure else ["Click the address bar"]), outcome.text
    assert waited == 0 or not sure


async def answered(value):
    return value


@pytest.mark.parametrize("typed,kind,text,again", [
    ("135*565=", "key", "=", True),
    ("135*565+", "key", "+", True),
    ("135*565", "key", "=", False),
    ("135*565=", "key", "+", False),
    ("135*565=", "key", "enter", False),
    ("44", "key", "4", False),  # one more digit is more input
    ("135*565=", "type", "=", False),
])
def test_only_the_sign_that_the_input_ended_in_is_pressed_again(typed, kind, text, again):
    first, then = (Step(k, "Go on", Expect("none"), text=t, window=0) for k, t in (("type", typed), (kind, text)))
    assert presses_again(first, then) is again
