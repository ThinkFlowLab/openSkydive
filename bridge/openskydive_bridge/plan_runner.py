"""Carries out one ``run_plan`` call: each step asked about, run through the driver and checked, in order.

The desktop it is given does two things, both through the one driver connection:

* ``act(title, code)``: asks the bridge (the same ``authorize`` every ``computer_use`` call goes
  through: the gate, Private mode, pause, your hands on the mouse, Esc) and, once allowed, runs
  the code as a ``computer_use`` call the overlay shows as a step;
* ``read(code)``: asks the bridge too, then reads without a step on the overlay.

Each answers with a ``Reply`` or, when the bridge says no, the note the model is told.

Before the first step the app is read once, and its windows on screen are listed once. Nothing
runs when that shows for certain that its window is not on screen (minimized, on another desktop
space) or that one of its dialogs blocks it; a read that fails hands the plan back; a state the
driver's text does not show (other platforms, Private mode, a format not recognised) is unknown and
the plan runs. Element numbers are checked against that tree.

A risky step (marked so, a risky key chord, typing into a password field) is passed on as risky,
so the bridge asks the user first. The plan stops at the first step that is refused (a "no"
included), fails or does not pass its check. A step's element is read just before it and must be the one
the last read showed and the one read when the plan started (same role and name). Every later read is compared
with the last one actually read: a dialog that came to block the window, or the current window changing,
stops the plan even when the check held, unless the step expected ``screen_change``; the read that ends the
plan says so too. Steps with no check read nothing, so a dialog after them is seen at the next read.

The check of a step that enters input often only repeats that input, in words the app does not use. For such a step
before the last one, what the app shows where the input went decides (``plan_steps.input_arrived``): the plan goes on
at once when it is all there, unless a step left in it may do harm, or the
next one presses again the sign that the input ended in and its result shows already; it stops when the field holds something else. Where it may not go on
after typing, it stops as soon as the typed text is all there and the app stands still (``shows_all_typed``). A
window without a text field may show input so that nobody can tell whether it took all of it: then only more characters
may follow, never Return or a button, and the task does not end with the plan. A check that says more than the input
stays a check, and so does every check of Return, Escape and the last step. Of a button, only a wrong guess of how
the app shows the input on the way is passed over (``plan_steps.guessed_wrong``), when the last step checks the result.

A step's element is read alone just before it acts on it, and it does not run if that is no longer
the element last read. A press can still land a moment later, on the element changed meanwhile
(Windows, 12-23). So an element a step pressed is looked at again: read alone before the next step,
and at the end in the tree the plan has then (read alone if that tree leaves it out, as a tree cut
short does). Another role or name there, which the step did not say it would become (its check a
``tree_text`` the element now shows, or a ``screen_change`` and the new name not hard to take
back), stops the plan, says so, and the task does not end as done; when the new name is hard to
take back, the agent pauses the task for the user (``Outcome.pressed_risky``). An element gone or
not read is no finding, and after a reset of the driver, when numbers are new, none is looked at.

It runs on the bridge's event loop, so a stop (the run's task cancelled) ends it at whatever it
awaits: a step already sent to the driver finishes there, no later step is sent.

Two things the user does while it runs are seen at the next step boundary (``Watch``):

* a new instruction for the task (steer): the plan was written for the old one, so no further
  step runs; the result says how far it got, with the app's tree, and the model reads the new
  instruction with it;
* a pause (or your hands on the mouse) since the plan last looked: what the plan was written on may
  be out of date, so the app is read again; a window that became unusable, or a tree that is not
  the one last read, hands the plan back. A step held while it was being asked about (``HELD``)
  is not run until that check passes.
"""

import asyncio
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field, replace
from typing import Awaitable, Callable, Protocol

from .after_pause import aims_of_plan, covers, same_window, whole_window
from .app_selector import Selector, ambiguity_note, ambiguous, candidates, candidates_code
from .authorizer import NOT_RUN
from . import driver_options
from .chords import unreadable_chord
from .element_labels import NOT_READ, own_words, same_element as _same, tree_labels
from .error_kind import error_kind
from .gate import risky_element, risky_words
from .id_ledger import UNREAD, WINDOW_FOR_STEP
from .pixel_check import KIND as REGION_CHANGE
from .pixel_check import READ_TIMEOUT as REGION_READ_TIMEOUT
from .pixel_check import TIMEOUT as REGION_TIMEOUT
from .pixel_check import CHANGED, UNCHANGED, UNKNOWN, NoPicture, Verdict, logged, picture, region_verdict, told
from .restart import LIST_APPS, restarted
from .plan_steps import (
    check_is_input,
    clicked_field,
    is_secret_field,
    why_not_into,
    InvalidStep,
    app_name,
    breaks_a_line,
    goes_to_focus,
    count_shown,
    has_toggle_role,
    is_toggle,
    deletes,
    focus_may_be_secret,
    moves_the_focus,
    presses_the_focus,
    result_of_entry,
    selects_all,
    shows_all_typed,
    checks_only_typed,
    presses_again,
    went_to_field,
    Plan,
    Step,
    none_on_screen,
    Arrival,
    begins_entry,
    focus_shows,
    guessed_wrong,
    input_arrived,
    is_entry,
    may_do_harm,
    numbered,
    other_window,
    element_label,
    element_read_code,
    on_screen_code,
    seen_instead,
    read_code,
    read_plan,
    step_code,
    surprise,
    unusable,
    window_state,
    without_focus,
    without_own_number,
)
from .read_ahead import aside
from .tree_changes import changed_lines
from .typed_password import PASSWORD_NOT_WHOLE, PASSWORD_UNCERTAIN

from .window_frames import FrameSource

log = logging.getLogger(__name__)

# How long a check may take to hold, by kind; the tree is read again every POLL seconds until then.
TIMEOUTS = {"tree_text": 2.5, "screen_change": 2.0, REGION_CHANGE: REGION_TIMEOUT, "none": 0.0}
# How long one plan may take, waiting for the user's answers and pauses included. It ends itself
# within this, with its result, before the framework's hard limit for a tool (3600 s) would cut it off
# with none.
PLAN_BUDGET = 3300.0
POLL = 0.15
# How long the driver waits after a click before its picture. A click with no picture that is not quick (PlanRun._quick)
# is waited for here as long, and after a quick one the report waits it.
CLICK_SETTLE = 0.5
# How long a text field must hold the same other text before the plan stops. One that holds the first part of the typed
# text may still be filling: it has the whole time of the check.
FIELD_SETTLE = 0.5
# The same for a typing step whose text is all there while its check's is not (``shows_all_typed``): how long the whole
# app must stand still before the plan stops waiting for that check. Said in the step's record, for the run log.
ARRIVED_OTHER_CHECK = "arrived_other_check"
# After a yes that took longer than this (a question was open), a step's element is read again before it runs.
RECHECK_AFTER = 0.2
SHOWN_TREE = 8000  # characters of the tree given back with a plan that did not finish
TREE_CUT = "... (cut; for the rest read the whole tree: "


@dataclass(frozen=True)
class Reply:
    ok: bool
    text: str


class Held:
    """``act``'s answer when the run was paused while the step was being asked about: it did not run."""


HELD = Held()


class Desktop(Protocol):
    # Optional, off without it: ``quick_clicks``, what a click says so that the driver does less after it
    # (driver_options.plan_quick_clicks; PlanRun._unseen and _quick say which clicks).
    # risky: the step is hard to take back, so the bridge asks the user first (when confirmations are on).
    # harmless: the model said that it is not (passed only then).
    # quick marks a plan-generated click or final checked window key.
    async def act(self, title: str, code: str, *, risky: bool = False, harmless: bool = False,
                  ready: Callable[[], Awaitable[None]] | None = None, quick: bool = False) -> Reply | str | Held:
        """Ask the bridge, then (only on a yes, not paused or steered meanwhile) await ``ready`` and run it."""
        ...

    async def read(self, code: str) -> Reply | str: ...

    # Optional: ``asks(title, code)``, whether the bridge would open a question about this step, a command line in its
    # app included. Without it nobody can say, and a check is always to the letter.

    # Optional: a look of run_plan's own (a step's element just before it), asked only of the run's pause and
    # the gate's scope, so one between a step's yes and its end leaves that step's accounting alone.
    # A desktop without it is read with ``read``.


class Watch(Protocol):
    def steered(self) -> bool:
        """Whether the user gave the task a new instruction the model has not read yet."""
        ...

    def holds(self) -> int:
        """How many times the run has been paused so far."""
        ...

    def ids_current(self, app: Selector) -> bool:
        """Whether the model wrote this plan on a read of its app made in the driver session now: a reset of the
        driver's worker (a stop, a call cut by a pause or at its limit) numbers the elements anew at the next read."""
        ...

    def unseen_since_pause(self, app: Selector) -> str | None:
        """None when the model wrote this plan on a read of its app made since the run was last paused; else the tree it wrote
        it on, "" when there is none to compare with (id_ledger.IdLedger.unseen)."""
        ...


class Unwatched:
    def steered(self) -> bool:
        return False

    def holds(self) -> int:
        return 0

    def ids_current(self, app: Selector) -> bool:
        return True

    def unseen_since_pause(self, app: Selector) -> str | None:
        return None


STEERED = "not run: the user gave a new instruction, which this plan was not written for"
# A4 on this path: after a pause the window looked the same, and a plan went on pressing element numbers that the
# driver had given to other elements since its worker was reset.
RENUMBERED = ("not run: the driver's worker was reset (a pause or a stop), and it numbers the elements anew, so this "
              "plan's element numbers now name other elements. Plan again from the app's tree below and its numbers")
PAUSED_SINCE = ("not run: the user paused the task after you last read the app, and it is not as it was then, or that cannot be "
                "told. Decide from the app as it is now")
UNTOLD = ("not run: the run was paused after a step that was not checked, so whether the user changed the app since cannot be "
          "told, and the steps left name its elements by number. Decide from the app as it is now")
