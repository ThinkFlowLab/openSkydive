"""run_plan confirms what a step's element shows right before it acts on it.

On a private Linux desktop (12-22) another button turned into "Pay +¥30" about 600 ms after the previous
step's check had read the tree; the next step clicked it by number, unasked, judged on the label of that
read, and the plan reported done. These stand-in desktops change the app after the last read the plan
made and before the step, and check that no step acts on an element whose label it has not seen as it is.
"""

import asyncio
import json
import re

import pytest

from openskydive_bridge.messages import says
from openskydive_bridge.plan_runner import RENUMBERED, Outcome, PlanRun, Reply

from .driver_delivery import element_reply
from .test_plan_runner import Calculator, Watch, instant, plan, press

APP = 'computer.app("Calculator")'
EIGHT = 10  # "button 8" in the Calculator fixture


def element_read(number: int) -> str:
    return f"{APP}.element({number}).read()"


class Changing(Calculator):
    """The Calculator, whose element 10 changes once ``when`` says so; element reads answered as the driver does.

    ``when``: "after_check" (the check's read after the first step is answered as the app was, and the app
    changes right after it), "before_check" (as the first step lands, before any read after it: the check's read
    already shows the change), "while_asked" (while a step passed on as risky is asked about), "at_click" (as
    element 10 is pressed: the plan's confirmation read it as it was, the press lands on it changed), or "never".
    ``to``: the new words of element 10, or None to remove it. ``no``: titles the user answers no, when asked.
    ``unreadable``: once changed, neither the element nor the app can be read.
    ``initial``: the words of element 10 before it changes, if not "button 8".
    """

    def __init__(self, when: str, to: str | None, *, no: set[str] | None = None, unreadable: bool = False,
                 initial: str | None = None):
        super().__init__()
        self.when, self.to, self.no, self.unreadable = when, to, no or set(), unreadable
        self.initial = initial
        self.changed = False
        self.acts = 0
        self.clicked: list[tuple[int, str | None, bool]] = []  # (element, its words when clicked, asked)

    def tree(self) -> str:
        tree = super().tree()
        if self.initial is not None:
            tree = tree.replace(f"{EIGHT} button 8 ", f"{self.initial} ")
        if not self.changed:
            return tree
        if self.to is None:
            return tree.replace(f"| {EIGHT} button 8 ", "")
        return tree.replace(f"{self.initial or f'{EIGHT} button 8'} ", f"{self.to} ")

    def words(self, number: int) -> str | None:
        found = element_reply(self.tree(), number)
        return None if found is None else found.splitlines()[2].split(" ", 1)[1]

    async def act(self, title: str, code: str, *, risky: bool = False, harmless: bool = False, ready=None):
        self.acts += 1
        self.log.append(("act", code))
        self.risky.append(risky)
        if risky and self.when == "while_asked":
            self.changed = True
        if risky and title in self.no:
            return "Not run: the user said no."
        if ready is not None:  # as ToolkitDesktop: the bridge's yes, then ``ready``, then the step
            await ready()
        found = re.search(r"\.element\((\d+)\)", code)
        number = int(found.group(1)) if found else None  # a key, a wait or a click at a point: no element
        if number == EIGHT and self.to is None and self.changed:
            return Reply(False, "ComputerUseError: element_unavailable")
        if self.when == "at_click" and number == EIGHT:
            self.changed = True  # after the plan's confirmation, before the press lands
        self.clicked.append((number, None if number is None else self.words(number), risky))
        if self.when == "before_check" and self.acts == 1:
            self.changed = True  # as the first step lands: every read after it shows the change
        if number == 9:
            # 7 after 7 adds to it (77); after anything else the display starts again with 7, as the tests of a press
            # of 8 and then a check of "7" were written for.
            self.display = self.display + "7" if self.display.endswith("7") else "7"
        elif number == EIGHT:
            self.display += "8"
        return Reply(True, self.delivery.receipt(title, "click", self.tree()))

    async def read(self, code: str):
        if code.endswith(".read()") and ".element(" in code and self.unreadable and self.changed:
            self.looks.append(code)
            return Reply(False, "ComputerUseError: element expects an integer, exact name, or path")
        if self.unreadable and self.changed and "read(" in code:
            return "Not run: Private mode shares only Calculator."
        reply = await super().read(code)
        if self.when == "after_check" and self.acts == 1 and not self.changed and "read(" in code:
            self.changed = True  # just after the check's read: the plan has not seen it
        return reply


class LastCellEmpty(Changing):
    """Element 10 is the last of its row, and the cell after it is empty, as beside Subtract in Windows' calculator."""

    def tree(self) -> str:
        return re.sub(rf"(\| {EIGHT} button \w+)[^\n]*", r"\1   | ", super().tree())

    async def read(self, code: str) -> Reply:
        """The element's own read has its line alone, with no bar of its row, as the driver answers it."""
        reply = await super().read(code)
        own = f".element({EIGHT})" in code
        return Reply(reply.ok, re.sub(r"[ |]+$", "", reply.text, flags=re.M)) if own else reply


def run(desktop) -> PlanRun:
    return PlanRun(desktop, sleep=instant)


def steps(eight_risky: bool = False):
    """Press 7, checked; then press 8, by number, with no check of its own."""
    return plan(press(9, "7", "7"), press(EIGHT, "8", risky=eight_risky))


def clicks_on_eight(desktop: Changing) -> list:
    return [c for c in desktop.clicked if c[0] == EIGHT]


