"""run_plan confirms what a step's element shows right before it acts on it.

On a private Linux desktop (12-22) another button turned into "Pay +¥30" about 600 ms after the previous
step's check had read the tree; the next step clicked it by number, unasked, judged on the label of that
read, and the plan reported done. These stand-in desktops change the app after the last read the plan
made and before the step, and check that no step acts on an element whose label it has not seen as it is.
"""

import re

from openskydive_bridge.plan_runner import RENUMBERED, PlanRun, Reply

from .driver_delivery import element_reply
from .test_plan_runner import Calculator, Watch, instant, plan, press

APP = 'computer.app("Calculator")'
EIGHT = 10  # "button 8" in the Calculator fixture


def element_read(number: int) -> str:
    return f"{APP}.element({number}).read()"


class Changing(Calculator):
    """The Calculator, whose element 10 changes once ``when`` says so; element reads answered as the driver does.

    ``when``: "after_check" (the check's read after the first step is answered as the app was, and the app
    changes right after it), "while_asked" (while a step passed on as risky is asked about), or "never".
    ``to``: the new words of element 10, or None to remove it. ``no``: titles the user answers no, when asked.
    ``unreadable``: once changed, neither the element nor the app can be read.
    """

    def __init__(self, when: str, to: str | None, *, no: set[str] | None = None, unreadable: bool = False):
        super().__init__()
        self.when, self.to, self.no, self.unreadable = when, to, no or set(), unreadable
        self.changed = False
        self.acts = 0
        self.clicked: list[tuple[int, str | None, bool]] = []  # (element, its words when clicked, asked)

    def tree(self) -> str:
        tree = super().tree()
        if not self.changed:
            return tree
        if self.to is None:
            return tree.replace(f"| {EIGHT} button 8 ", "")
        return tree.replace(f"{EIGHT} button 8 ", f"{self.to} ")

    def words(self, number: int) -> str | None:
        found = element_reply(self.tree(), number)
        return None if found is None else found.splitlines()[2].split(" ", 1)[1]

    async def act(self, title: str, code: str, *, risky: bool = False, ready=None):
        self.acts += 1
        self.log.append(("act", code))
        self.risky.append(risky)
        if risky and self.when == "while_asked":
            self.changed = True
        if risky and title in self.no:
            return "Not run: the user said no."
        if ready is not None:  # as ToolkitDesktop: the bridge's yes, then ``ready``, then the step
            await ready()
        number = int(re.search(r"\.element\((\d+)\)", code).group(1))
        if number == EIGHT and self.to is None and self.changed:
            return Reply(False, "ComputerUseError: element_unavailable")
        self.clicked.append((number, self.words(number), risky))
        if number == 9:
            self.display = "7"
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
    assert desktop.looks == [element_read(9), element_read(EIGHT)]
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
    assert desktop.looked[:2] == [element_read(9), element_read(EIGHT)]
    assert element_read(EIGHT) in desktop.looked[2:]  # the read after the yes too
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

    async def gate_asks(title, code, *, risky=False, ready=None):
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
    assert outcome.complete and desktop.looks == [element_read(9), element_read(EIGHT)]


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
    assert desktop.looks == [element_read(n) for n in (40, 30, 42, 66)]  # one element read per step
    assert all("target_ms" in record for record in outcome.records)
    assert outcome.finished and outcome.summary == "5 + 6 = 11."


async def test_a_done_plan_whose_elements_are_confirmed_does_not_end_on_its_own_input():
    from .test_plan_runner import Gnome, key

    desktop = Gnome()
    outcome = await run(desktop)(plan(key(36, "1"), key(38, "2"), key(66, "=", "12"), done=True))
    assert desktop.looks == [element_read(n) for n in (36, 38, 66)]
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