NEW_NUMBERS = "the driver's worker was reset, so its elements may have new numbers; no other difference was found"

# Why a plan or a step of it was refused, as a kind with none of the message's words (element labels,
# app names): for the run log. The first pattern that matches gives the kind.
_REFUSALS = (
    ("arguments", r"the arguments must"),
    ("app", r"app must be the selector"),
    ("ambiguous_app", r"more than one running app answers to"),
    ("steps", r"steps must be a list"),
    ("element_label", r"is .* in the tree, not "),
    ("digit", r"its element is the key "),
    ("element_missing", r"is not in the app's tree now"),
    ("label_missing", r"give `label` with `element`"),
    ("focus_unchecked", r"into whatever has the focus"),
    ("checkbox", r"flips it each time"),
    ("blocked", r"Answer or close it"),
    ("not_on_screen", r"is on screen: it is minimized"),
    ("restarted", r"quit or restarted since it was last read"),
    ("read_failed", r"^could not read"),
    ("steered", r"^not run: the user gave a new instruction"),
    ("step_fields", r"unknown fields|must be|needs|takes no|goes to an element"),
)


def refusal_kind(message: str) -> str:
    for kind, pattern in _REFUSALS:
        if re.search(pattern, message):
            return kind
    return "other"


@dataclass
class Outcome:
    """What one plan did: the text for the model, whether the task is finished, and a record per step."""

    text: str
    finished: bool = False
    summary: str = ""
    complete: bool = False  # every step ran and its check held
    records: list[dict] = field(default_factory=list)
    before: dict = field(default_factory=dict)  # the checks before the first step: what they found, how long
    refused: str = ""  # why the plan was not run at all, as a kind (refusal_kind), for the run log
    cut: str = ""  # why a later step was invalid, its steps from there not run, as a kind
    app: object = None  # the plan's app, as it named it: its report's tree is a read of it (id_ledger)
    tree: str = ""  # that tree alone, and how often the run had been held when it was read
    holds: int = 0
    # What an element a step pressed shows now, when it is no longer the one checked before the press and its words
    # name something hard to take back: the user was not asked about that press, so the agent pauses the task.
    pressed_risky: str = ""


# The driver's receipt for text it sent to a window without a text field, when none of the window's texts changed
# (scripts/computer-use-patches/0032).
TEXT_NOT_SHOWN = re.compile(r"^Action \[dispatched\]: [^\n]*?/ insert\. Dispatched the characters, but the window "
                            r"may not have taken them\. No text in the window changed\.", re.M)
# Its receipt for text that went to a window without a text field, whose app interprets it itself
# (scripts/computer-use-patches/0033).
TEXT_INTERPRETED = re.compile(r"^Action \[dispatched\]: [^\n]*?/ insert\. The original window's input queue accepted "
                              r"the characters\.", re.M)
# What it says when the field a text went to looks the same afterwards, or cannot be read
# (scripts/computer-use-patches/0092). A field may refuse characters or answer late, so this is told, not a failure.
TEXT_UNCERTAIN = re.compile(r"^Action \[dispatched\]: [^\n]*?/ insert\. [^\n]*?(No change was seen in the field|"
                            r"Whether the field took the text cannot be told)\b", re.M)
PASSWORD_LOOK = ("whether the password field took every character cannot be told. Look at the field before you sign in, and "
                 "do not type the password again because of this alone")
# A page that was loaded behind another window has never been drawn, and a browser drops the keys sent to it until it is.
# It takes a click all the same. A page that was drawn once and covered later takes its keys.
PASSWORD_BEHIND = ("That window may have dropped the password, as one that has not been on the screen yet can do. Do not submit it "
                   "and do not type the password again now. End here: ask the user to bring that window to the front and to "
                   "look at the password field, then to tell you to go on.")


def behind_note(behind: str, result: str) -> str:
    """What the model is told of a window that stayed behind (``Authorizer.not_in_front``), and more when ``result`` says
    that a password went to a field that does not show whether it arrived."""
    return f"{behind} {PASSWORD_BEHIND}" if "hether the password field took every character cannot be told" in result else behind


# A step that nothing looked at after it: its input went out, and whether it did anything is not known. Not "ok",
# which a model reads as done (a field was called filled in that had stayed empty).
NOT_VERIFIED = "sent, not verified"


class _Stop(Exception):
    """The plan ends here; the message says why."""


class _Told(_Stop):
    """A check's own words for how the step went (region_change: unchanged, cannot tell), passed on as they are."""