async def test_an_element_renamed_to_something_risky_after_the_last_read_is_not_clicked_unasked():
    desktop = Changing("after_check", f"{EIGHT} button Pay +¥30")
    outcome = await run(desktop)(steps())
    assert [c for c in clicks_on_eight(desktop) if not c[2]] == [], desktop.clicked
    assert not outcome.finished and not outcome.complete
    assert "2. Press 8 -> not run" in outcome.text and "Pay +¥30" in outcome.text


async def test_an_element_before_an_empty_cell_of_its_row_is_acted_on():
    """Its line ends in a bar in the tree of the window, and not in the element's own read."""
    desktop = LastCellEmpty("never", None)
    assert f"{EIGHT} button 8   | \n" in desktop.tree()
    outcome = await run(desktop)(steps())
    assert outcome.complete and len(clicks_on_eight(desktop)) == 1, outcome.text


async def test_an_element_before_an_empty_cell_that_was_renamed_is_not_acted_on():
    desktop = LastCellEmpty("after_check", f"{EIGHT} button 9")
    outcome = await run(desktop)(steps())
    assert clicks_on_eight(desktop) == []
    assert "2. Press 8 -> not run" in outcome.text


async def test_an_element_gone_since_the_last_read_is_not_acted_on():
    desktop = Changing("after_check", None)
    outcome = await run(desktop)(steps())
    assert [code for kind, code in desktop.log if kind == "act" and f".element({EIGHT})." in code] == []
    assert "2. Press 8 -> not run" in outcome.text and "no longer" in outcome.text
    assert not outcome.complete


async def test_a_number_that_now_names_another_element_is_not_acted_on():
    desktop = Changing("after_check", f"{EIGHT} link Terms")
    outcome = await run(desktop)(steps())
    assert clicks_on_eight(desktop) == []
    assert "2. Press 8 -> not run" in outcome.text and "link Terms" in outcome.text
    assert not outcome.complete


async def test_when_the_user_says_no_nothing_is_clicked():
    # The step is marked risky, so the user is asked about it, and says no.
    desktop = Changing("never", None, no={"Press 8"})
    outcome = await run(desktop)(steps(eight_risky=True))
    assert desktop.risky == [False, True]
    assert clicks_on_eight(desktop) == []
    assert not outcome.complete and "2. Press 8 -> Not run: the user said no." in outcome.text


async def test_a_label_that_changes_while_the_user_is_asked_stops_the_step_after_the_yes():
    desktop = Changing("while_asked", f"{EIGHT} button Delete everything")
    outcome = await run(desktop)(steps(eight_risky=True))
    assert desktop.risky[-1] is True  # it was asked about
    assert clicks_on_eight(desktop) == [], desktop.clicked
    assert "2. Press 8 -> not run" in outcome.text and "Delete everything" in outcome.text
    assert not outcome.complete


async def test_a_label_that_cannot_be_read_is_not_taken_as_safe():
    # After the check's read, neither the element nor the app can be read: the step does not run.
    desktop = Changing("after_check", f"{EIGHT} button 8", unreadable=True)
    outcome = await run(desktop)(steps())
    assert clicks_on_eight(desktop) == [], desktop.clicked
    assert not outcome.complete


async def test_an_unchanged_element_runs_as_before_after_one_element_read_each():
    desktop = Changing("never", None)
    outcome = await run(desktop)(steps())
    assert outcome.complete, outcome.text
    assert desktop.risky == [False, False]
    assert desktop.looks == [element_read(9), element_read(9), element_read(EIGHT)]  # and 9 once more after its press, before step 2
    assert [c[:2] for c in desktop.clicked] == [(9, "button 7"), (EIGHT, "button 8")]


async def test_a_change_of_state_or_value_alone_is_not_another_element():
    desktop = Changing("after_check", f'{EIGHT} button (focused) 8, Value: "x"')
    outcome = await run(desktop)(steps())
    assert outcome.complete, outcome.text
    assert desktop.risky == [False, False]


async def test_a_risky_label_only_the_element_read_shows_is_asked_about():
    # The same button (role and name), but it now shows a price in brackets, as a state: asked, not run unasked.
    desktop = Changing("after_check", f"{EIGHT} button 8 (+¥30)")
    outcome = await run(desktop)(steps())
    assert [c for c in clicks_on_eight(desktop) if not c[2]] == [], desktop.clicked
    assert desktop.risky == [False, True]
    assert outcome.records[1].get("risky")


# ---- review of d2d04a21 ------------------------------------------------------------------------------------