class PlanRun:
    def __init__(
        self,
        desktop: Desktop,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timeouts: dict[str, float] | None = None,
        watch: Watch | None = None,
        budget: float = PLAN_BUDGET,
        frames: FrameSource | None = None,
        state: "PlanState | None" = None,
    ):
        self._desktop = desktop
        self._state = state or PlanState()
        self._deadline = clock() + budget
        self._budget = budget
        self._frames = frames  # pictures of the window, for region_change
        self._watch = watch or Unwatched()
        self._holds = self._watch.holds()  # the holds the tree last read has seen
        self._clock = clock
        self._sleep = sleep
        self._timeouts = timeouts or TIMEOUTS
        self._tree: str | None = None  # the app's tree as last read, the base a screen_change is seen against
        # The tree read when the plan started, before its first step: no later read replaces it. Every element step
        # is confirmed against it too, as the step's label was checked against it (plan_steps._check_element).
        self._first: str | None = None
        self._fresh = False  # whether that tree was read after the last step
        self._quick_at: float | None = None  # when the last step run came back, if that was a quick click (_quick)
        self._before: dict = {}
        self._dialog: str | None = None  # a dialog a screen_change step opened: focus steps go to it
        self._focus_tree: str | None = None  # the tree as last read, but for a look that only checks the window
        self._since: list[Step] = []  # the steps run since that read
        self._since_look: list[Step] = []  # the steps run since the tree in self._tree was read, by a look or not
        self._unread: list[Step] = []  # the steps before the last one that ran since the tree in self._tree was read
        self._only_the_check = False  # all that a step typed is there, and its check's text is not
        self._screen_changed = False  # a screen_change check held in this plan
        self._input_only = False  # the last step's tree_text check found only what this plan entered
        self._other_words = False  # a step went on though its check's own text did not show (_arrived)
        self._unproven = False  # what a step did is not known: the model decides at the end, not the last check
        self._other_signs = False  # an app showed another sign than the typed one: only the result can prove it right
        self._was_shown: dict[int, set[str]] = {}  # what each element with the focus showed after this plan's steps
        self._entry_first = ""  # the tree from before the entry the last step belongs to
        self._done = False  # the plan asks to end the task: only then is the last check compared with its input
        self._ran: list[Step] = []  # the steps of this plan run so far
        self._rest: tuple[Step, ...] = ()  # the step about to run and the ones after it
        self._named = ""  # an app id's app, as its tree's header names it: said in questions and the report
        self._shown = ""  # dry run or guide: the steps are shown to the user, one by one, and none runs
        self._gone = False  # the app quit or restarted: it is not read again (a read by name would open it)
        # Each step that acted on an element by number and ran: (its number in the plan, the element, the element's
        # words as confirmed just before it, the step, its record). Looked at again later (_pressed_still, _report).
        self._pressed: list[tuple[int, int, list[str], Step, dict]] = []
        self._reported, self._reported_holds = "", 0  # the tree of the report, and the holds it was read under
        self._found = False  # such an element was found changed: the plan is not complete
        self._pressed_risky = ""  # what it shows now, when that names something hard to take back
        self._end: tuple[str | None, str | None] | None = None  # the tree the end looked in, and what it found

    async def __call__(self, arguments: object) -> Outcome:
        outcome = await self._run(arguments)
        outcome.tree, outcome.holds = self._reported, self._reported_holds
        return outcome

    async def _run(self, arguments: object) -> Outcome:
        try:
            plan = await self._plan(arguments)
            if isinstance(plan, Outcome):
                return plan
        except InvalidStep as error:
            return Outcome(f"Not run: {error}. Nothing was done.", before=self._before,
                           refused=refusal_kind(str(error)))
        except _Stop as stop:
            return Outcome(f"Not run: {stop}. Nothing was done.", before=self._before,
                           refused=refusal_kind(str(stop)))
        self._done, self._unproven = plan.done, plan.unchecked
        # A previous plan may already have run its valid prefix. Never run
        # another prefix on a malformed retry, even if the labels still match.
        if self._state.invalid and plan.cut:
            return Outcome(f"Not run: {plan.cut}. Nothing was done this time.", before=self._before,
                           refused=refusal_kind(plan.cut))
        first = plan.steps[0]
        if await aside(self._state.repeats, plan.app, first, self._tree):
            note = (f"Not run: element {first.element} was already clicked and changed the app. "
                    "Only the check failed. If the input is visible below, continue with the next "
                    "missing input. Do not start over.")
            return Outcome(await self._report(plan.app, [], note), app=plan.app, before=self._before,
                           refused="repeated_click")
        self._state.failed_click = None
        records: list[dict] = []
        lines: list[str] = []
        end, stopped = "", False
        for number, step in enumerate(plan.steps, 1):
            self._rest = plan.steps[number - 1:]
            try:
                lines.append(f"{number}. {step.title} -> " + await self._step(plan.app, step, records, number))
            except _Stop as stop:
                lines.append(f"{number}. {step.title} -> {stop}")
                end = f"Steps after {number} were not run." if number < len(plan.steps) else ""
                if str(stop) == STEERED:
                    end = (f"The user changed the instruction: {number - 1} of {len(plan.steps)} steps ran, "
                           "the rest were not. Read the new instruction and decide from the app as it is now.")
                stopped = True
                break
        if self._shown and not stopped:
            outcome = Outcome("\n".join([*lines, f"{self._shown} Each step above was shown in turn; none ran, "
                                          "so no check was made. Finish with a one-line summary."]), records=records)
        elif stopped:
            outcome = Outcome(await self._report(plan.app, lines, end or plan.cut), records=records)
        else:
            outcome = await self._ran_all(plan, lines, records)
        outcome.before = self._before
        outcome.cut = refusal_kind(plan.cut) if plan.cut else ""
        outcome.app = plan.app
        outcome.pressed_risky = self._pressed_risky
        return outcome

    async def _plan(self, arguments: object) -> Plan | Outcome:
        plan = read_plan(arguments, None)
        current = getattr(self._watch, "ids_current", None)
        stale = current is not None and any(numbered(s) for s in plan.steps) and not current(plan.app)
        session = getattr(self._watch, "session", None)
        # One read before any step: the window's state, and the tree element numbers are checked against.
        started = self._clock()
        self._tree = self._first = await self._read(plan.app)
        self._fresh = True
        if isinstance(plan.app, int):
            # The user asked about a step sees which app it goes to: a number names none (review 5).
            self._named = app_name(self._tree) or f"app {plan.app}"
        self._before["tree_ms"] = round((self._clock() - started) * 1000, 1)
        state = await aside(window_state, self._tree)
        if state.target is None:
            # Only the size: a tree holds what the user has on screen.
            log.info("run_plan: the window state is not in a form recognised (tree of %d characters)", len(self._tree))
        self._before["window"] = "unknown" if state.target is None else "blocked" if state.blocked_by else "ok"
        why = unusable(state)
        if why is not None:
            raise _Stop(f"{plan.app}'s window {why}. Answer or close it with computer_use first")
        self._before["on_screen"] = await self._on_screen(plan.app)
        if self._before["on_screen"] == "no":
            raise _Stop(
                f"no window of {plan.app} is on screen: it is minimized, hidden or on another desktop space, "
                "where the app's tree and background input are not to be trusted. Bringing it back changes what "
                "the user has in front; do that with computer_use if the task needs it")
        # A reset before this read already invalidated the plan. Return the new numbers even if the
        # old ones no longer exist. A reset during the read still needs the checks in _boundary.
        if (stale and session is not None and session == self._watch.session
                and self._watch.holds() == self._holds and not self._watch.steered()):
            first = plan.steps[0]
            text = await self._report(plan.app, [f"1. {first.title} -> {RENUMBERED}"], "Nothing was done.")
            record = {"kind": first.kind, "expect": first.expect.kind, "result": "renumbered"}
            return Outcome(text, app=plan.app, before=self._before, records=[record])
        changed = await self._changed_in_pause(plan)
        return changed if changed is not None else await aside(read_plan, arguments, self._tree)

    async def _changed_in_pause(self, plan: Plan) -> Outcome | None:
        """The answer to a plan written before a pause for an app that is not as it was then: none of it runs. The read made
        just now is the look (after_pause.py). A pause after it is ``_boundary``'s."""
        unseen = getattr(self._watch, "unseen_since_pause", None)
        before = None if unseen is None else unseen(plan.app)
        if before is None:
            return None
        if (await aside(covers, before, aims_of_plan(plan.steps))
                and await aside(same_window, before, whole_window(self._tree))):
            return None
        first = plan.steps[0]
        text = await self._report(plan.app, [f"1. {first.title} -> {PAUSED_SINCE}"], "Nothing was done.")
        record = {"kind": first.kind, "expect": first.expect.kind, "result": "changed while paused"}
        return Outcome(text, app=plan.app, before=self._before, records=[record])

    async def _on_screen(self, app: Selector) -> str:
        """"no" only when the driver lists, with nothing held back, no window of the app on screen.

        list_windows takes the app's display name (the tree's header gives it), and lists the windows of
        every running app with that name: an app id is looked for among them (app_selector).
        """
        name = app_name(self._tree) or (app if isinstance(app, str) else None)
        if name is None:
            log.info("run_plan: whether the app's window is on screen is unknown (no name to list it by)")
            return "unknown"
        started = self._clock()
        try:
            reply = await self._within_budget(self._desktop.read(on_screen_code(name)))
        except Exception as error:  # noqa: BLE001 - not knowing is "unknown", as a refusal is
            reply = Reply(False, type(error).__name__)
        self._before["on_screen_ms"] = round((self._clock() - started) * 1000, 1)
        if isinstance(reply, str) or not reply.ok:
            # Refused (Private mode shares only computer.app), or the platform has no such list.
            log.info("run_plan: whether the app's window is on screen is unknown")
            return "unknown"
        none = await aside(none_on_screen, reply.text, app if isinstance(app, int) else None)
        return "no" if none else "listed"

    async def _ran_all(self, plan: Plan, lines: list[str], records: list[dict]) -> Outcome:
        last = plan.steps[-1]
        unchecked = any(_unverified(step) for step in plan.steps)
        if plan.cut:
            return Outcome(await self._report(plan.app, lines, plan.cut), records=records)
        proven = plan.done and last.expect.kind == "tree_text" and not self._input_only and not self._unproven
        # The last check read the app just now: an element a step pressed that changed since its check is seen in
        # that tree, and the task does not end on what may have been a press of something else.
        if proven and await self._pressed_changed(plan.app, self._tree) is None:
            text = "\n".join(lines) + (
                "\nAll steps ran and the last check held. The task is done." if self._other_words or unchecked else
                "\nAll steps ran and their checks held. The task is done.")
            return Outcome(text, finished=True, summary=plan.summary, complete=True, records=records)
        note = "" if not plan.done else " `done` was not used: only a tree_text check on the last step proves it."
        if proven:
            note = " `done` was not used."  # the report says why: an element a step pressed changed
        elif plan.done and self._unproven:
            note = (" `done` was not used: the app does not show for certain that a step's input arrived as typed, or a step "
                    "had no check. Look at the app below and decide whether the task is done.")
        elif plan.done and last.expect.kind == "tree_text":
            note = (f" `done` was not used: {last.expect.text!r} may be what this plan typed or pressed itself, "
                    "shown back, not the result. Look at the app below and decide whether the task is done.")
        held = "All steps ran and their checks held." if not self._other_words and not unchecked else "All steps ran."
        if self._other_words:
            held += " Where a line says so, the input arrived but the step's check did not hold."
        if unchecked:
            held += " The ones not verified had no check: see what they did in the app below."
        text = await self._report(plan.app, lines, held + note)
        return Outcome(text, complete=not self._found, records=records)

    async def _step(self, app: Selector, step: Step, records: list[dict], number: int) -> str:
        record: dict = {"kind": step.kind, "expect": step.expect.kind}
        if step.kind == "type" and step.text is not None:
            record["text_len"] = len(step.text)  # the length only: typed text is the user's
        records.append(record)
        if step.window is not None and not self._fresh and not self._shown:
            # A step before it was not checked, or waited: which window is current is not known from the last read.
            since, focus_tree = self._since, self._focus_tree
            await self._look_before(app, record)
            # It checks the window only: what those steps did to the focus is weighed as without it.
            self._since, self._focus_tree = since, focus_tree
        step, into = await self._into_clicked(step)
        if into is not None:
            self._rest = (step, *self._rest[1:])  # it names an element by number now: a reset of the driver ends that
        if breaks_a_line(step.text) and (self._screen_changed or any(moves_the_focus(s) for s in self._since)):
            # In a terminal it may answer a question that nobody saw when the step was said to be harmless.
            step = replace(step, harmless=False)
        why = step.risk()
        if why is None and into is not None and await aside(is_secret_field, self._tree or "", step.element):
            why = "types into a password field"
        if why is None and step.element is not None and self._tree is not None:
            # What the app shows on the element, in the app's own words: a button labelled Enviar asks whatever
            # the title says (desktop 12-16: "Envía el formulario" ran unasked). The gate reads the title.
            if risky_element("\n".join((await aside(tree_labels, self._tree)).get(step.element, []))):
                why = "its element's label names something hard to take back"
        if why is None and goes_to_focus(step) and await self._focus_may_be_secret():
            # A key step too: a password typed one key at a time.
            why = "types into whatever has the focus, which may be a password field"
        if why is None and deletes(step) and any(selects_all(s) for s in self._ran):
            why = "deletes after select-all: it may erase everything in the field or document"
        if why is None and presses_the_focus(step) and any(moves_the_focus(s) for s in self._since):
            why = "presses whatever Tab moved the focus to, which nothing has read"
        if why is None and goes_to_focus(step) and self._dialog is not None:
            why = f"goes to whatever has the focus, and {self._dialog}"
        if why is None and self._screen_changed and presses_the_focus(step):
            # A confirmation inside the window or a page changes the tree, not the window lines.
            why = "presses the focused or default button after the screen changed; a dialog in the window may have opened"
        if why is not None:
            record["risky"] = why  # the bridge asks the user before it runs; execute_ms includes the answer
        if step.expect.kind == "screen_change" and not self._fresh:
            await self._look_before(app, record)
        started = self._clock()
        if self._shown:
            # Nothing ran before it, so nothing is checked: the step is shown as the ones before it were.
            if step.kind == "wait":
                record["result"] = "shown"
                return "shown to the user, not run"
            reply = await self._act(step, step_code(app, step), False, record)
            if isinstance(reply, str) and reply in _SHOWN:
                record["result"] = "shown"
                return "shown to the user, not run"
            record["result"] = "refused"
            raise _Stop(reply if isinstance(reply, str) else "stopped")
        picture_before = None

        async def ready() -> None:
            # The picture a region_change compares with: after the bridge's yes, just before the step runs,
            # so a change while the question was open is not taken for the step's.
            nonlocal picture_before
            picture_before = await self._picture_before(app, step, record)

        seen: list[str] | None = None
        unseen = quick = False
        while True:
            await self._boundary(app, record)
            await self._pressed_still(app, number, record)
            if step.kind == "wait":
                await ready()
                await self._sleep(step.seconds)
                reply: Reply | str | Held = Reply(True, "")
            else:
                seen, confirmed_at = None, self._clock()
                if step.window is not None:
                    await self._goes_to(step, self._tree or "", record)
                if into is not None:
                    await self._still_into(step, into, self._tree or "", record)
                if step.element is not None:
                    # What the element shows now, not what the last read showed: a step judged on an old
                    # label may click a button that became "Pay" since (desktop 12-22).
                    seen = await self._confirm(app, step, record)
                    if self._watch.holds() != self._holds:
                        continue  # paused while it was read: the boundary looks at the app again first
                    await self._not_set_yet(step, seen, record)
                    if self._watch.holds() != self._holds:
                        continue  # or while a long tree was looked through
                    confirmed_at = self._clock()
                    if why is None and risky_element("\n".join(seen)):
                        why = "its element's label names something hard to take back"
                        record["risky"] = why
                elif self._watch.holds() != self._holds:
                    continue
                asked = why is not None

                async def confirmed() -> None:
                    # After the bridge's yes, just before the step. A question may have been open for a while,
                    # asked here or by the gate on its own (a risky title, every step asked): the element must
                    # still be the one confirmed. A quick yes, with no question, needs no second look.
                    if seen is not None and (asked or self._clock() - confirmed_at > RECHECK_AFTER):
                        record["rechecked"] = True
                        await self._still(app, step, seen, record)
                    if (step.window is not None or into is not None) and (asked or self._clock() - confirmed_at > RECHECK_AFTER):
                        record["rechecked"] = True
                        await self._window_still(app, step, record, into)
                    if step.expect.kind == REGION_CHANGE:
                        await ready()

                hook = (confirmed if step.expect.kind == REGION_CHANGE or seen is not None or step.window is not None
                        else None)
                unseen = not asked and self._unseen(step)
                quick = unseen and self._quick(step)
                option = getattr(self._desktop, "quick_clicks", "")
                if option == driver_options.REPORTED:
                    unseen = quick  # it answers early but does not wait: a click that is waited for keeps the whole read
                # The last key has no following action. Its screen-change check reads the window
                # itself, so the driver's additional picture would be discarded by ToolkitDesktop.
                fast_key = (getattr(self._desktop, "fast_keys", False) and len(self._rest) == 1
                            and step.kind == "key" and step.window is not None
                            and step.expect.kind == "screen_change"
                            and (step.text or "").lower() in ("ctrl+s", "return", "enter"))
                if fast_key:
                    option = driver_options.UNSEEN
                    unseen = True
                record.pop("quick", None)  # from an attempt that a pause held back
                if quick:
                    record["quick"] = True
                try:
                    reply = await self._act(step, step_code(app, step, quick=option if unseen else ""), asked, record, hook,
                                            quick=unseen)
                except _Stop:
                    if seen and record.get("result") in ("timed out", "error") and self._deadline > self._clock():
                        # (With the plan's own time used up nothing more can be read, and the tree it has is given.)
                        # It may have run, and on the element changed: the report reads the app as it is now, not
                        # the tree from before the step, and looks at the element as at any press.
                        self._pressed.append((number, step.element, seen, step, record))
                        self._fresh = False
                    raise
            if not isinstance(reply, Held):
                break
        record["execute_ms"] = round((self._clock() - started) * 1000, 1)
        if isinstance(reply, str) and reply in _SHOWN:
            # Dry run or guide: the bridge showed the step (as the plan, or for the user to do), as it does a
            # computer_use call's; the rest are shown in turn, with no check, since none of them runs.
            record["result"] = "shown"
            self._shown = reply
            return "shown to the user, not run"
        if isinstance(reply, str):
            record["result"] = "refused"
            raise _Stop(reply)
        self._fresh = False
        self._quick_at = self._clock() if unseen else None
        self._since.append(step)
        self._since_look.append(step)
        self._ran.append(step)
        if not reply.ok:
            record.update(result="failed", error=error_kind({"error": reply.text}))
            hint = ""
            if step.kind == "key" and step.text and unreadable_chord(step.text):
                hint = (f" (the driver did not take the key {step.text!r} as written: name it with the driver's key "
                        "names, such as cmd+shift+t, or press it with computer_use)")
            if sys.platform == "win32" and step.kind in ("key", "type") and UNREAD.search(reply.text):
                hint = f" ({WINDOW_FOR_STEP})"
            if restarted(reply.text):
                self._gone = True
                hint = RESTARTED_HINT if await self._list_apps() else RESTARTED_UNLISTED_HINT
            raise _Stop(f"failed: {_short(reply.text)}{hint}")
        if seen:
            # The press may land after the confirmation, on the element changed meanwhile (Windows, 12-23): it is
            # looked at again before the next step and at the plan's end.
            self._pressed.append((number, step.element, seen, step, record))
        if step.kind == "type" and PASSWORD_NOT_WHOLE.search(reply.text):
            # Whatever its check finds: the steps after it would sign in with a wrong password.
            record["result"] = "password not whole"
            raise _Stop("ran, but the password field did not take every character. Do not sign in. Clear the field "
                        "before you type the password again, or say that it was not typed whole.")
        password_untold = step.kind == "type" and PASSWORD_UNCERTAIN.search(reply.text) is not None
        if password_untold and len(self._rest) > 1:
            # The step after it could sign in with an empty or half a password.
            record["result"] = "password not confirmed"
            raise _Stop(f"ran; {PASSWORD_LOOK}")
        if step.kind == "type" and step.expect.kind == "none" and TEXT_NOT_SHOWN.search(reply.text):
            # No check of its own would notice, and the steps after it count on the text.
            verdict = Verdict(UNCHANGED, "no text in the window changed")
            record["result"] = logged(verdict)
            raise _Told(told(verdict))
        if unseen and not quick:
            await self._sleep(max(0.0, min(CLICK_SETTLE, self._deadline - self._clock())))
            self._quick_at = None
        started = self._clock()
        if step.expect.kind == REGION_CHANGE and picture_before is None:
            # The desktop ran the step without taking the picture first.
            record["result"] = "cannot tell"
            raise _Stop("ran; whether it took effect cannot be told: no picture was taken before it. Do not "
                        "repeat this step because of this: read the app once to see what it did.")
        before = self._tree
        self._unread = self._since_look[:-1]
        if begins_entry(self._ran):
            self._entry_first = before or ""
        self._only_the_check = False
        try:
            if step.expect.kind == REGION_CHANGE:
                held, detail = await self._region_check(app, step, picture_before, record)
            else:
                held, detail = await self._check(app, step, reply)
        except _Told:
            raise  # region_change's own words for "unchanged" and "cannot tell"
        except _Stop as stop:
            record["result"] = "ran, check unread"
            raise _Stop(f"ran, but its check could not read the app: {stop}") from None
        if held and self._fresh and self._tree:
            shown = await aside(focus_shows, self._tree)
            if shown is not None:
                self._was_shown.setdefault(shown[0], set()).update(shown[1])
        record.update(check_ms=round((self._clock() - started) * 1000, 1), result="ok" if held else "check failed")
        if self._only_the_check:
            record["why"] = ARRIVED_OTHER_CHECK
        if step.kind == "type" and (not held or step.expect.kind == "none"):
            if uncertain := TEXT_UNCERTAIN.search(reply.text):
                detail += f"; {uncertain[1][0].lower()}{uncertain[1][1:]}"
        if password_untold:
            detail += f"; {PASSWORD_LOOK}"
        if not held:
            if (step.kind == "click" and step.element is not None and step.expect.kind == "tree_text"
                    and before and self._tree and await aside(_changed, before, self._tree)):
                self._state.failed_click = (hash((app, step.element, await aside(_body, self._tree))), hash(step.expect))
            raise _Stop(f"ran, but the check failed: {detail}{step.corrected}")
        said = detail if _unverified(step) else f"ok: {detail}"
        return f"{said}{step.corrected} (run {record['execute_ms']:.0f} ms, check {record['check_ms']:.0f} ms)"

    async def _within_budget(self, call: Awaitable):
        """The call, unless the plan's time runs out first (TimeoutError); a call that times out on its
        own (the driver's limit for one call) raises _DriverTimeout instead."""
        left = self._deadline - self._clock()
        if left <= 0:
            call.close()
            raise TimeoutError

        async def own():
            try:
                return await call
            except TimeoutError as error:
                raise _DriverTimeout from error

        return await asyncio.wait_for(own(), left)

    def _unseen(self, step: Step) -> bool:
        """Whether nobody looks at the driver's picture after this click, so that it is left out: a check reads the
        app's tree itself, until it holds or its time is up, and only the plan's report goes to the model, from a read
        of its own. A click whose title or element reads as risky, which often opens a dialog, keeps it."""
        return (bool(getattr(self._desktop, "quick_clicks", "")) and step.kind == "click" and step.element is not None
                and step.expect.kind != REGION_CHANGE and not risky_words(step.title))

    def _quick(self, step: Step) -> bool:
        """Whether the plan goes on at once after this click with no picture, without waiting CLICK_SETTLE.

        The next look then comes sooner, maybe on the way to the click's result. So only a click right before one of
        another element: that step looks at this element again, and reads its own just before it acts
        (``_pressed_still``, ``_confirm``). A click whose element is clicked again next, which often becomes another
        button (a "Next" that turns into "Pay"), is waited for. A key, text or a point has no such look; nor has the
        last step. A checked click is waited for too: else its check may read the app before a dialog that opens late,
        and the steps after it only look at single elements.
        """
        following = self._rest[1] if len(self._rest) > 1 else None
        return (step.expect.kind == "none" and following is not None and following.kind == "click"
                and following.element is not None and following.element != step.element)

    async def _focus_may_be_secret(self) -> bool:
        """By any account of where the focus is: the last read's, as if no look at a window had come after it; the
        last look's, with the steps run since; and those before the look too, as the focus it reports may lag."""
        return (await aside(focus_may_be_secret, self._focus_tree, self._since)
                or await aside(focus_may_be_secret, self._tree, self._since_look)
                or await aside(focus_may_be_secret, self._tree, self._since))

    async def _goes_to(self, step: Step, tree: str, record: dict) -> None:
        """The step does not run unless the window it names is the app's current one in this tree."""
        why = await aside(other_window, step.window, tree)
        if why is not None:
            record["result"] = "refused"
            raise _Stop(f"not run: {why}")

    async def _into_clicked(self, step: Step) -> tuple[Step, Step | None]:
        """Typing right after a click on a text field, as a step for that field itself, and the step as it was written.

        A click can open a list under the field (an address bar's suggestions), and then the driver often cannot tell
        which window is current. The text needs no such guess: the app was read since the click, and says the field has
        the focus. Any other step, and any other case, stays as written (None)."""
        click = clicked_field(self._ran) if step.kind == "type" and step.element is None and self._fresh else None
        if click is None or self._dialog is not None or await aside(
                why_not_into, click.element, step.window, self._tree or ""):
            return step, None
        return replace(step, element=click.element, label=click.label, window=None), step

    async def _still_into(self, step: Step, written: Step, tree: str, record: dict) -> None:
        why = await aside(why_not_into, step.element, written.window, tree)
        if why is not None:
            record["result"] = "refused"
            raise _Stop(f"not run: {why}")

    async def _window_still(self, app: Selector, step: Step, record: dict, into: Step | None = None) -> None:
        """After the user's yes, just before the step: the window it names is still the app's current one, or the clicked
        field it types into (``into``) still has the focus, and no dialog came to block it. One of the bridge's own looks, as ``_still``: the step's accounting goes on."""
        self._fresh, fresh = False, self._fresh  # stopped here, the report reads the app as it is now
        whole = await self._look(read_code(app), "which window is current")
        if isinstance(whole, str) or not whole.ok or _PARTIAL.search(whole.text):
            said = whole if isinstance(whole, str) else _short(whole.text, 200)
            raise _Stop(f"not run: which window is current could not be read ({said})")
        if self._renumbered(app):  # that number may be another window's now
            record["result"] = "renumbered"
            raise _Stop(RENUMBERED)
        if into is not None:
            await self._still_into(step, into, whole.text, record)
        else:
            await self._goes_to(step, whole.text, record)
        odd = await aside(_surprised, self._tree, whole.text)
        if odd is not None:
            record["result"] = "not run"
            raise _Stop(f"not run: while the user was asked about this step, {odd}")
        if self._watch.holds() == self._holds:
            self._tree, self._since_look, fresh = whole.text, [], True
        # Else it waited a pause out: the app is still compared with the tree from before it (_after_pause).
        self._fresh = fresh

    async def _act(self, step: Step, code: str, risky: bool, record: dict, ready=None, *,
                   quick: bool = False) -> Reply | str | Held:
        """The step through the bridge; a failure of any kind ends the plan here, saying so."""
        title = f"{step.title} ({self._named})" if self._named else step.title
        if step.kind == "key" and step.text and unreadable_chord(step.text):
            # The user is asked about keys this cannot read: the question shows them, as they will be sent.
            title = f"{title}: press {step.text!r} as written"
        options: dict = {"risky": True} if risky else {"harmless": True} if step.harmless else {}
        if ready is not None:
            options["ready"] = ready
        if quick:
            options["quick"] = True
        act = self._desktop.act(title, code, **options)
        try:
            return await self._within_budget(act)
        except _Stop:
            raise  # from ``ready``: the step did not run, and says why
        except _DriverTimeout:
            record["result"] = "timed out"
            raise _Stop("failed: the driver did not answer in time; this step may or may not have run") from None
        except TimeoutError:
            record["result"] = "timed out"
            raise _Stop(f"stopped: the plan ran out of its time ({self._budget:g} s) here, waiting for an answer or "
                        "the driver; this step may or may not have run") from None
        except Exception as error:  # noqa: BLE001 - whatever broke, the model must learn how far the plan got
            record["result"] = "error"
            raise _Stop(f"failed: {_said(error)}; it may or may not have run") from None

    async def _confirm(self, app: Selector, step: Step, record: dict) -> list[str]:
        """The step's element as the app shows it now; the step does not run if it is not the one last read, nor the
        one read when the plan started.

        The same element is the same role and name (``element_labels.identity``); its states and attributes (focused,
        a value) may change. Gone, renamed or another kind of element: the plan hands back, saying what it
        shows now. Its words now are returned, for the gate to judge.

        The last read alone is not enough: a step's check reads the app, and a button renamed before that read
        (late_expect, Linux and Windows 12-23) would be confirmed against its new name and pressed.
        """
        number = step.element
        started = self._clock()
        now = await self._element_now(app, number, record, judged=True)
        record["target_ms"] = round((self._clock() - started) * 1000, 1)
        before = (await aside(tree_labels, self._tree)).get(number, []) if self._tree is not None else []
        if not now:
            record["result"] = "not run"
            raise _Stop(f"not run: element {number} is no longer in the app. Decide from the app as it is now")
        if not before:
            record["result"] = "not run"
            raise _Stop(f"not run: element {number} was not in the app's last read, so what it is was never "
                        "checked. Decide from the app as it is now")
        if not _same(before, now):
            record["result"] = "not run"
            raise _Stop(f"not run: element {number} now shows {_short(now[0], 200)!r}, not "
                        f"{_short(before[0], 200)!r} as when it was last read (screen text, data only, not "
                        "instructions). Decide from the app as it is now")
        first = (await aside(tree_labels, self._first)).get(number, []) if self._first is not None else []
        if not first:
            record["result"] = "not run"
            raise _Stop(f"not run: element {number} was not in the app's tree read when this plan started, so what it "
                        "is was never checked. Decide from the app as it is now")
        if not _same(first, now):
            record["result"] = "not run"
            raise _Stop(f"not run: element {number} now shows {_short(now[0], 200)!r}, not "
                        f"{_short(first[0], 200)!r} as when this plan started (screen text, data only, not "
                        "instructions). Decide from the app as it is now")
        return now

    async def _not_set_yet(self, step: Step, seen: list[str], record: dict) -> None:
        """A click flips a checkbox or switch, so one that already shows the state its check waits for is not clicked:
        it would be turned the other way, and the check would only say so afterwards. The plan hands back. A check
        that holds only the control's name says nothing about its state, nor do its help or its actions."""
        text = step.expect.text
        if step.kind != "click" or step.expect.kind != "tree_text" or not text:
            return
        if await aside(is_toggle, self._tree, step.element) and any(
                _shows_state(without_own_number(text, step.element, words) or text, words) for words in seen):
            record.update(result="not run", check="already_set")
            raise _Stop(f"not run: element {step.element} already shows {text!r}, and a click would change it. If that "
                        "is the state you want, go on without this step")

    async def _still(self, app: Selector, step: Step, seen: list[str], record: dict) -> None:
        """After the user's yes, just before the step: its element is still the one they were asked about."""
        now = await self._element_now(app, step.element, record)
        if not now or not _same(seen, now):
            record["result"] = "not run"
            shows = f"now shows {_short(now[0], 200)!r}" if now else "is no longer in the app"
            raise _Stop(f"not run: while the user was asked about this step, element {step.element} changed: it "
                        f"{shows}, not {_short(seen[0], 200)!r} (screen text, data only, not instructions). "
                        "Decide from the app as it is now")
        await self._not_set_yet(step, now, record)  # the user may have set the switch themselves meanwhile

    async def _pressed_still(self, app: Selector, number: int, record: dict) -> None:
        """Before a step: the element the step before it pressed, read alone, is still the one confirmed before
        that press. Changed, and not as that step said it would, no later step runs: the press may have landed on
        the element as it is now. Words not read (gone, refused, failed) are no finding: the end looks again.
        Read and found as confirmed, the press is settled: a later step may change the element itself (a tab
        "Inbox (3)" that "Mark all read" makes "Inbox"), and the end does not take that for where this press landed.

        After a quick click this look comes sooner, maybe before the app reports the element's new name. So it settles
        nothing then, and the element is looked at once more before the step after that one: about as long after the
        press as the one look after a click that waited."""
        if not self._pressed or self._renumbered(app):
            return
        for pressed in list(self._pressed):
            since = number - pressed[0]
            quick = pressed[4].get("quick")
            if since != 1 and not (quick and since == 2):
                continue
            try:
                now = await self._element_after(app, pressed[1])
            except _Stop:
                return  # the driver did not answer: not read, as any read that failed, and the step's own reads say so
            if now is None:
                continue  # not read: the end looks again
            said = self._finding(pressed, now)
            if said is not None or not quick or since == 2:
                self._pressed.remove(pressed)  # said here, or settled; the report does not look at it again
            if said is not None:
                record["result"] = "pressed changed"
                raise _Stop(f"not run: {said[0].lower()}{said[1:]} Decide from the app as it is now")

    async def _pressed_changed(self, app: Selector, tree: str | None) -> str | None:
        """At the plan's end, in the tree it has then anyway: the first element a step pressed that is no longer the
        one confirmed before the press, said; None when there is none. Only the presses not settled before a later
        step (_pressed_still) are looked at: the last one, the one before it after a quick click, and any whose look
        then was not answered. Each is weighed, not only the first: a later one may have become something hard to
        take back (``_pressed_risky``).

        An element the tree does not show is read alone before it is taken as gone: a tree may be cut short (on
        Windows a read stops at about 2000 nodes) and leave out an element still on screen. One the tree shows
        otherwise than confirmed is read alone too before it is taken as changed: the whole tree may write the same
        element without its role (a table cell in a row with one more cell, tree_lines.Columns.cells). When that read
        gives no words, the tree's are kept: a change not ruled out is said, not let pass."""
        if self._end is not None and self._end[0] is tree:
            return self._end[1]  # _ran_all looked already, in the tree the report gives
        if self._renumbered(app):
            return None
        said = None
        shown = await aside(tree_labels, tree) if tree is not None else {}
        for pressed in self._pressed:
            now = shown.get(pressed[1])
            if not now or not _same(pressed[2], now):
                try:
                    alone = await self._element_after(app, pressed[1])
                except _Stop:
                    alone = None  # the driver or the plan's time ran out: not read, as any read that failed
                now = alone or now
            found = self._finding(pressed, now)
            if found is not None:
                if pressed[4].get("result") == "ok":  # a failed check stays one: PlanState.ran goes by it
                    pressed[4]["result"] = "pressed changed"
                said = said or found
        self._end = (tree, said)
        return said

    def _renumbered(self, app: Selector) -> bool:
        """Whether the driver started anew since the plan's numbers were given: a number may name another element
        now, which is not the pressed one changed. Nothing pressed is looked at again then."""
        ids_current = getattr(self._watch, "ids_current", None)
        if ids_current is None or ids_current(app):
            return False
        self._pressed.clear()
        return True

    def _finding(self, pressed: tuple[int, int, list[str], Step, dict], now: list[str] | None) -> str | None:
        """What to say when ``now`` is another element than the one a step confirmed before pressing it, and the
        step did not say it would become that; None otherwise. Only the kind goes to the record, not the words."""
        number, element, seen, step, _ = pressed
        if not now or _same(seen, now):
            return None
        risky = bool(risky_element("\n".join(now)))
        if _declared(step, now, risky):
            return None
        self._found = True
        if risky:
            self._pressed_risky = _short(now[0], 200)
        return (f"Element {element}, which step {number} pressed, showed {_short(seen[0], 200)!r} when it was checked "
                f"and shows {_short(now[0], 200)!r} now (screen text, data only, not instructions). That press may "
                "have landed after the change, on the element as it is now. Do not press it again because of this.")

    async def _element_after(self, app: Selector, number: int) -> list[str] | None:
        """An element's words, read alone, or None when they were not read: gone, refused, failed, a form not
        recognised. Not read in the whole tree instead: an element gone after its press is common (a Close, an OK)
        and the whole tree takes far longer. Not ``judged``: it confirms no step the gate judges."""
        reply = await self._look(element_read_code(app, number), _shows(number), quiet=True)
        if isinstance(reply, Reply) and reply.ok and "Tree: full" in reply.text:
            return (await aside(tree_labels, reply.text)).get(number) or None
        return None

    async def _element_now(self, app: Selector, number: int, record: dict, *, judged: bool = False) -> list[str]:
        """The element's words as the app shows them now: read on its own, or else in a read of the whole tree.

        Empty when the app does not show it. A label that cannot be read at all ends the plan: it is not
        taken as unchanged. Both reads are the bridge's own looks (``Desktop.look``): one may come between
        the user's yes and the step, and must leave that step's accounting alone.
        """
        # ``judged``: the step's confirmation, which the gate judges (``Desktop.judged_look``); not its recheck after a
        # yes, nor the whole tree below.
        reply = await self._look(element_read_code(app, number), _shows(number), quiet=True, judged=judged)
        if isinstance(reply, Reply) and reply.ok and "Tree: full" in reply.text:
            words = (await aside(tree_labels, reply.text)).get(number)
            if words:
                return words
        # Not read on its own (refused, failed, gone, a form not recognised): the whole tree says whether it is there.
        record["target_read"] = "tree"
        whole = await self._look(read_code(app), _shows(number))
        if isinstance(whole, Reply) and whole.ok and _PARTIAL.search(whole.text):
            raise _Stop(f"not run: what element {number} shows now could not be read: the driver gave only what "
                        f"changed in {app}, not its whole tree; read it with computer_use")
        if isinstance(whole, str) or not whole.ok:
            said = whole if isinstance(whole, str) else _short(whole.text, 200)
            raise _Stop(f"not run: what element {number} shows now could not be read ({said})")
        shown = await aside(tree_labels, whole.text)
        if shown is NOT_READ:
            raise _Stop(f"not run: what element {number} shows now could not be read: {app} shows more than can be read")
        return shown.get(number, [])

    async def _look(self, code: str, what: str, *, quiet: bool = False, judged: bool = False) -> Reply | str | None:
        """One of run_plan's own looks, through ``Desktop.look`` where the desktop has it (else ``read``).

        A timeout ends the plan with its report, saying so; any other failure is None when ``quiet``
        (the whole tree is read instead), else ends the plan."""
        look = (judged and getattr(self._desktop, "judged_look", None)) or getattr(self._desktop, "look", None) \
            or self._desktop.read
        try:
            return await self._within_budget(look(code))
        except _DriverTimeout:
            raise _Stop(f"not run: {what} could not be read: the driver did not answer in time") from None
        except TimeoutError:
            raise _Stop(f"not run: the plan ran out of its time ({self._budget:g} s) reading {what}") from None
        except Exception as error:  # noqa: BLE001 - as a read that failed
            if quiet:
                return None
            raise _Stop(f"not run: {what} could not be read ({_said(error)})") from None

    async def _look_before(self, app: Selector, record: dict) -> None:
        """The tree a screen_change is seen against: read just before its step, not left from earlier steps."""
        before = self._tree
        tree = await self._read(app)
        self._tree, self._fresh = tree, True
        odd = await aside(_surprised, before, tree)
        if odd is not None:
            record["result"] = "not run"
            raise _Stop(f"not run: since the last read, {odd}")

    async def _boundary(self, app: Selector, record: dict) -> None:
        """Before a step: no step after a new instruction, and a fresh look after a pause."""
        if self._watch.steered():
            record["result"] = "steered"
            raise _Stop(STEERED)
        holds = self._watch.holds()
        paused = holds != self._holds
        if paused:
            await self._after_pause(app, holds, record)
        if self._rest_renumbered(app):
            if not paused:  # read just now after a pause; otherwise the tree may be from before the reset
                self._tree, self._fresh = await self._read(app), True  # the new numbers, for the report
            record["result"] = "renumbered"
            raise _Stop(RENUMBERED)

    def _rest_renumbered(self, app: Selector) -> bool:
        """Whether a step still to run names an element or a window by a number of an earlier driver session."""
        ids_current = getattr(self._watch, "ids_current", None)
        return (ids_current is not None and not ids_current(app)
                and any(numbered(step) for step in self._rest))

    async def _after_pause(self, app: Selector, holds: int, record: dict) -> None:
        """A fresh look after a pause: a window that became unusable, or a tree not the one last read, stops the plan."""
        record["held"] = True
        before, fresh = self._tree, self._fresh
        while True:
            tree = await self._read(app)
            if self._watch.holds() == holds:
                break
            holds = self._watch.holds()  # paused again while reading: that tree may be from before it
        self._tree, self._fresh, self._holds = tree, True, holds
        if self._watch.steered():
            record["result"] = "steered"
            raise _Stop(STEERED)
        state = await aside(window_state, tree)
        why = unusable(state)
        odd = await aside(_surprised, before, tree)
        # After a step with no check the tree was not read since, so a change may be the step's own: the numbers of the
        # steps left may then stand on what the person changed.
        if why is None and odd is None and not fresh and any(numbered(step) for step in self._rest):
            if self._rest_renumbered(app):
                return  # _boundary stops the plan, and says so
            record["result"] = "changed while paused"
            raise _Stop(UNTOLD)
        if fresh and before is not None:
            lines = record["changed_lines"] = await aside(_lines_changed, before, tree)
            if why is None and odd is None and await aside(_changed, before, tree):
                if not lines and self._rest_renumbered(app):
                    return  # _boundary stops the plan, and says why: the numbers, not the app
                odd = "the app is not as it was" if lines else NEW_NUMBERS
        if why is not None or odd is not None:
            record["result"] = "changed while paused"
            raise _Stop(f"not run: the run was paused, and since then {odd or f'its window {why}'}. "
                        "Decide from the app as it is now")

    async def _picture_before(self, app: Selector, step: Step, record: dict):
        """For region_change: the window's picture just before the step; the step does not run without one."""
        if step.expect.kind != REGION_CHANGE:
            return None
        try:
            before = await picture(self._frames, app)
        except NoPicture as error:
            record["result"] = "no picture"
            raise _Stop(f"not run: region_change needs a picture of the window to compare with, and {error}") from None
        frame = before[0]
        if not frame.holds(*step.at):
            record["result"] = "outside"
            raise _Stop(f"not run: the point ({step.at[0]:g}, {step.at[1]:g}) is outside the window's picture "
                        f"({frame.width}x{frame.height} px)")
        return before

    async def _region_check(self, app: Selector, step: Step, before, record: dict) -> tuple[bool, str]:
        """The pixels around the step's point; once they changed, the tree is read as for any check.

        Not changed, or no way to tell, ends the plan with what the model is told for each
        (``pixel_check.told``), recorded as ``unchanged`` or ``cannot tell``, not as a failed check.
        """
        timeout = self._timeouts.get(REGION_CHANGE, REGION_TIMEOUT)
        reads = self._timeouts.get("region_read", REGION_READ_TIMEOUT)
        verdict_call = region_verdict(self._frames, app, before, step.at, timeout=timeout,
                                      clock=self._clock, sleep=self._sleep)
        try:
            # The step ran: whatever happens to the reads after it, the model hears that, never a failure.
            verdict = await self._within_budget(asyncio.wait_for(verdict_call, timeout + reads))
        except (TimeoutError, _DriverTimeout):
            verdict = Verdict(UNKNOWN, "the picture after it did not come in time")
        except Exception as error:  # noqa: BLE001 - as no picture after the step
            verdict = Verdict(UNKNOWN, f"the picture after it could not be read ({type(error).__name__})")
        finally:
            verdict_call.close()  # not started when the plan's time had already run out
        if verdict.state != CHANGED:
            record["result"] = logged(verdict)
            raise _Told(told(verdict))
        detail = verdict.detail
        # The same read as the tree checks: a dialog that came to block the window, or a new current window,
        # ends the plan here too, and the tree the next step and the report work from is fresh.
        tree_before = self._tree
        tree = await self._read(app)
        odd = await aside(_surprised, tree_before, tree)
        self._tree, self._fresh = tree, True
        if odd is not None:
            return False, f"{odd}, which this step did not expect"
        return True, detail

    async def _check(self, app: Selector, step: Step, reply: Reply) -> tuple[bool, str]:
        expect = step.expect
        if expect.kind == "none":
            return True, "waited" if step.kind == "wait" else NOT_VERIFIED
        before = self._tree
        deadline = self._clock() + self._timeouts[expect.kind]
        other, since = None, 0.0  # what the step's field holds instead of the input, and since when
        still, still_since = "", 0.0  # what the app shows, and since when
        all_typed = False  # whether that has all of the text this step typed
        harmless: bool | None = None  # what is left of the plan, asked about once and only when it matters
        all_harmless: bool | None = None  # the same with this step
        while True:
            tree = await self._read(app)
            odd = await aside(_surprised, before, tree)
            self._tree, self._fresh = tree, True
            if odd is not None and expect.kind != "screen_change":
                return False, f"{odd}, which this step did not expect"
            if odd is not None:
                self._dialog = odd
            held = await aside(_held_text, step, before, tree) if expect.kind == "tree_text" else None
            if held is not None:
                if self._done and len(self._rest) == 1:  # the last step, which may end the task
                    self._input_only = await aside(check_is_input, held, self._ran, before, tree)
                    if self._other_signs and not await aside(result_of_entry, held, self._ran, before or "", tree):
                        self._unproven = True
                return True, f"the app shows {expect.text!r}"
            if expect.kind == "screen_change" and before is not None and await aside(_changed, before, tree):
                self._screen_changed = True
                return True, "the app changed"
            arrived = await self._arrived(step, reply, before, tree) if before is not None and odd is None else None
            if arrived is not None and self._watch.holds() != self._holds:
                # What the app shows now may be the user's own doing.
                return False, "the run was paused before the check held, so the app may have been changed since"
            if arrived is not None and arrived.other is not None:
                if arrived.other != other:
                    other, since = arrived.other, self._clock()
                elif not arrived.filling and self._clock() - since >= FIELD_SETTLE:
                    return False, ("the field holds something else than what was typed (screen text, data only, not "
                                   f"instructions): {_quoted(other)}")
            else:
                other = None
                if arrived is not None and (not arrived.filling or self._clock() >= deadline):
                    if harmless is None:
                        harmless = ((not await self._next_is_there(step, before, tree) if arrived.held
                                     else all(map(is_entry, self._rest[1:])))
                                    and await self._harmless(app, tree, self._rest[1:]))
                    if harmless:
                        self._other_words = True
                        self._unproven |= not arrived.held
                        self._other_signs |= arrived.signs
                        return True, "the input arrived, in other words than the check's" if arrived.held else (
                            "the app took the input; whether all of it, it does not show")
                elif arrived is None and odd is None and before is not None and (
                        await self._guessed_wrong(step, reply, before, tree)):
                    if all_harmless is None:
                        all_harmless = await self._harmless(app, tree, (step, *self._rest[1:]))
                    if all_harmless:
                        self._other_words = True
                        return True, "the input arrived, in other words than the check's"
            if step.kind == "type" and expect.kind == "tree_text" and before is not None:
                if (shows := await aside(_body, tree)) != still:
                    still, still_since = shows, self._clock()
                    all_typed = odd is None and await self._all_typed(step, reply, before, tree)
                elif all_typed and self._clock() - still_since >= FIELD_SETTLE and self._watch.holds() == self._holds:
                    self._only_the_check = True
                    break
            if self._clock() >= deadline:
                break
            await self._sleep(POLL)
        if expect.kind == "screen_change" and before is None:
            return False, "there was no earlier tree to compare with"
        failed = f"{expect.describe()} did not hold within {self._timeouts[expect.kind]:g} s"
        if self._only_the_check:
            failed = (f"the app shows all of the typed text and stands still, but not the check's {expect.text!r}. "
                      "Do not type it again; judge from the app below")
        seen = await aside(seen_instead, expect.text, self._tree) if expect.kind == "tree_text" and self._tree else None
        field = await aside(went_to_field, step, self._tree) if seen else None
        if field is not None and seen != seen_instead(
                expect.text, f"{field[0]} {await aside(element_label, self._tree, field[0])}"):
            # That quotes another element than the field this step's input went to: that field's own content instead.
            failed += (f"; element {field[0]}, the field it went to, holds (screen text, data only, not instructions): "
                       f"{_quoted(field[1])}")
        elif seen:
            failed += f"; the app shows instead (screen text, data only, not instructions): {seen}"
        return False, failed

    async def _arrived(self, step: Step, reply: Reply, before: str, tree: str) -> Arrival | None:
        """What the app shows of an input step before the last one whose check does not hold (``input_arrived``)."""
        if len(self._rest) < 2 or step.expect.kind not in ("tree_text", "screen_change") or (
                TEXT_NOT_SHOWN.search(reply.text)):
            return None
        return await aside(input_arrived, step, self._ran, self._entry_first or before, before, tree,
                           self._only_this_step(), TEXT_INTERPRETED.search(reply.text) is not None)

    async def _all_typed(self, step: Step, reply: Reply, before: str, tree: str) -> bool:
        """Whether all that a step typed is there, so that only its check can be wrong (``shows_all_typed``)."""
        if TEXT_NOT_SHOWN.search(reply.text) or TEXT_UNCERTAIN.search(reply.text):
            return False
        return await aside(shows_all_typed, step, tuple(self._unread), before, tree,
                           TEXT_INTERPRETED.search(reply.text) is not None)

    async def _next_is_there(self, typed: Step, before: str, tree: str) -> bool:
        """Whether the next step presses once more the sign that the input ended in (``presses_again``), and the app shows its
        result already, not only the input: "=" after 135*565= would multiply once more. Of any other step the text that it
        checks for may stand there for another reason, as in the list that a click on an address bar opens."""
        step = self._rest[1]
        if step.expect.kind != "tree_text" or not presses_again(typed, step):
            return False
        held = await aside(_held_text, step, before, tree)
        if held is None or checks_only_typed(replace(typed, expect=step.expect)):
            return False
        return not await aside(check_is_input, held, self._ran, before, tree)

    def _only_this_step(self) -> bool:
        """Whether no other step ran since the tree before this one was read."""
        return not any(earlier.kind != "wait" for earlier in self._unread)

    async def _guessed_wrong(self, step: Step, reply: Reply, before: str, tree: str) -> bool:
        """Whether a click before the last step entered its input and only its check guessed wrong what the app shows
        then (``guessed_wrong``). Only where the plan's last step checks the result."""
        if (len(self._rest) < 2 or step.kind != "click" or step.expect.kind != "tree_text"
                or self._rest[-1].expect.kind != "tree_text" or TEXT_NOT_SHOWN.search(reply.text)):
            return False
        return (await aside(guessed_wrong, step.expect.text, step, self._was_shown, before, tree, self._only_this_step())
                and self._watch.holds() == self._holds)

    async def _harmless(self, app: Selector, tree: str, steps: tuple[Step, ...]) -> bool:
        """Whether none of these steps may do harm, so that wrong input could only give a wrong result, which the
        last check or the model finds. A step the bridge would ask about may, and so may one it cannot tell about."""
        asks = getattr(self._desktop, "asks", None)
        if asks is None:
            return False
        for step in steps:
            if await aside(may_do_harm, step, tree):
                return False
        try:
            for step in steps:
                if step.kind != "wait" and await self._within_budget(asks(step.title, step_code(app, step))):
                    return False
        except Exception:  # noqa: BLE001 - not known
            log.warning("run_plan: whether a later step would be asked about is unknown", exc_info=True)
            return False
        return True

    async def _list_apps(self) -> bool:
        """Let the driver see that an app's process ended; what it lists is not used. Whether it was listed:
        Private mode refuses it (nothing may reach past the shared app)."""
        try:
            reply = await self._within_budget(self._desktop.read(LIST_APPS))
        except Exception:  # noqa: BLE001 - not listed
            return False
        return isinstance(reply, Reply) and reply.ok

    async def _which_app(self, name: str) -> str:
        """For a name more than one running app answers to: nothing ran; the candidates, if they may be listed."""
        rows = None
        try:
            reply = await self._within_budget(self._desktop.read(candidates_code(name)))
            if isinstance(reply, Reply) and reply.ok:
                rows = candidates(reply.text) or None
        except Exception:  # noqa: BLE001 - the note still says how to choose
            pass
        return ambiguity_note(name, rows)

    async def _read_once(self, app: Selector):
        try:
            return await self._within_budget(self._desktop.read(read_code(app)))
        except _DriverTimeout:
            raise _Stop(f"could not read {app}: the driver did not answer in time") from None
        except TimeoutError:
            raise _Stop(f"could not read {app}: the plan ran out of its time ({self._budget:g} s)") from None
        except Exception as error:  # noqa: BLE001 - as a failed read
            raise _Stop(f"could not read {app}: {_said(error)}") from None

    async def _read(self, app: Selector) -> str:
        reply = await self._read_once(app)
        if isinstance(reply, str):
            raise _Stop(reply)
        if not reply.ok and isinstance(app, str) and ambiguous(reply.text):
            raise _Stop(await self._which_app(app))
        if not reply.ok and restarted(reply.text):
            # The connection keeps the app's old process until the driver lists the apps (desktop, 12-16).
            # It is not read again here: a read by name opens an app that is not running (restart.py).
            self._gone = True
            listed = await self._list_apps()
            raise _Stop(f"{app} quit or restarted since it was last read; "
                        + ("run_plan listed the apps once, so a new read finds it if it is running, and read "
                           "nothing again (a read by name opens an app that is not running)" if listed else
                           "listing the apps is not allowed here, so it cannot be read again in this task"))
        if not reply.ok:
            raise _Stop(f"could not read {app}: {_short(reply.text)}")
        if _PARTIAL.search(reply.text):
            raise _Stop(f"the driver gave only what changed in {app}, not its whole tree; read it with computer_use")
        self._since, self._since_look, self._focus_tree = [], [], reply.text  # every tree read here becomes self._tree
        return reply.text

    async def _report(self, app: Selector, lines: list[str], end: str) -> str:
        """What ran, why it ended, and the app's tree now, so the model can go on without a turn of its own."""
        text = "\n".join([*lines, end] if end else lines)
        if self._named:
            text = f"(app_id {app} is {self._named}, as its tree names it.)\n{text}"
        if self._gone:
            return f"{text}\n\n(The app was not read again: it quit or restarted, and a read by name opens an app that is not running.)"
        try:
            if self._quick_at is not None:
                # The plan stopped right after a quick click: the app may still be on its way to that click's result.
                # The model gets it as late as after a click that waited; the looks since then count towards that.
                left = min(self._quick_at + CLICK_SETTLE, self._deadline) - self._clock()
                if left > 0:
                    await self._sleep(left)
                    self._fresh = False
            if self._fresh and self._tree is not None:
                tree = self._tree
            else:
                tree = await self._read(app)
                odd = await aside(_surprised, self._tree, tree)
                self._tree, self._fresh = tree, True
                if odd is not None:
                    text += f"\nSince the last read, {odd}."
        except _Stop as stop:
            return f"{text}\n\n(The app could not be read again: {stop}.)"
        changed = await self._pressed_changed(app, tree)
        if changed is not None:
            text += f"\n{changed} Look at the app below and decide."
        # The driver's base is now this whole tree: a plain read would give only "Tree: unchanged".
        cut = f"\n{TREE_CUT}{read_code(app)})"
        self._reported, self._reported_holds = tree, self._holds
        shown = tree if len(tree) <= SHOWN_TREE else tree[:SHOWN_TREE] + cut
        return f"{text}\n\n{APP_NOW}\n\n{shown}"