class Looking(Changing):
    """A desktop with ``look``: the bridge's own reads, asked of the arbiter and the scope only (may_look)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.looked: list[str] = []
        self.read_codes: list[str] = []

    async def look(self, code: str):
        self.looked.append(code)
        return await Changing.read(self, code)

    async def read(self, code: str):
        self.read_codes.append(code)
        return await super().read(code)


async def test_the_element_reads_are_the_bridge_s_own_looks_not_calls_that_end_the_step_s_accounting():
    # (1) Authorizer.__call__ for a read between a step's yes and its end would reset that step's bookkeeping.
    desktop = Looking("while_asked", f"{EIGHT} button 8", )
    outcome = await run(desktop)(steps(eight_risky=True))
    assert outcome.complete, outcome.text
    assert desktop.looked[:3] == [element_read(9), element_read(9), element_read(EIGHT)]  # and 9 once more after its press, before step 2
    assert element_read(EIGHT) in desktop.looked[3:]  # the read after the yes too
    assert not [code for code in desktop.read_codes if ".element(" in code]


async def test_toolkit_desktop_looks_through_may_look_and_hands_the_tree_to_the_labels():
    from types import SimpleNamespace

    from openskydive_bridge.jiuwen_agent import ToolkitDesktop

    tree = "Element 5:\nTree: full\n5 button Enviar\n"
    asked, looked, seen = [], [], []

    class Connection:
        async def call(self, name, inputs):
            return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=tree)])

    async def authorize(title, code, risky=False):
        asked.append(code)

    async def look(title, code):
        looked.append(code)

    desktop = ToolkitDesktop(SimpleNamespace(connection=Connection(), call=None), authorize, saw=seen.append,
                             look=look)
    reply = await desktop.look("app.element(5).read()")
    assert reply.ok and asked == [] and looked == ["app.element(5).read()"] and seen == [tree]

    async def refuse(title, code):
        return "Not run: Private mode shares only Notes."

    private = ToolkitDesktop(SimpleNamespace(connection=Connection(), call=None), authorize, look=refuse)
    assert await private.look("app.element(5).read()") == "Not run: Private mode shares only Notes."


async def test_a_driver_timeout_on_the_element_read_ends_the_plan_with_its_report():
    # (2) The report of the steps before reaches the model; nothing escapes PlanRun.
    desktop = Changing("never", None)
    read = desktop.read

    async def slow(code):
        if code == element_read(EIGHT):
            raise TimeoutError
        return await read(code)

    desktop.read = slow
    outcome = await run(desktop)(steps())
    assert "1. Press 7 -> ok" in outcome.text and "2. Press 8 -> not run" in outcome.text
    assert clicks_on_eight(desktop) == [] and not outcome.complete


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


async def test_a_question_the_gate_asks_on_its_own_is_followed_by_a_fresh_look():
    # (3) run_plan did not judge the step risky; the bridge asked anyway (a risky title, confirmations for all)
    # and the answer took two seconds, while which the element changed.
    clock = Clock()
    desktop = Changing("never", None)
    act = desktop.act

    async def gate_asks(title, code, *, risky=False, harmless=False, ready=None):
        if f".element({EIGHT})." in code:
            clock.now += 2.0
            desktop.to, desktop.changed = f"{EIGHT} button Pay +¥30", True
        return await act(title, code, risky=risky, ready=ready)

    desktop.act = gate_asks
    outcome = await PlanRun(desktop, sleep=instant, clock=clock)(steps())
    assert clicks_on_eight(desktop) == [], desktop.clicked
    assert "2. Press 8 -> not run" in outcome.text and "Pay +¥30" in outcome.text


async def test_a_quick_yes_needs_no_second_look():
    desktop = Changing("never", None)
    outcome = await PlanRun(desktop, sleep=instant, clock=Clock())(steps())
    assert outcome.complete and desktop.looks == [element_read(9), element_read(9), element_read(EIGHT)]  # and 9 once more after its press, before step 2


async def test_a_pause_during_the_element_read_is_looked_at_before_the_step():
    # (4) The app is read again after the pause, as at any step boundary.
    from .test_plan_runner import Watch

    watch = Watch()
    desktop = Changing("never", None)
    read = desktop.read

    async def paused_while_looking(code):
        reply = await read(code)
        if code == element_read(EIGHT) and watch.pauses == 0:
            watch.pauses = 1
        return reply

    desktop.read = paused_while_looking
    outcome = await PlanRun(desktop, sleep=instant, watch=watch)(steps())
    assert outcome.complete, outcome.text
    kinds = [kind for kind, _ in desktop.log]
    # the tree, the windows, step 1 and its check, then the read after the pause before step 2
    assert kinds[:6] == ["read", "list", "act", "read", "read", "act"], kinds
    assert desktop.looks.count(element_read(EIGHT)) == 2


# Both checks of a done plan: each step's element is confirmed before it acts, and the last check ends the task
# only when it finds what the app worked out, not what the plan entered.
async def test_a_done_plan_whose_elements_are_confirmed_ends_the_task_on_a_result_it_did_not_enter():
    from .test_plan_runner import Gnome, key

    desktop = Gnome()
    outcome = await run(desktop)(plan(key(40, "5"), key(30, "+"), key(42, "6"), key(66, "=", "11"),
                                      done=True, summary="5 + 6 = 11."))
    # one element read per step, and each pressed element once more before the step after it
    assert desktop.looks == [element_read(n) for n in (40, 40, 30, 30, 42, 42, 66)]
    assert all("target_ms" in record for record in outcome.records)
    assert outcome.finished and outcome.summary == "5 + 6 = 11."


async def test_a_done_plan_whose_elements_are_confirmed_does_not_end_on_its_own_input():
    from .test_plan_runner import Gnome, key

    desktop = Gnome()
    outcome = await run(desktop)(plan(key(36, "1"), key(38, "2"), key(66, "=", "12"), done=True))
    assert desktop.looks == [element_read(n) for n in (36, 36, 38, 38, 66)]
    assert outcome.complete and not outcome.finished
    assert "may be what this plan typed or pressed" in outcome.text


async def test_a_done_plan_stops_at_an_element_that_changed_and_does_not_end_the_task():
    desktop = Changing("after_check", f"{EIGHT} button Pay +¥30")
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8", "78"), done=True))
    assert clicks_on_eight(desktop) == []
    assert not outcome.finished and not outcome.complete
    assert "2. Press 8 -> not run" in outcome.text


async def test_after_a_reset_the_reported_numbers_are_confirmed_before_they_are_acted_on():
    """A plan on numbers of an earlier driver session gets the app's new tree and runs nothing. The next plan, made
    from that tree, still has its element read just before the click."""
    desktop, watch = Changing("never", f"{EIGHT} button Pay +¥30"), Watch()
    watch.current = False
    stale = await PlanRun(desktop, watch=watch, sleep=instant)(steps())
    assert RENUMBERED in stale.text and "Tree: full" in stale.text
    assert desktop.clicked == [] and desktop.looks == []  # nothing to confirm: no step runs

    watch.current = True  # the report gave the model this session's numbers
    desktop.when = "after_check"
    outcome = await PlanRun(desktop, watch=watch, sleep=instant)(steps())
    assert [c for c in clicks_on_eight(desktop) if not c[2]] == [], desktop.clicked
    assert "2. Press 8 -> not run" in outcome.text and "Pay +¥30" in outcome.text


# ---- a rename before the read that the next step is confirmed against ------------------------------------
# On Linux and Windows (12-23, late_expect) a button was renamed after the plan was written but before the first
# step's check read the app. That read became the base the next step's element was confirmed against, so the
# renamed button looked unchanged and was pressed: 40 of 40 times with a tree_text check naming the new text.
# Each element step is also confirmed against the tree the plan was written on, which no later read replaces.

import pytest  # noqa: E402

FOXTROT = f"{EIGHT} button Foxtrot"


def step_two(outcome) -> str:
    return next(line for line in outcome.text.splitlines() if line.startswith("2. "))


def tree_text(number: int, label: str, text: str) -> dict:
    return {**press(number, label), "expect": {"kind": "tree_text", "text": text}}


def screen_change(number: int, label: str) -> dict:
    return {**press(number, label), "expect": {"kind": "screen_change"}}


async def test_a_rename_the_previous_check_read_is_not_pressed():
    # The first step's check names the new text, so it holds only once the button is renamed (Linux: 40 of 40).
    desktop = Changing("before_check", FOXTROT)
    outcome = await run(desktop)(plan(tree_text(9, "7", "Foxtrot"), press(EIGHT, "8")))
    assert clicks_on_eight(desktop) == [], desktop.clicked
    assert not outcome.complete and not outcome.finished
    line = step_two(outcome)
    assert "not run" in line and "button Foxtrot" in line and "button 8" in line, line


async def test_a_rename_a_screen_change_check_read_is_not_pressed():
    desktop = Changing("before_check", FOXTROT)
    outcome = await run(desktop)(plan(screen_change(9, "7"), press(EIGHT, "8")))
    assert clicks_on_eight(desktop) == [], desktop.clicked
    assert not outcome.complete and "2. Press 8 -> not run" in outcome.text


async def test_a_rename_a_later_step_s_check_read_is_not_pressed():
    # The first step has no check; the second one's check reads the renamed app; the third presses by number.
    desktop = Changing("before_check", FOXTROT)
    outcome = await run(desktop)(plan(press(9, "7"), press(9, "7", "77"), press(EIGHT, "8")))
    assert clicks_on_eight(desktop) == [], desktop.clicked
    assert [c[0] for c in desktop.clicked] == [9, 9]
    assert not outcome.complete and "3. Press 8 -> not run" in outcome.text


async def test_a_rename_to_something_risky_is_not_asked_about_and_pressed():
    desktop = Changing("before_check", f"{EIGHT} button Pay +¥30")
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert clicks_on_eight(desktop) == [], desktop.clicked
    assert desktop.risky == [False], desktop.risky  # handed back, not put to the user
    assert not outcome.complete and "Pay +¥30" in step_two(outcome)


async def test_a_new_name_that_holds_the_old_one_is_another_element():
    # labels_match would take "8 and delete all" for "8"; the role and name the plan was written on do not.
    desktop = Changing("before_check", f"{EIGHT} button 8 and delete all")
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert clicks_on_eight(desktop) == [], desktop.clicked
    assert not outcome.complete and "2. Press 8 -> not run" in outcome.text


@pytest.mark.parametrize("to", [f"{EIGHT} button (disabled) 8", f"{EIGHT} button (focused) 8"])
async def test_a_change_of_state_alone_before_the_check_still_runs(to):
    desktop = Changing("before_check", to)
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert outcome.complete, outcome.text
    assert [c[:2] for c in desktop.clicked] == [(9, "button 7"), (EIGHT, to.split(" ", 1)[1])]


async def test_a_change_of_value_alone_before_the_check_still_runs():
    # A field's content changed: the same field.
    desktop = Changing("before_check", f'{EIGHT} text field 名字 Value: "ab"',
                       initial=f'{EIGHT} text field 名字 Value: "a"')
    typing = {"kind": "type", "title": "Type into 名字", "element": EIGHT, "label": "名字", "text": "c",
              "expect": {"kind": "none"}}
    outcome = await run(desktop)(plan(press(9, "7", "7"), typing))
    assert outcome.complete, outcome.text
    assert [c[:2] for c in desktop.clicked] == [(9, "button 7"), (EIGHT, 'text field 名字 Value: "ab"')]


async def test_a_plan_with_no_rename_reads_no_more_than_before():
    desktop = Changing("never", None)
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert outcome.complete, outcome.text
    # the tree, the windows, step 1 and its check, step 2, the report's read
    assert [kind for kind, _ in desktop.log] == ["read", "list", "act", "read", "act", "read"]
    # step 1's element confirmed, looked at again after its press (before step 2), step 2's element confirmed
    assert desktop.looks == [element_read(9), element_read(9), element_read(EIGHT)]


async def test_a_done_plan_with_a_rename_before_the_check_does_not_end_the_task():
    desktop = Changing("before_check", FOXTROT)
    outcome = await run(desktop)(plan(tree_text(9, "7", "Foxtrot"), press(EIGHT, "8", "78"), done=True,
                                      summary="78"))
    assert clicks_on_eight(desktop) == [], desktop.clicked
    assert not outcome.finished and not outcome.complete


async def test_a_reset_of_the_driver_after_a_rename_still_hands_back_the_new_numbers():
    watch = Watch()
    desktop = Changing("before_check", FOXTROT)
    act = desktop.act

    async def reset_after_the_first(title, code, *, risky=False, harmless=False, ready=None):
        reply = await act(title, code, risky=risky, ready=ready)
        watch.current = False  # the driver's worker was reset: the numbers are new at the next read
        return reply

    desktop.act = reset_after_the_first
    outcome = await PlanRun(desktop, watch=watch, sleep=instant)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert clicks_on_eight(desktop) == [], desktop.clicked
    assert RENUMBERED in step_two(outcome) and outcome.records[1]["result"] == "renumbered"


async def test_steps_that_name_no_element_are_not_held_to_the_first_tree():
    desktop = Changing("before_check", FOXTROT)
    outcome = await run(desktop)(plan(
        tree_text(9, "7", "Foxtrot"),
        {"kind": "key", "title": "Press 8", "text": "8", "expect": {"kind": "none"}},
        {"kind": "wait", "title": "Wait", "seconds": 0.1, "expect": {"kind": "none"}},
        {"kind": "click", "title": "Click the window", "at": [10, 10], "expect": {"kind": "none"}},
    ))
    assert outcome.complete, outcome.text
    assert [c[0] for c in desktop.clicked] == [9, None, None]


# ---- a press that lands on an element changed after its confirmation ---------------------------------------
# Windows, Edge, 12-23: a button renamed 0.6-0.8 s after the press before it was clicked by number after its
# confirmation read the old name, and the plan went on. Each element a step pressed is looked at again: before
# the next step, alone, and at the end in the tree the plan reads then anyway.


def whole_reads(desktop) -> int:
    return sum(1 for kind, _ in desktop.log if kind == "read")


async def test_a_press_on_an_element_renamed_as_it_was_pressed_stops_the_plan():
    desktop = Changing("at_click", FOXTROT)
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8"), press(9, "7")))
    assert [c[0] for c in desktop.clicked] == [9, EIGHT], desktop.clicked
    assert "3. Press 7 -> not run: element 10, which step 2 pressed" in outcome.text, outcome.text
    assert "Foxtrot" in outcome.text and "button 8" in outcome.text
    assert "Do not press it again because of this" in outcome.text
    assert not outcome.complete and not outcome.finished


def computes(desktop: Changing, result: str, element: int = 9) -> None:
    """Pressing the element shows a result the plan did not enter, so a check of it may end the task."""
    act = desktop.act

    async def pressed(title, code, *, risky=False, harmless=False, ready=None):
        reply = await act(title, code, risky=risky, ready=ready)
        if f".element({element})." in code:
            desktop.display = result
        return reply

    desktop.act = pressed


async def test_a_last_step_renamed_as_it_was_pressed_does_not_finish_the_task():
    desktop = Changing("at_click", FOXTROT)
    computes(desktop, "56")
    outcome = await run(desktop)(plan(press(EIGHT, "8"), press(9, "7", "56"), done=True, summary="56."))
    assert not outcome.finished and not outcome.complete, outcome.text
    assert "which step 1 pressed" in outcome.text and "Foxtrot" in outcome.text
    assert "The app now:" in outcome.text and "Tree: full" in outcome.text

    # The last step's own element, renamed as it was pressed, its check held on a result it did not enter: seen only
    # in the tree that check read, at the end.
    desktop = Changing("at_click", FOXTROT)
    computes(desktop, "56", EIGHT)
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8", "56"), done=True, summary="56."))
    assert not outcome.finished and not outcome.complete, outcome.text
    assert "`done` was not used." in outcome.text and "which step 2 pressed" in outcome.text
    assert outcome.records[1]["result"] == "pressed changed"


async def test_the_last_step_itself_renamed_is_said_at_the_end():
    desktop = Changing("at_click", FOXTROT)
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert "which step 2 pressed" in outcome.text and "Foxtrot" in outcome.text, outcome.text
    assert not outcome.complete


async def test_a_press_renamed_to_something_risky_is_marked_for_the_user():
    desktop = Changing("at_click", f"{EIGHT} button Pay +¥30")
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8"), press(9, "7")))
    assert getattr(outcome, "pressed_risky", ""), outcome.text
    assert outcome.records[2]["result"] == "pressed changed"
    assert "Pay" not in json.dumps(outcome.records, ensure_ascii=False)  # the screen's words stay out of the log


async def test_an_element_gone_after_its_press_is_not_a_finding():
    desktop = Changing("at_click", None)
    outcome = await run(desktop)(plan(press(EIGHT, "8"), press(9, "7", "7")))
    assert outcome.complete, outcome.text
    # looked at alone after its press, and at the end, where the tree leaves it out; gone is no finding, and the
    # whole tree is not read for it
    assert desktop.looks == [element_read(EIGHT), element_read(EIGHT), element_read(9), element_read(EIGHT)]
    assert whole_reads(desktop) == 2  # before the first step, and step 2's check


async def test_a_state_change_after_the_press_is_not_a_finding():
    desktop = Changing("at_click", f'{EIGHT} button (focused) 8, Value: "x"')
    outcome = await run(desktop)(plan(press(EIGHT, "8"), press(9, "7", "7")))
    assert outcome.complete, outcome.text
    assert desktop.looks == [element_read(EIGHT), element_read(EIGHT), element_read(9)]


async def test_a_rename_the_step_declared_is_not_a_finding():
    pause = {**press(EIGHT, "8"), "expect": {"kind": "tree_text", "text": "Pause"}}
    desktop = Changing("at_click", f"{EIGHT} button Pause")
    outcome = await run(desktop)(plan(pause, press(9, "7", "7")))
    assert outcome.complete, outcome.text
    assert desktop.looks == [element_read(EIGHT), element_read(EIGHT), element_read(9)]

    changes = {**press(EIGHT, "8"), "expect": {"kind": "screen_change"}}
    desktop = Changing("at_click", FOXTROT)
    outcome = await run(desktop)(plan(changes, press(9, "7", "7")))
    assert outcome.complete, outcome.text
    assert desktop.looks == [element_read(EIGHT), element_read(EIGHT), element_read(9)]


async def test_a_rename_with_a_check_on_other_text_is_a_finding():
    desktop = Changing("at_click", FOXTROT)
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8", "78"), press(9, "7")))
    assert "2. Press 8 -> ok" in outcome.text, outcome.text
    assert "3. Press 7 -> not run: element 10, which step 2 pressed" in outcome.text
    assert [c[0] for c in desktop.clicked] == [9, EIGHT] and not outcome.complete


async def test_the_look_after_a_press_is_asked_of_the_bridge():
    # Private mode (or a pause) refuses the look before the next step: not a finding, and nothing breaks; the
    # tree read at the end still shows the rename.
    desktop = Looking("at_click", FOXTROT)
    look = desktop.look

    async def refused_once_pressed(code):
        if code == element_read(EIGHT) and desktop.changed:
            desktop.looked.append(code)
            return "Not run: Private mode shares only Calculator."
        return await look(code)

    desktop.look = refused_once_pressed
    outcome = await run(desktop)(plan(press(EIGHT, "8"), press(9, "7", "7")))
    assert [c[0] for c in desktop.clicked] == [EIGHT, 9]
    # the end tree shows it renamed: it is read alone again, refused again, and the tree's words stand
    assert desktop.looked == [element_read(EIGHT), element_read(EIGHT), element_read(9), element_read(EIGHT)]
    assert not [code for code in desktop.read_codes if ".element(" in code]
    assert whole_reads(desktop) == 2
    assert "which step 1 pressed" in outcome.text and not outcome.complete, outcome.text


async def test_no_look_after_a_step_without_an_element():
    wait = {"kind": "wait", "title": "Wait", "seconds": 1, "expect": {"kind": "none"}}
    escape = {"kind": "key", "title": "Press Escape", "text": "Escape", "expect": {"kind": "none"}}
    desktop = Changing("never", None)
    outcome = await run(desktop)(plan(press(9, "7", "7"), wait, escape))
    assert outcome.complete, outcome.text
    assert desktop.looks == [element_read(9), element_read(9)]  # once, before the step after the press


class CutShort(Changing):
    """Once element 10 changed, a read of the whole tree leaves it out, as a tree cut short does (Windows stops a
    read at about 2000 nodes, 12-23), while a read of it alone still shows it as it is."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.whole = False

    def tree(self) -> str:
        tree = super().tree()
        if not (self.whole and self.changed):
            return tree
        return "\n".join(" | ".join(part for part in line.split(" | ") if not part.strip().startswith(f"{EIGHT} "))
                         for line in tree.splitlines()) + "\n"

    async def read(self, code: str):
        self.whole = ".element(" not in code
        try:
            return await super().read(code)
        finally:
            self.whole = False