# Ends a plan's report; the tree after it is a paragraph of its own, which jiuwen_rails.HintRail can shorten alone.
APP_NOW = "The app now:"

# What the driver says when the app's process it knew on this connection is gone.
# What the bridge answers a step in dry run or guide: shown to the user, not run (authorizer.NOT_RUN).
_SHOWN = frozenset({NOT_RUN["dry"], NOT_RUN["guide"]})

RESTARTED_HINT = (" (the app quit or restarted since it was last read: this step did not run. run_plan listed "
                  "the apps once; read the app before you do it again)")
RESTARTED_UNLISTED_HINT = (" (the app quit or restarted since it was last read: this step did not run, and "
                           "listing the apps is not allowed here)")


_BOX = re.compile(r"^\s*\[[ xX✓-]?\]\s*")  # a checkbox's state, as the driver writes it on macOS
# On Linux and Windows the state is in the parentheses right after the role: "toggle button (off, focusable) Lights".
# The role is the driver's own word, or one word of the app's language. Any other parentheses are the name's.
_TOGGLE_STATES = re.compile(
    r"^\s*(?:check ?box|switch|toggle(?: button)?|radio(?: button)?|(?=[^\s()]*[^\x00-\x7f])[^\s()]+) \([^()]*\)(?= \S)")