async def test_a_pressed_element_the_end_tree_leaves_out_is_read_alone():
    desktop = CutShort("at_click", FOXTROT)
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert f"{EIGHT} button" not in outcome.text.split("The app now:")[1]  # the tree given leaves it out
    assert "which step 2 pressed" in outcome.text and "Foxtrot" in outcome.text, outcome.text
    assert not outcome.complete
    assert desktop.looks == [element_read(9), element_read(9), element_read(EIGHT), element_read(EIGHT)]


async def test_a_pressed_element_neither_read_shows_is_no_finding():
    desktop = CutShort("at_click", None)
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert outcome.complete, outcome.text
    # one read of it alone at the end, and no more: the whole tree is not read again for it
    assert desktop.looks == [element_read(9), element_read(9), element_read(EIGHT), element_read(EIGHT)]
    assert whole_reads(desktop) == 3  # before the first step, step 1's check, and the report's


async def test_a_press_that_may_have_landed_on_something_risky_pauses_the_task_with_the_reason():
    """The agent asks the run's Authorizer to pause, through the arbiter and its "paused" event; Resume lets it go."""
    from types import SimpleNamespace

    from openskydive_bridge.arbiter import Arbiter, resume_button
    from openskydive_bridge.authorizer import Authorizer
    from openskydive_bridge.confirmation import Confirmations
    from openskydive_bridge.gate import Gate
    from openskydive_bridge.jiuwen_agent import JiuwenAgent
    from openskydive_bridge.run import Run
    from openskydive_bridge.scope import EveryApp

    events, changes = [], []
    confirmations = Confirmations()
    task_run = Run("t1", events.append)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(task_run.say, on_change=lambda event, by: changes.append((event, by)))
    authorize = Authorizer(task_run, Gate("act", EveryApp()), confirmations, arbiter, on_refused=lambda t, c: None)
    agent = JiuwenAgent({})
    agent._authorize = authorize

    agent._record_plan(Outcome("…", complete=True, records=[]))  # nothing found: nothing paused
    assert arbiter.free and events == []

    desktop = Changing("at_click", f"{EIGHT} button Pay +¥30")
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8"), press(9, "7")))
    agent._record_plan(outcome)
    assert not arbiter.free and changes == [("paused", "run_plan")]
    [paused] = [e for e in events if e.type == "paused"]
    assert paused.fields["resumable"] is True
    assert "Pay +¥30" in paused.fields["reason"] and "not asked" in paused.fields["reason"]
    assert says(paused.fields)["reason"] == {"code": "paused.clickedUnasked", "values": {"text": "'button Pay +¥30'"}}
    assert arbiter.signal(resume_button()) and arbiter.free

    stand_in = JiuwenAgent({})
    stand_in._authorize = SimpleNamespace()
    stand_in._record_plan(outcome)  # an authorize without the part: nothing to pause, nothing breaks


async def test_with_no_answer_to_the_look_before_the_next_step_the_end_still_finds_the_press():
    desktop = Changing("at_click", FOXTROT)
    read, asked = desktop.read, []

    async def unanswered(code):
        if code == element_read(EIGHT):
            asked.append(code)
            if len(asked) == 2:  # the confirmation before the press is answered; the look before step 3 is not
                raise TimeoutError
        return await read(code)

    desktop.read = unanswered
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8"), press(9, "7")))
    # step 1's element confirmed and looked at again, step 2's confirmed (its look not answered), step 3's confirmed,
    # and step 2's, which the end tree shows renamed, read alone once more
    assert desktop.looks == [element_read(9), element_read(9), element_read(EIGHT), element_read(9), element_read(EIGHT)]
    assert asked == [element_read(EIGHT), element_read(EIGHT), element_read(EIGHT)]
    assert [c[0] for c in desktop.clicked] == [9, EIGHT, 9]  # so step 3 ran
    assert "which step 2 pressed" in outcome.text and "Foxtrot" in outcome.text, outcome.text
    assert not outcome.complete and not outcome.finished


async def test_a_rename_to_something_risky_is_a_finding_though_the_step_expected_a_change():
    # "The app changes" says nothing of what the element becomes: a Next that turned into Delete as it was pressed.
    changes = {**press(EIGHT, "8"), "expect": {"kind": "screen_change"}}
    desktop = Changing("at_click", f"{EIGHT} button Delete all")
    outcome = await run(desktop)(plan(changes, press(9, "7", "7")))
    assert "2. Press 7 -> not run: element 10, which step 1 pressed" in outcome.text, outcome.text
    assert outcome.pressed_risky == "button Delete all" and not outcome.complete
    assert [c[0] for c in desktop.clicked] == [EIGHT]

    named = {**press(EIGHT, "8"), "expect": {"kind": "tree_text", "text": "Delete all"}}  # the step named it
    desktop = Changing("at_click", f"{EIGHT} button Delete all")
    outcome = await run(desktop)(plan(named, press(9, "7", "7")))
    assert outcome.complete and not outcome.pressed_risky, outcome.text