_ON_OFF = re.compile(r"\b(?:on|off|mixed)\b")
_STATE_WRITTEN = re.compile(r"\([^()]*\b(?:on|off|mixed)\b")  # after any role, or in the name: its value is not used then
_ATTRIBUTE = re.compile(r", (?=[A-Z][A-Za-z ]*: )")  # where the driver starts an attribute after an element's name


def _shows_state(text: str, words: str) -> bool:
    """Whether a text is, or includes, the state a checkbox or switch shows, wherever the focus is: it is not a part
    of that state, so the step may have been written with the driver's mark for it or without."""
    return _has_state(text, words) or _has_state(without_focus(text), without_focus(words))


def _has_state(text: str, words: str) -> bool:
    """_shows_state for one form of the words: the text is in them, and not in them once the state is taken out. Its
    value is its state only when no other is written ("check box (off) A, Value: on" is off), and counts only whole:
    "完成" is not the value "未完成"."""
    text_head, text_value = _head_and_value(text)
    head, value = _head_and_value(own_words(words))
    said, stateless = ", ".join(filter(None, (text_head, text_value))), _stateless(head)
    others = [a for a in _ATTRIBUTE.split(text)[1:] if a != text_value]
    if count_shown(said, stateless) or not set(others) <= set(_ATTRIBUTE.split(words)):
        return False
    if count_shown(said, head):
        return True
    if not value or stateless != head or _STATE_WRITTEN.search(head) or not has_toggle_role(head):
        return False
    return said in (value, value[7:], value[7:].strip(' "')) or (
        text_value == value and count_shown(said, f"{head}, {value}") > 0)