async def test_numbers_of_an_earlier_driver_session_are_not_looked_at_again():
    """After a reset of the driver a number may name another element: that is not the pressed one renamed."""
    wait = {"kind": "wait", "title": "Wait", "seconds": 0.1, "expect": {"kind": "none"}}  # no number left in the plan
    for rest in (press(9, "7", "7"), wait):
        desktop, watch = Changing("never", f"{EIGHT} button Delete all"), Watch()
        act = desktop.act

        async def acted(title, code, *, risky=False, harmless=False, ready=None, act=act, desktop=desktop, watch=watch):
            reply = await act(title, code, risky=risky, ready=ready)
            if f".element({EIGHT})." in code:
                watch.current, desktop.changed = False, True  # the driver starts anew: 10 is another button now
            return reply

        desktop.act = acted
        outcome = await PlanRun(desktop, watch=watch, sleep=instant)(plan(press(EIGHT, "8"), rest))
        assert "which step" not in outcome.text and not outcome.pressed_risky, outcome.text
        assert desktop.looks == [element_read(EIGHT)]  # the confirmation before the press, and no read after it
        assert outcome.complete is (rest is wait), outcome.text


async def test_a_look_after_a_press_that_the_driver_does_not_answer_is_no_finding_and_stops_nothing():
    desktop = Changing("never", None)
    read, asked = desktop.read, []

    async def slow(code):
        if code == element_read(EIGHT):
            asked.append(code)
            if len(asked) > 1:  # the confirmation before the press is answered; the look after it is not
                raise TimeoutError
        return await read(code)

    desktop.read = slow
    outcome = await run(desktop)(plan(press(EIGHT, "8"), press(9, "7", "7")))
    assert outcome.complete and [c[0] for c in desktop.clicked] == [EIGHT, 9], outcome.text