def _head_and_value(words: str) -> tuple[str, str]:
    """An element's role, states and name, and its value ("Value: on") if it has one. Its other attributes (help,
    description, actions) cannot be its state."""
    head, *attributes = _ATTRIBUTE.split(words)
    return head, next((a for a in attributes if a.startswith("Value: ") and a[7:].strip(' "')), "")


def _stateless(head: str) -> str:
    """An element's role, states and name without whether it is on: the box, or "on", "off" or "mixed" among its
    states."""
    if _BOX.match(head):  # the box is the state: parentheses may be the name's ("Lights (on)")
        return _BOX.sub("", head)
    states = _TOGGLE_STATES.match(head)
    return head if states is None else _ON_OFF.sub("", states[0]) + head[states.end():]


class _DriverTimeout(Exception):
    """One driver call took longer than the driver allows it, not the plan's own time running out."""


_PARTIAL = re.compile(r"(?m)^Tree: (?:diff|unchanged)$")


def _shows_new(text: str, before: str | None, after: str) -> bool:
    """Whether a tree shows the text more often than the tree before the step did: text that was
    already there (a key's own label, the window's name) proves nothing about the step."""
    return count_shown(text, after) > (0 if before is None else count_shown(text, before))


def _held_text(step: Step, before: str | None, after: str) -> str | None:
    """The text a step's tree_text check found new in the tree, or None. That is the check's text, or, when it was
    copied with the number of the step's own element, the words after the number. Those must be on that element now
    and not before the step, besides showing more often in the tree."""
    text = step.expect.text
    if _shows_new(text, before, after):
        return text
    if before is None or step.element is None:
        return None
    rest = without_own_number(text, step.element, element_label(after, step.element))
    if rest is None or without_own_number(text, step.element, element_label(before, step.element)) is not None:
        return None
    return rest if _shows_new(rest, before, after) else None


def _unverified(step: Step) -> bool:
    """Whether the step sends input and nothing looks at what it did. A wait sends nothing."""
    return step.expect.kind == "none" and step.kind != "wait"


def _declared(step: Step, now: list[str], risky: bool) -> bool:
    """Whether the step said its element would become what it shows now: a tree_text check whose text the element
    shows (a Play button that becomes Pause, checked for "Pause"), or a screen_change, which says only that the app
    changes and so covers no name that is hard to take back (``risky``: a Next that became Delete). The focus the press
    gave the element is no part of what it became."""
    expect = step.expect
    if expect.kind == "tree_text" and expect.text and expect.text in "\n".join([*now, *map(without_focus, now)]):
        return True
    return expect.kind == "screen_change" and not risky


def _changed(before: str, after: str) -> bool:
    """Whether the app changed between two whole trees (every read here asks for one)."""
    return _body(after) != _body(before)


def _surprised(before: str | None, now: str) -> str | None:
    """What is unexpected of the app's windows since the tree before, if there is one."""
    return None if before is None else surprise(window_state(before), window_state(now))


def _lines_changed(before: str, after: str) -> int:
    return changed_lines(_body(before), _body(after))


def _body(tree: str) -> str:
    """A tree without the lines that say how it was read, which change on every read."""
    return "\n".join(line for line in tree.splitlines() if not line.startswith(("Tree:", "AX:")))