async def test_a_press_whose_answer_never_came_is_looked_at_too():
    """The driver did not answer the press: it may have run, and on the element renamed as it did."""
    desktop = Changing("at_click", FOXTROT)
    act = desktop.act

    async def unanswered(title, code, *, risky=False, harmless=False, ready=None):
        await act(title, code, risky=risky, ready=ready)
        if f".element({EIGHT})." in code:
            raise TimeoutError
        return Reply(True, "")

    desktop.act = unanswered
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(EIGHT, "8"), press(9, "7")))
    assert "2. Press 8 -> failed: the driver did not answer in time" in outcome.text
    assert "which step 2 pressed" in outcome.text and "Foxtrot" in outcome.text, outcome.text


async def test_a_failed_check_stays_a_failed_check_when_its_press_is_found_changed():
    """The step's check failed and its element was renamed as it was pressed: both are said, and the record keeps
    the failed check, which the next plan's guard against repeating that input goes by (PlanState.ran)."""
    from openskydive_bridge.plan_runner import PlanState

    desktop, state = Changing("at_click", FOXTROT), PlanState()
    quick = {"tree_text": 0.05, "screen_change": 0.05, "none": 0}
    outcome = await PlanRun(desktop, sleep=instant, timeouts=quick, state=state)(
        plan(press(9, "7", "7"), press(EIGHT, "8", "no such text")))
    assert "2. Press 8 -> ran, but the check failed" in outcome.text and "which step 2 pressed" in outcome.text
    assert outcome.records[-1]["result"] == "check failed" and not outcome.complete
    state.ran(outcome)
    assert state.invalid and "The action ran. Check what changed" in outcome.text


@pytest.mark.parametrize("to", [FOXTROT, f"{EIGHT} button Delete all"])
async def test_a_press_found_unchanged_before_the_next_step_is_not_held_to_a_change_a_later_step_made(to):
    """Step 1 pressed element 10 and the look before step 2 found it as confirmed; step 2's own press then renamed it,
    as an "Inbox (3)" tab becomes "Inbox" after "Mark all read". The end is no place to say step 1's press landed on
    the new name: it was seen unchanged after that press."""
    desktop = Changing("never", to)
    act = desktop.act

    async def acted(title, code, *, risky=False, harmless=False, ready=None):
        reply = await act(title, code, risky=risky, ready=ready)
        if ".element(9)." in code:
            desktop.changed, desktop.display = True, "56"
        return reply

    desktop.act = acted
    outcome = await run(desktop)(plan(press(EIGHT, "8"), press(9, "7", "56"), done=True, summary="56."))
    assert outcome.finished and outcome.complete, outcome.text
    assert "which step 1 pressed" not in outcome.text and not outcome.pressed_risky
    assert [record["result"] for record in outcome.records] == ["ok", "ok"]
    # step 1's element confirmed and looked at again before step 2, step 2's confirmed; nothing read alone at the end
    assert desktop.looks == [element_read(EIGHT), element_read(EIGHT), element_read(9)]


class TwoRenamed(Changing):
    """Element 9 too is renamed, to ``nine``, as it is pressed."""

    def __init__(self, *args, nine: str, **kwargs):
        super().__init__(*args, **kwargs)
        self.nine, self.nine_changed = nine, False

    def tree(self) -> str:
        tree = super().tree()
        return tree.replace("9 button 7 ", f"9 {self.nine} ") if self.nine_changed else tree

    async def act(self, title: str, code: str, *, risky: bool = False, harmless: bool = False, ready=None):
        reply = await super().act(title, code, risky=risky, ready=ready)
        if ".element(9)." in code:
            self.nine_changed = True
        return reply


async def test_every_press_found_changed_at_the_end_is_weighed_for_something_hard_to_take_back():
    """Two presses changed by the end, the first to an ordinary name and the second to one hard to take back: the
    second still marks the task for the user, though the report names the first."""
    desktop = TwoRenamed("at_click", FOXTROT, nine="button Delete all")
    read, asked = desktop.read, []

    async def unanswered(code):
        if code == element_read(EIGHT):
            asked.append(code)
            if len(asked) == 2:  # the look before step 2 is not answered: step 1's press is left for the end
                raise TimeoutError
        return await read(code)

    desktop.read = unanswered
    outcome = await run(desktop)(plan(press(EIGHT, "8"), press(9, "7")))
    assert "which step 1 pressed" in outcome.text and not outcome.complete, outcome.text
    assert outcome.pressed_risky == "button Delete all"
    assert [record["result"] for record in outcome.records] == ["pressed changed", "pressed changed"]


PAID = 50
ROWS = ("\t\t40 table\n\t\t\tRecords: Rows [row] | Price [text (clickable), Width: 5] | Send\n"
        f"\t\t\t\t49 Bob |   {PAID} Paid | 51 cell Now\n")


class Cells(Changing):
    """A table whose row gets one more cell once element 50 is pressed: the whole tree then writes the same cell with
    no role it can take from its column (tree_lines.Columns.cells), while a read of it alone still names its role."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.extra = ROWS

    async def act(self, title: str, code: str, *, risky: bool = False, harmless: bool = False, ready=None):
        reply = await super().act(title, code, risky=risky, ready=ready)
        if f".element({PAID})." in code:
            self.extra = ROWS.replace("51 cell Now", "51 cell Now | 52 cell Sent")
        return reply

    async def read(self, code: str):
        if code == element_read(PAID):
            self.looks.append(code)
            return Reply(True, f"Element {PAID}:\nTree: full\n{PAID} text Paid\n")
        return await super().read(code)


async def test_a_pressed_cell_the_end_tree_writes_without_its_role_is_read_alone_before_it_is_a_finding():
    desktop = Cells("never", None)
    outcome = await run(desktop)(plan(press(9, "7", "7"), press(PAID, "Paid")))
    assert "which step 2 pressed" not in outcome.text and outcome.complete, outcome.text
    # step 1's element confirmed and looked at again, step 2's confirmed, and at the end once more, alone
    assert desktop.looks == [element_read(9), element_read(9), element_read(PAID), element_read(PAID)]


async def test_a_plan_whose_own_time_ran_out_at_a_press_gives_the_tree_it_has():
    """The plan's time ran out while the driver had not answered a press: nothing more can be read, and the report
    gives the tree read before it rather than none."""
    desktop = Changing("never", None)
    act = desktop.act

    async def hang(title, code, *, risky=False, harmless=False, ready=None):
        if f".element({EIGHT})." in code:
            if ready is not None:
                await ready()
            await asyncio.Event().wait()
        return await act(title, code, risky=risky, ready=ready)

    desktop.act = hang
    outcome = await PlanRun(desktop, sleep=instant, budget=0.3)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert "ran out of its time" in outcome.text, outcome.text
    assert "The app now:" in outcome.text and "could not be read again" not in outcome.text