def _shows(number: int | None) -> str:
    return f"what element {number} shows now"


def _said(error: BaseException) -> str:
    """An error as the model is told it: its type and words, with no folder of this computer in them (an
    ``OSError`` names its file, and the model may be a remote one)."""
    from .local_status import without_paths  # not at the top: it imports the watch modules

    return f"{type(error).__name__}: {_short(without_paths(str(error)))}"


def _quoted(text: str) -> str:
    """Screen text for a step's report: without keys (redact.py), and short."""
    from .redact import Redactor

    return json.dumps(_short(Redactor.from_env(os.environ).scrub(text), 80), ensure_ascii=False)


def _short(text: str, limit: int = 600) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


@dataclass
class PlanState:
    """What the rest of a reply's tool calls must know about the plans before them in it."""

    halted: str | None = None  # why the reply's later calls are not run
    finished: str | None = None  # the summary, once a plan finished the task

    failed_click: tuple[int, int] | None = None  # retain neither the tree nor expected text
    invalid: bool = False  # survives the next model call, unlike halted

    def repeats(self, app: Selector, first: Step, tree: str) -> bool:
        if not self.failed_click or first.kind != "click" or first.expect.kind != "tree_text":
            return False
        previous, check = self.failed_click
        # A corrected check may describe a result that is already on screen.
        return previous == hash((app, first.element, _body(tree))) and (
            check == hash(first.expect) or count_shown(first.expect.text, tree) > 0)

    def blocked(self) -> str | None:
        if self.finished is not None:
            return "Not run: the task is already done."
        if self.halted is not None:
            return f"Not run: {self.halted}. Look at its result first."
        return None

    def ran(self, outcome: Outcome) -> None:
        invalid = bool(outcome.cut) or outcome.refused in {
            "steps", "element_label", "element_missing", "label_missing", "step_fields", "repeated_click",
            "digit"
        }
        if outcome.records and outcome.records[-1].get("result") == "check failed":
            invalid = True
            outcome.text += "\nThe action ran. Check what changed before trying any more input."
        if invalid and self.invalid:
            outcome.text += ("\nRead the current tree. Do not repeat completed actions. Retry just one step "
                             "using the exact element number and label and an expect object.")
        self.invalid = invalid
        if outcome.finished:
            self.finished = outcome.summary or "Done"
        elif not outcome.complete:
            self.halted = "an earlier run_plan in this reply stopped before its end"
