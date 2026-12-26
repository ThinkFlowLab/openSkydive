"""Answers the agent's question before each tool call: may this run?"""

import ast
import asyncio
import concurrent.futures
import logging
import os
import re
import time
from collections.abc import Iterable
from dataclasses import KW_ONLY, dataclass, field, replace
from typing import Any, Awaitable, Callable, Mapping, NamedTuple
from uuid import uuid4

from .arbiter import BUTTON_PRIORITY, Action, Arbiter, Signal, user_input
from .confirmation import STEERED_NOTE, TAKE_OVER_ALLOW, Confirmations, allow_label, instruction, question_for, take_over_question
from .foreground import Foreground, Shower
from .messages import Message
from .gate import (
    SECRET,
    Decision,
    Gate,
    OutOfScope,
    aims_its_keys,
    continues_drag,
    drags_held,
    is_input,
    keys_to_front,
    points_at_screen,
    points_globally,
    presses_keys,
    takes_over_input,
    risky_element,
    risky_words,
    answer,
    used_global_input,
)
from .code_apps import FRONT, TYPES, App, CodeApps, Reading, Site
from .dialogs import shown_in
from .element_labels import ElementLabels, _name_of, result_text
from .element_numbers import Numbers, element_numbers
from .hands_off import OWN_SLACK, HandsOff, may_drag
from .kept_names import KeptNames, StoredStep
from .task_outcome import TaskOutcome, app_blocker
from .textedit_save import TextEditSave
from .plan_steps import read_code, reported_focus
from .redact import Redactor
from .run import Run
from .app_bindings import bound_apps
from .app_names import AppNames
from .runs_commands import SOME_APP, Apps, CommandInput, Found, Reader, _shown, _straight, chord, names

YOU_MOVED = Message("paused.byHands")

# Background mode: how long after a takeover step your mouse and keyboard still pause the task. While the step runs,
# HandsOff counts all input as the agent's own (up to OWN_SLACK past its end), so input of yours during the step is
# seen only as it goes on after it: this second past the slack is when (review, 2026-12-21).
TAKEOVER_TAIL_S = OWN_SLACK + 1.0

# One thread for the reads of the front app a step left (``Authorizer.step_ended``): they stay in order.
_READS = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="front-app")


def _cancelling() -> bool:
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0

log = logging.getLogger(__name__)

# Which apps run what is typed: how long reading that may take before the step is not run, and how old the answer may be
# when the step is sent.
READ_APPS_S = 10.0
LIST_APPS = "print(computer.list_apps())"
TOO_OFTEN = 3  # steps in a row not run for want of knowing where their input goes, before the model is told to give up
GIVE_UP = (" This is the {count}. step in a row that was not run. Do not try it again: tell the user which step was not done and "
           "why, and do not say it is done.")
JUST_OPENED = ("Not run: the app {app!r} was closed and has just been opened for this step. It may start a command line that would "
               "run this input. Nothing was sent. Read the app in a call of its own, then send the input in the next call.")
NOT_READ = ("Not run: openSkydive could not read the app {app!r}, so it cannot tell what the app does with input. Nothing was "
            "sent. Read it in a call of its own: that says why. If it cannot be read, tell the user which step was not done "
            "and why.")
LOOK_AGAIN_S = 1.0
# Both in place of a question: the person at the screen could not tell what the app is either.
APPS_NOT_READ = ("Not run: openSkydive could not read in time what the app that gets this input is, and it may run the input "
                 "as a command. Nothing was sent. Try the same step once more. If it is not run again, tell the user which "
                 "step was not done, and that Windows did not say in time which app it goes to; do not say it is done.")
NOT_LISTED = ("Not run: app number {number} is in no app list of the driver's current session, so openSkydive cannot tell which "
              "app would get this input. Give the app by its name, as computer.app(\"its name\"), or run "
              "print(computer.list_apps()) on its own first and use the number it shows now.")

# After a question, the bar may hand the focus back to another app (src/core/windowEffects.ts,
# return_focus): the front app is read again once it has stayed the same this long.
SETTLE = 0.3
SETTLE_LIMIT = 2.0
BRING_LIMIT = 1.0

# The apps an app list (``computer.list_apps()``) shows: ``app=3 'Notes' (running) · 1 window 'Shopping'``, a name,
# how many windows, and the titles of some.
_QUOTED = r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\""
_LISTED = re.compile(
    rf"\bapp=(\d+) ({_QUOTED})(?: \(running\))?(?: · (\d+) windows?((?: (?:{_QUOTED}))(?:, (?:{_QUOTED}))*)?)?"
)
_TITLE = re.compile(_QUOTED)


_APP_SHOWN = re.compile(r'(?m)^(?:Window \d+[:,] .*?)?App: "([^"\n]+)"')


def _apps_in(text: str) -> dict[int, tuple[str, tuple[str, ...], int | None]]:
    """The apps an app list shows, by number: name, window titles, and how many windows (None: not said)."""
    listed: dict[int, tuple[str, tuple[str, ...], int | None]] = {}
    for number, name, count, titles in _LISTED.findall(text):
        name = _unquoted(name)
        if name and int(number) not in listed:
            shown = tuple(t for t in (_unquoted(q) for q in _TITLE.findall(titles)) if t)
            listed[int(number)] = (name, shown, int(count) if count else None)
    return listed


def _bound_app(code: str) -> int | str | None:
    """The app the code binds first, read as Python as the scope reads it (never from a comment or a string):
    ``computer.app(3)`` is 3, ``computer.app("Notes")`` is "Notes"; None if it binds none or cannot be read."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    calls = []
    for node in ast.walk(tree):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id="computer"), attr="app"), args=[ast.Constant(value=v)]) \
                    if type(v) in (int, str):
                calls.append((node.lineno, node.col_offset, v))
    return min(calls)[2] if calls else None


class Keyboard(NamedTuple):
    """Where what is typed goes, as far as the steps and the driver told it."""

    refs: frozenset[str] = frozenset()  # the elements, by number or name
    apps: frozenset[str] = frozenset()  # the names of the app, if known
    sure: bool = False  # whether it is still in that element, not only in the same dialog
    risky: bool = False  # whether a word to act on was typed there last, as a dialog asks for before it deletes

    def may_be_in(self, number: int, words: str) -> bool:
        """Whether that may be this element: also where the code gives it in another way than a number or a name."""
        return not self.refs or any(int(ref) == number if ref.isdecimal() else ref[0] not in "'\"" or _name_of(
            f"button {ast.literal_eval(ref)}") == _name_of(words) for ref in self.refs)


_BUTTON = re.compile(r"[\w ]*button\b|按钮", re.IGNORECASE)
# Keys that leave the keyboard where it is.
EDITS = frozenset(chord(f"{one}+{key}") for one in ("cmd", "ctrl") for key in "acvxyz") | {chord("backspace")}


_ENTER = (chord("return"), chord("enter"))


def _enters(site: Site) -> bool:
    return bool(site.text) and (chord(site.text) in _ENTER if site.method == "press_key"
                                else site.method == "type_text" and site.text.endswith(("\n", "\r")))


def _is_space(site: Site) -> bool:
    return site.text == " " or site.method == "press_key" and site.text is not None and chord(site.text) == {"space"}


def _elements_of(site: Site) -> set[str]:
    """The elements this acts on, by number or name. One given as a target of ``computer`` is known by its number only."""
    return {str(element.ref) for element in site.elements} or ({str(site.element)} if site.element is not None else set())


def _pressed_after_more(code: str, name: str, going: list[tuple[Site, Keyboard]], sites: list[Site]) -> bool:
    """Whether a click comes before the statement that presses the button of this name, but one into a field that the
    code then types into."""
    filled = {ref for site, at in going if site.method != "press_key" for ref in at.refs}
    moves = [site.place for site in sites if site.method not in (*TYPES, "set_value", "scroll")
             and not (site.method == "click" and (refs := _elements_of(site)) and refs <= filled)]
    if len(moves) < 2:
        return False
    starts = [(node.lineno, node.col_offset) for node in ast.walk(ast.parse(code)) if isinstance(node, ast.stmt)
              and not hasattr(node, "body") and "element" in (words := ast.unparse(node)) and name in words]
    return any(min(moves) < start for start in starts)


def _lists_apps(code: str) -> bool:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    return any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
               and node.func.attr == "list_apps" for node in ast.walk(tree))


def _unquoted(text: str) -> str | None:
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return None
    return value if isinstance(value, str) else None


NOT_RUN = {
    "act": "Not run: the user chose Skip. Do something else, or finish.",
    "dry": "Not run: this is a dry run. The step was added to the plan shown to the user.",
    "guide": "Not run: the user is being guided. The step was shown to the user to do themselves.",
}


# The person answers the ask-first card with a click on it, which closes any context menu open in the app: the item
# would then be pressed on a menu gone (v8.1 test 12-21: Notes' "删除", asked about twice, the note left).
MENU_CLOSES = ("Not run: this is an item of a context menu, and a context menu closes when the user answers the "
               "ask-first card. Use the menu bar or a keyboard shortcut for this step.")
WRITE_THE_NUMBER = ("Not run: this call does not say which elements it acts on (their numbers come from the screen's text "
                    "or from an earlier call), and the app shows buttons the user must be asked about. Write each "
                    "element's number in this call, as in app.element(12).click().")
ANSWER_NOT_SEEN = ("Not run: what the app shows now has no button {name!r}, so openSkydive cannot tell what it would agree to. "
                   "Nothing was sent. If a step of this call opens its dialog, end the call there, read the app, and press "
                   "the button by its number in the next call.")
ANSWER_LATER = ("Not run: this call sends other input before it presses {name!r}, which may open another dialog. Nothing was "
                "sent. Press the button by its number, or end the call before it, read the app, and press it in the next call.")
ANSWER_APP_NOT_SAID = ("Not run: this call presses a button such as OK and does not say in which app. Nothing was sent. Write "
                       "the app in this call, as in computer.app(\"Notes\").element(12).click().")
REPEAT_ENDED = ("Not run: the repeated clicking the user agreed to has ended (a pause, a stop, a new "
                "instruction, its limits, or a click it does not cover); it is not asked about again here.")
INTERRUPTED = "Not run: the task was interrupted before this step started. Check the screen again before acting."

# Driver options openSkydive's own code passes, through the driver patches (scripts/computer-use-patches): a click
# with no read after it (observe="none"), a read that does not wait for the last input to paint (settle="none").
# Code from the model may not use them: it would not see what its click did. The loop's clicks reach the
# Authorizer with their agreement (``agreed_click`` allows observe="none" there); its background check's read is
# the bridge's own look (``may_look``), which does not come here. run_plan's clicks come with ``quick``, and may be
# only ``quick_element_click`` (observe="none": no picture after it; settle="reported": an early answer, on Linux).
BRIDGE_ONLY = ("observe", "settle")
BRIDGE_ONLY_NOTE = ("Not run: observe= and settle= are for openSkydive's own steps. Leave them out: "
                    "click, then read the result.")


PREVIEW_PREFIXES = ("data:image/jpeg;base64,", "data:image/png;base64,")
PREVIEW_LIMIT = 98304  # characters of the whole data URL
_BASE64 = re.compile(r"[A-Za-z0-9+/=]+")
SCREEN_LINES, SCREEN_LINE = 8, 80  # what a question may show of the text read from the window
TARGET_LIMIT = 200  # characters of the assistant's own description of the target
PICTURE_NOT_MADE = ("Not run: the question needs a picture of the area, and no usable one could be made; "
                    "nothing was asked or clicked.")
PICTURE_NOT_SHOWN = ("Not run: the overlay in use cannot show the area's picture (an older overlay, or a task "
                     "started from another agent), so the area mode cannot ask; nothing was clicked.")


def valid_preview(preview: object) -> bool:
    """A confirm's picture as the overlay takes it: a JPEG or PNG data URL of at most PREVIEW_LIMIT characters."""
    if not isinstance(preview, str) or len(preview) > PREVIEW_LIMIT:
        return False
    prefix = next((p for p in PREVIEW_PREFIXES if preview.startswith(p)), None)
    return prefix is not None and _BASE64.fullmatch(preview, len(prefix)) is not None


def valid_screen_text(lines: object) -> bool:
    return (isinstance(lines, list) and len(lines) <= SCREEN_LINES
            and all(isinstance(line, str) and len(line) <= SCREEN_LINE for line in lines))


def valid_target(target: object) -> bool:
    return isinstance(target, str) and 0 < len(target) <= TARGET_LIMIT


MORE_TEXT = "… more text not shown"  # the last line of a question's screen text when lines were left out
CUT = "…"  # ends a line or a target that was cut to its limit


def sent_scrub() -> Callable[[str], str]:
    """The scrub every line the bridge sends goes through (redact.py, applied in __main__ from the same
    environment): a key in it becomes ``[redacted]``, which can make a string longer."""
    return Redactor.from_env(os.environ).scrub


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - len(CUT)] + CUT


def fit_screen_text(lines: list[str], scrub: Callable[[str], str]) -> list[str]:
    """Text read from the window as a question may show it, within SCREEN_LINES x SCREEN_LINE once sent.

    Each line is scrubbed first, then cut (ending in CUT), so the scrub that runs again as it is sent has
    nothing left to lengthen and no key is cut short of its scrub. When there are more lines than fit, the
    last one kept is MORE_TEXT.
    """
    fitted = [_cut(scrub(line), SCREEN_LINE) for line in lines]
    return fitted if len(fitted) <= SCREEN_LINES else [*fitted[:SCREEN_LINES - 1], MORE_TEXT]


def fit_target(target: str, scrub: Callable[[str], str]) -> str:
    """The assistant's description of its target, scrubbed and then cut to TARGET_LIMIT."""
    return _cut(scrub(target), TARGET_LIMIT)


def sendable(preview: object, screen_text: object, target: object, scrub: Callable[[str], str]) -> bool:
    """Whether a question's picture, screen text and target keep to their limits as the overlay will get them:
    after the scrub they go through as they are sent, not only as they were made."""
    if not valid_preview(preview):
        return False
    if screen_text is not None and not (valid_screen_text(screen_text)
                                        and valid_screen_text([scrub(line) for line in screen_text])):
        return False
    return target is None or (valid_target(target) and valid_target(scrub(target)))


@dataclass
class Agreement:
    """What the user agreed to for repeated clicking, held by the Authorizer, not by the loop.

    Each click it covers is ``computer.click(target=computer.app(<app>).point((x, y), window=<window>))``
    with exactly this ``app``, this ``window`` (the driver's number for the window the loop reads, as its
    picture's caption names it: ``app.point((x, y), window=ref)`` maps the point through that window's
    picture) and (x, y) inside ``area`` (the window picture's pixels, edges included), at most ``clicks``
    of them after the question (whose code names the first point, and is not a click), before ``until``
    on ``clock``. The Authorizer reads the click's app, window and point from the code itself, so a loop
    that goes wrong still clicks nowhere else: a click with no window, or another one, is not covered.
    It ends with any pause or stop, a new instruction, ``revoke``, or the task. ``id`` names it to the app
    (``hands`` busy and free, ``hands_ready``).
    """

    app: str | int
    area: tuple[float, float, float, float]  # x0, y0, x1, y1
    clicks: int
    until: float
    clock: Callable[[], float] = time.monotonic
    _: KW_ONLY
    window: int
    used: int = field(default=0, init=False)
    id: str = field(default_factory=lambda: uuid4().hex[:12], init=False)

    def covers(self, code: str) -> bool:
        clicked = agreed_click(code)
        if clicked is None or clicked[0] != self.app or clicked[3] != self.window:
            return False
        x0, y0, x1, y1 = self.area
        x, y = clicked[1], clicked[2]
        return x0 <= x <= x1 and y0 <= y <= y1 and self.used < self.clicks and self.clock() < self.until


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# The driver methods that take a BRIDGE_ONLY option (Computer.click, App.read), and the ways to call one with
# arguments the code does not write at the call: a partial, a methodcaller, __call__, a partial's keywords.
_TAKES_BRIDGE_ONLY = frozenset({"click", "read"})
_INDIRECT = frozenset({"partial", "partialmethod", "methodcaller", "__call__", "keywords"})
SPELL_OUT_NOTE = ("Not run: in code that clicks or reads, write each argument of a call out by name, as "
                  "computer.click(target=...) or app.read(view=...): not through **, partial, methodcaller or "
                  "__call__. openSkydive checks which options a click or a read is given.")


def _literal_keys(value: ast.AST) -> bool:
    """A ``**`` argument whose keys are all written out as strings: ``**{"a": 1}``."""
    return isinstance(value, ast.Dict) and all(isinstance(key, ast.Constant) and isinstance(key.value, str)
                                               for key in value.keys)


def _word(node: ast.AST) -> str | None:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def bridge_only_note(code: str) -> str | None:
    """Why the model's code may not run as it may pass a ``BRIDGE_ONLY`` option, or None.

    ``BRIDGE_ONLY_NOTE``: it names one (a keyword, or a string such as ``**{"observe": ...}`` or ``getattr``'s).
    ``SPELL_OUT_NOTE``: it passes ``**`` keys that are not written out (``**{k: ...}``, ``**options``) to a call of
    something with no name (``getattr(...)(...)``); or it names ``click`` or ``read`` (an attribute, a name, a
    string) and passes such keys to any call, or uses a partial, a methodcaller or ``__call__``: such a call's
    options cannot be read here, whichever call it is. Best effort, as code_loop's
    checks are: code built and run as a string (exec, eval) or methods reached through modules imported for it are
    #148's import and name rules'. What gets past both leaves out the read after the model's own click, or the
    wait before its own picture, in that call only (the driver's runtime runs each call in a copy of its
    context); every check before a click stays: this is about the read after a click, not about asking first.

    It reads this code only. The worker keeps names between calls, so a click an earlier call kept in a variable
    (``c = computer.click``) and called here with keys built at run time (``c(**{"obs" + "erve": "none"})``) gets
    past this check and #148's: this code names neither ``click`` nor ``read``. A known gap, open before the
    review of #165 too."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return None  # the driver does not run it either
    nodes = list(ast.walk(tree))
    for node in nodes:
        if (isinstance(node, ast.keyword) and node.arg in BRIDGE_ONLY) or (
                isinstance(node, ast.Constant) and node.value in BRIDGE_ONLY):
            return BRIDGE_ONLY_NOTE
    unread = [node for node in nodes if isinstance(node, ast.Call)
              and any(k.arg is None and not _literal_keys(k.value) for k in node.keywords)]
    # A call of something with no name (``getattr(...)(...)``) with such keys could be any method.
    if any(_word(node.func) is None for node in unread):
        return SPELL_OUT_NOTE
    words = {_word(node) for node in nodes}
    # A partial's options are reached as ``.keywords`` or by that name as a string (``getattr``); a variable of the
    # code's own called ``keywords`` (a list of words to look for) does not reach them (review of #165).
    indirect = {_word(node) for node in nodes
                if not (isinstance(node, ast.Name) and node.id == "keywords")} & _INDIRECT
    if words & _TAKES_BRIDGE_ONLY and (unread or indirect):
        return SPELL_OUT_NOTE
    return None


def _no_read_after(keywords: list) -> bool:
    """No more keywords, or only ``observe="none"``."""
    match keywords:
        case [] | [ast.keyword(arg="observe", value=ast.Constant(value="none"))]:
            return True
    return False


def agreed_click(code: str) -> tuple[str | int, float, float, int] | None:
    """(app, x, y, window) of code that is exactly
    ``computer.click(target=computer.app(<app>).point((x, y), window=<window>))``, else None.
    The click may also say ``observe="none"`` (watch_click.QUICK_CLICK), and nothing else.

    ``window`` is a whole number; a click without it, with other arguments, or with anything else in the
    code is not this shape."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    match tree.body:
        case [ast.Expr(value=ast.Call(
                func=ast.Attribute(value=ast.Name(id="computer"), attr="click"), args=[],
                keywords=[ast.keyword(arg="target", value=ast.Call(
                    func=ast.Attribute(value=ast.Call(
                        func=ast.Attribute(value=ast.Name(id="computer"), attr="app"),
                        args=[ast.Constant(value=app)], keywords=[]), attr="point"),
                    args=[ast.Tuple(elts=[ast.Constant(value=x), ast.Constant(value=y)])],
                    keywords=[ast.keyword(arg="window", value=ast.Constant(value=window))])),
                *quick]))] if _no_read_after(quick):
            if (isinstance(app, (str, int)) and not isinstance(app, bool) and _number(x) and _number(y)
                    and isinstance(window, int) and not isinstance(window, bool)):
                return app, float(x), float(y), window
    return None


def quick_element_click(code: str) -> bool:
    """Whether the code is exactly ``computer.app(<app>).element(<number>).click(observe="none")``, or the same with
    ``settle="reported"`` (on Linux): the click run_plan writes for a step whose result nobody looks at
    (``plan_steps.step_code``)."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    match tree.body:
        case [ast.Expr(value=ast.Call(
                func=ast.Attribute(value=ast.Call(
                    func=ast.Attribute(value=ast.Call(
                        func=ast.Attribute(value=ast.Name(id="computer"), attr="app"),
                        args=[ast.Constant(value=app)], keywords=[]), attr="element"),
                    args=[ast.Constant(value=number)], keywords=[]), attr="click"),
                args=[], keywords=[ast.keyword(arg="observe", value=ast.Constant(value="none"))
                                   | ast.keyword(arg="settle", value=ast.Constant(value="reported"))]))]:
            return type(app) in (str, int) and type(number) is int
    return False


@dataclass(frozen=True)
class _Undone:
    """A step that was not run."""

    title: str
    apps: frozenset[str]  # those it was for
    withdrawals: int  # the count then
    texts: frozenset[str]  # what it was to type, of which nothing was typed since


class Authorizer:
    """Applies the gate for one run, asking the user and honouring pause.

    Taking over the mouse and keyboard (macOS; elsewhere there is no front app to read):

    - Your app is the one in front before the first step that takes over, read before any question.
    - It is brought back only at the edges of the task: when it is done, fails or is stopped, and
      when you press Pause (after a step that took over and is running has ended). Not when the
      pause is because you used the mouse or keyboard: you are at the desk, in the app you chose.
      Not under a step that took over and may still be sending input (stopped while it runs). And
      only if the app in front is still the one the agent's last step left there.
    - Keys through ``computer`` (type_text, press_key, paste) go to the app in front. They run only
      where the agent aimed them: after its last global click or drag (read at the end of that
      step, from the real front app and the step's receipt), or after a global click or drag
      written before them in the same code. Just before they run, after any question, the app in
      front must be that app; if another is there, it is brought forward first, else they do not run.
    - Global input the gate did not see, found afterwards in a step's receipt, makes every later
      input step count as taking over.

    Showing the app the task acts on (``show``; off in the overlay's Background mode, where the agent works without it):

    - Just before a step that binds an app runs (``computer.app(...)``, after the gate, any question and your hands),
      that app is brought forward, so you can see the agent work: on the task's first app, and again each time
      it moves to another app, or goes on after a pause. Only an app the gate let the step use is shown, so in
      Private mode only the shared app. Your app is read first, to be brought back at the edges as above.
    - Nothing is sent to bring it forward that hands_off could count as your input: no key, no click.
    """

    def __init__(
        self,
        run: Run,
        gate: Gate,
        confirmations: Confirmations,
        arbiter: Arbiter,
        *,
        on_refused: Callable[[str, str], None],
        on_allowed: Callable[[str, str], None] = lambda title, code: None,
        hands_off: HandsOff | None = None,
        hands_only_taking_over: bool = False,
        app_input_takes_over: bool = False,
        foreground: Foreground | None = None,
        bar_in_front: Callable[[], bool] | None = None,
        pictures: bool = False,
        scrub: Callable[[str], str] | None = None,
        show: Shower | None = None,
        acts_on_apps: bool = False,
        bar: bool = False,
        runs_commands: Reader | None = None,
    ):
        """``pictures``: the overlay that asks shows a question's picture, and allows nothing without it.
        ``scrub``: what every line sent goes through (by default the bridge's own, ``sent_scrub``).
        ``hands_only_taking_over``: your mouse and keyboard pause only a step that takes them over (Background mode).
        ``app_input_takes_over``: the driver may use them for any input to an app, unsaid; in Background mode every
        input step then counts as taking over.
        ``runs_commands``: reads which apps run their input as commands (runs_commands.py); such input is asked about
        each time, with the command in the question, also with confirmations off. None: nothing is read (tests, --fake)."""
        self.pictures = pictures
        # The session's word that this run acts on the user's apps (Act mode): only then may the bridge open an app
        # before the model's first call (open_first.py). A dry run or a guide does nothing to an app itself.
        self.acts_on_apps = acts_on_apps
        self.scrub = scrub if scrub is not None else sent_scrub()
        self._run = run
        self._gate = gate
        self._confirmations = confirmations
        self._arbiter = arbiter
        self._admission = (arbiter.epoch, confirmations.withdrawals)
        self._on_refused = on_refused
        self._on_allowed = on_allowed
        self._hands_off = hands_off
        self._hands_only_taking_over = hands_only_taking_over
        self._bar = bar  # the app's bar is over the screen: a step with the shared mouse asks for its clicks to pass it
        self._foreground = foreground
        self._bar_in_front = bar_in_front  # where ``foreground`` is None: whether keys would go into openSkydive's bar
        self._user_app: int | None = None  # in front before the first step that took over
        self._agent_app: int | None = None  # in front when the last step that took over ended
        self._aimed = False  # a global click or drag of the agent's has said where keys go
        self._keys_go_to: int | None = None  # in front when that click or drag ended (macOS)
        self._step: str | None = None  # the code of the step that took over and is running
        self._takeover_until = float("-inf")  # the end of the tail after the last takeover step (TAKEOVER_TAIL_S)
        self._step_repeats = False  # that step is a click of repeated clicking the user agreed to
        # Global input that the gate does not see, used by a step or to be expected here: every later input step counts.
        self._missed = hands_only_taking_over and app_input_takes_over
        self.outcome: TaskOutcome | None = None
        self.save: TextEditSave | None = None
        # The user's own words for this task, as typed or said, without what the session puts around them: the
        # agent's first look (first_look.py) names the app from them. Set by the session; "" when there are none.
        self.asked_for = ""
        self.app_request = self.app_blocker = ""
        self._last_read = ""  # the last whole read, for a run with no look of its own
        self._keyboard = Keyboard()
        self._labels = ElementLabels()  # what the trees this run read show on each element
        # The names earlier steps left that may send input: the driver's worker's own, once the agent gives it.
        self._kept = KeptNames()
        run.counts_as_input = self.counts_as_input
        run.counts_as_drag = self.counts_as_drag
        self._drags: set[str] = set()  # names of drags begun through computer in a step that took over
        self._may_still_send = False  # a step that took over was cancelled: its input may still be going
        self._give_back_after_step = False  # paused with Pause while a step that took over ran
        # Repeated clicking the user agreed to: id -> (the agreement, the run's hold count then).
        self._repeats: dict[int, tuple[Agreement, int]] = {}
        # Where the step that just ended left the front app, still being read (see ``step_ended``): the read, the
        # step's code, and whether it used global input.
        self._noting: tuple[concurrent.futures.Future, str, bool] | None = None
        self._show = show
        self._apps = AppNames()  # what the driver's numbers and ids of apps stand for
        # The driver session (AppNames.session), when the step last allowed lists the apps: its result is read for them.
        self._listing: int | None = None
        self._shown: str | None = None  # the app last brought forward, its name with case ignored
        self._commands = (CommandInput(runs_commands, self.scrub, lambda number: self._labels.words(number))
                          if runs_commands is not None else None)
        self.keep_names_of(self._labels, self._apps)
        self._look: Callable[[str], Awaitable[Any]] | None = None  # a read of the bridge's own: see ``reads_with``
        self._renewed: Callable[[], None] = lambda: None
        self._apps_read: asyncio.Task | None = None  # the read of which apps run commands, on after its step gave up
        self._not_run_in_a_row = 0
        self._undone: list[_Undone] = []  # steps not run (``_not_run``)
        self._apps_read_at = 0.0  # when the last read of them began
        self._agreed_paste: tuple[str, str, tuple[int, int]] | None = None  # see ``agreed_paste``

    async def __call__(
        self,
        title: str,
        code: str,
        *,
        risky: bool = False,
        always_ask: bool = False,
        repeat: Agreement | None = None,
        probe: bool = False,
        preview: str | None = None,
        screen_text: list[str] | None = None,
        target: str | None = None,
        quick: bool = False,
        bridge_owned: bool = False,
        names: dict | None = None,
    ) -> str | None:
        """Why this call may not run, told to the model, or None once it may.

        ``risky`` is the caller's own word that the step is hard to take back (run_plan marks such
        steps); the gate then asks as it does for a risky title. ``always_ask`` asks even with
        confirmations off: repeated clicking holds your mouse and keyboard for a while, once agreed.

        ``repeat`` is the ``Agreement`` for repeated clicking. Asked about with ``always_ask``, a yes
        records it; later clicks it covers (its app and window, inside its area, within its count and time) are
        not asked about again, and everything else applies as to any step: the gate's mode and scope,
        a pause, your hands, and the note of the step that takes over, so its input is not taken for
        input nobody asked about. A click it does not cover is not run, the one asked about included.
        The agreement ends with any pause or stop, even one waited out inside this call, a new
        instruction (``revoke_all``), the caller's ``revoke``, and the task. ``probe`` only asks the gate whether the code could run at all
        (mode and scope), without asking you, waiting, or noting anything.

        ``quick`` is run_plan's word that it wrote this click itself, whose picture nobody looks at: only
        ``quick_element_click`` may then say observe= or settle=. It changes nothing else: the step is judged, asked about
        and noted as any other.

        ``preview`` (with ``screen_text``, the text read from the window, and ``target``, the
        assistant's own words for what it clicks) is shown with the question, apart from it. A question
        that has one is never asked without it: not when it is not a usable picture, not when the text
        or the target break their limits as they will be sent (after the scrub, which can lengthen them),
        and not when the overlay cannot show it (``pictures``).

        ``names``: what earlier calls of this driver session left in names (app_bindings), to find the element numbers
        that this call does not write itself.
        """
        shown = None
        if preview is not None or screen_text is not None or target is not None:
            if not sendable(preview, screen_text, target, self.scrub):
                return PICTURE_NOT_MADE
            if not self.pictures:
                return PICTURE_NOT_SHOWN
            shown = {"preview": preview, **({"screen_text": screen_text} if screen_text is not None else {}),
                     **({"target": target} if target is not None else {})}
        taking_over = takes_over_input(code) or (self._missed and is_input(code))
        if probe:
            match self._gate.check(title, code, taking_over, risky=risky, always_ask=always_ask,
                                        kept=self._kept.used_by(code)):
                case OutOfScope(note=note):
                    return note
                case Decision.REFUSE:
                    return NOT_RUN[self._gate.mode]
            return None
        self._agreed_paste = None
        if self.outcome and (why := self._refused(self.outcome, title, code)):
            return why
        if self.outcome and (question := self.outcome.question(title, self.save.sure_path if self.save else "")):
            always_ask, title = True, question
        if self.save and (why := self.save.refusal(code)):
            return why
        own = repeat is not None or bridge_owned or (quick and quick_element_click(code))
        bridge_only = None if own else bridge_only_note(code)
        if bridge_only is not None:
            # Only openSkydive's own calls may say observe= or settle=: the repeated clicking's clicks
            # (``agreed_click``), Instant's steps, and run_plan's quick clicks.
            return bridge_only
        withdrawn = self._confirmations.withdrawals  # a new instruction from here on: this call was planned before it
        await self._noted()  # where the last step left the front app is in before anything this call decides
        await self._arbiter.admit()
        if self._confirmations.withdrawals != withdrawn:
            return STEERED_NOTE
        agreed = repeat is not None and not always_ask
        if repeat is not None and not repeat.covers(code):
            return REPEAT_ENDED
        if agreed and not self._agreed(repeat):
            return REPEAT_ENDED
        continuing = continues_drag(code, self._drags)  # the same drag, asked about when it began
        taking_over = takes_over_input(code) or (self._missed and is_input(code) and not continuing)
        looked_at = self.holds
        self._renewed()
        reading, command = await self._runs_command(code) if repeat is None or always_ask else (None, None)
        if self.holds != looked_at:
            return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
        untold, command = (command, None) if isinstance(command, str) else (None, command)
        numbers = element_numbers(code, names)
        read = reading or CodeApps().read(code, self._app_name)
        going, keyboard = self._keys_go(read)
        risky = risky or any(map(SECRET.search, self._typed_into(going, numbers.possible)))
        apps = self._apps_of(code, names)
        decision = self._gate.check(title, code, taking_over, risky=risky,
                                    label=self._labels.to_ask_about(code, numbers.possible, apps),
                                    always_ask=always_ask or command is not None, kept=self._kept.used_by(code))
        if command is not None and decision is Decision.ALLOW:
            decision = Decision.CONFIRM  # a method kept by an earlier call (``send("ls")``): no input by its words
        match decision:
            case OutOfScope(note=note):
                return note
            case Decision.REFUSE:
                self._on_refused(title, code)
                return NOT_RUN[self._gate.mode]
        if untold is not None:
            return self._not_run(title, reading, untold)
        if decision is Decision.ALLOW and repeat is None and self._gate.check(
                title, code, risky=True, kept=self._kept.used_by(code)) is Decision.CONFIRM:
            asked_at = self.holds
            answered = await self._answers(code, numbers, read, going)
            if self._confirmations.withdrawals != withdrawn:
                return STEERED_NOTE
            if asked_at != self.holds:
                return INTERRUPTED  # paused while the dialog was read: it may say something else by now
            if isinstance(answered, str):
                return self._not_run(title, reading, answered)
            if answered:
                decision = Decision.CONFIRM
        if decision is Decision.ALLOW and not numbers.known and self._gate.check(
                title, code, taking_over, label=self._labels.asked_about(apps),
                kept=self._kept.used_by(code)) is Decision.CONFIRM:
            return WRITE_THE_NUMBER  # it may be one of those buttons, and a question could not say which
        if agreed and decision is Decision.CONFIRM:
            decision = Decision.ALLOW  # asked when the repeated clicking began
        keys = keys_to_front(code)  # through computer only: App and Element input is never held to the aim rule
        aimed_here = aims_its_keys(code)
        if taking_over and self._user_app is None:
            self._user_app = self._front()
        if keys and not aimed_here and not self._aimed:
            return self._keys_not_run(self._front())
        asked = decision is Decision.CONFIRM
        if asked and self._labels.in_menu(code, numbers.exact):
            return MENU_CLOSES  # answering the card closes the menu: the item would be pressed on a menu gone
        # A pause while the question is open invalidates the action, even if a
        # yes and a quick resume both arrive before the waiting task wakes.
        asked_at = self.holds
        question = title if command is None else self._command_question(title, command, shown)
        if command is not None:
            shown = {**(shown or {}), "whole": True}  # the overlay allows it only once all of it was on screen
        if asked and not await self._ask(question, taking_over, keys and not aimed_here, shown):
            return NOT_RUN[self._gate.mode]
        await self._arbiter.admit()
        if asked and asked_at != self.holds:
            return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
        if self.counts_as_input(code) and (taking_over or continuing or not self._hands_only_taking_over):
            await self._hands_off_first()
        if self._confirmations.withdrawals != withdrawn:
            return STEERED_NOTE  # a new instruction came while it waited (a pause, your hands): it never runs
        if agreed and not (self._agreed(repeat) and repeat.covers(code)):
            return REPEAT_ENDED  # paused, stopped or revoked while it waited: the agreement does not outlast that
        # Handing back focus and Esc can both yield to the microphone. Even a quick
        # pause/resume invalidates the target we just checked.
        self._admission = (self.holds, withdrawn)
        await self._show_app(code)  # a pause or new instruction while it is brought forward: before_dispatch stops it
        if keys and not aimed_here and not await self._in_front(self._keys_go_to, settle=asked):
            return self._keys_not_run(self._front(), moved=True)
        # A click, scroll or drag at a point lands on whatever is there: after a question, the bar may have
        # handed the focus to another app.
        if asked and self._agent_app is not None and points_at_screen(code):
            if not await self._in_front(self._agent_app, settle=True):
                return self._pointer_not_run(self._front())
        # An app may have opened a command line while a question or a pause was waited out: look once more.
        if reading is not None and command is None and time.monotonic() - self._apps_read_at > LOOK_AGAIN_S:
            opened = (await self._runs_command(code))[1]
            if note := self.before_dispatch():
                return note  # paused or steered while the apps were read: asking anew would take the step as a new one
            if isinstance(opened, str):
                self.before_dispatch(cancelled=True)  # not sent: give back what the wait took
                return self._not_run(title, reading, opened)
            if opened is not None:
                return await self.__call__(title, code, risky=risky, always_ask=always_ask, repeat=repeat,
                                           preview=preview, screen_text=screen_text, target=target, quick=quick,
                                           names=names)
        await self._make_way(code, taking_over or continuing, repeat)
        if note := self.before_dispatch():
            return note
        self._step = code if taking_over or continuing else None
        self._step_repeats = agreed
        self._drags |= drags_held(code) if taking_over else set()
        self._kept.allow(StoredStep(code, self._labels.of(code), self.outcome))
        self._keyboard = keyboard
        self._on_allowed(title, code)
        if reading is not None:
            self._commands.allowed(reading, command, self._moment)
            if self._commands.sends(reading):
                self._ran_after(title, reading)
        if asked and command is not None and (text := self._shown_paste(code, reading, command)) is not None:
            self._agreed_paste = code, text, self._moment
        self._listing = self._apps.session if _lists_apps(code) else None
        if repeat is not None:
            if always_ask:
                self._repeats[id(repeat)] = (repeat, self.holds)
            else:
                repeat.used += 1
        return None

    @property
    def _moment(self) -> tuple[int, int]:
        """The same until the run is held or gets a new instruction."""
        return self.holds, self._confirmations.withdrawals

    def agreed_paste(self, code: str) -> str | None:
        """The text of several lines that this step pastes into an app that runs commands, when the person saw all of
        it and said yes. The driver pastes several lines into a terminal only with this word (patch 0047). It decides
        nothing about what is asked, and ends with the next step, a pause, a stop or a new instruction."""
        if self._agreed_paste is None or self._agreed_paste[0] != code or self._agreed_paste[2] != self._moment:
            return None
        return self._agreed_paste[1]

    def _shown_paste(self, code: str, reading: Reading, command: Found) -> str | None:
        """The step's one paste, if the question showed exactly that text and the app, and the step does it once and
        types nothing that the question could not show (which may be the same paste again)."""
        pastes = [site for site in reading.sites if site.method == "paste"]
        if len(pastes) != 1 or pastes[0] not in command.sites or not _straight(code):
            return None
        if any(site.method in TYPES and _shown(site) is None for site in reading.sites):
            return None
        text = pastes[0].text
        if text is None or "\n" not in text or self.scrub(text) != text:
            return None
        return text if command.question and SOME_APP not in command.question else None

    def _app_name(self, number: int) -> str | None:
        listed = self._apps.listed.get(number)
        return listed[0] if listed is not None else None

    def _apps_of(self, code: str, names: dict | None) -> set[str] | None:
        """The names of the apps this step binds, or None where one is not known."""
        found = {self._app_name(app) if isinstance(app, int) else self._apps.of(app) or app
                 for app in bound_apps(code, names) or (None,)}
        return None if None in found else {name.casefold() for name in found}

    async def _runs_command(self, code: str) -> tuple[Reading | None, Found | str | None]:
        """Where this step's input goes, and what of it an app would run as a command. A text says why that cannot be
        told, for the model: then the step is not run, and not asked about."""
        if self._commands is None:
            return None, None
        unlisted: list[int] = []
        opened = None

        def name_of(number: int) -> str | None:
            name = self._app_name(number)
            if name is None:
                unlisted.append(number)
            return name

        reading = self._commands.reading(code, name_of)
        if self._gate.mode != "act" or not self._commands.sends(reading):
            return reading, None
        try:
            if unlisted and await self._list_again(set(unlisted)):
                unlisted.clear()
                reading = self._commands.reading(code, name_of)
            apps, keys_app = await self._step_apps(reading)
            if self._look is not None and not unlisted and (app := self._commands.not_found(reading, apps, keys_app)) is not None:
                # A picture: the driver writes the model only what is new in a tree since the last one read, also by us.
                if (shown := await self._looked(f"computer.app({app!r}).read(view=\"image\")")) is None:
                    return reading, NOT_READ.format(app=app)
                self.saw(shown)
                self._commands.saw(shown, asked=app)
                opened = None if self._commands.was_open(app, apps) else app
                apps, keys_app = await self._step_apps(reading)
            if not unlisted and not self._commands.told(reading, apps, keys_app):
                # It matters now whether a terminal is open at all.
                apps, keys_app = await self._unless_held(self._read_apps(), READ_APPS_S)
            if not unlisted and self._commands.unmatched(reading, apps, keys_app) and (
                    text := await self._looked(LIST_APPS)) is not None:
                self._commands.listed((name, titles) for name, titles, _ in _apps_in(text).values())
        except TimeoutError:  # its program's file is on a network that is gone, say
            log.warning("Reading what the app of this step is took too long; the step is not run")
            return reading, APPS_NOT_READ
        command = self._commands.found(reading, apps, self._moment, keys_app)
        if command is not None and unlisted:
            return reading, NOT_LISTED.format(number=unlisted[0])
        if command is None and opened is not None and self._commands.types(reading) and not await asyncio.to_thread(
                self._commands.holds_no_console, opened):
            return reading, JUST_OPENED.format(app=opened)
        return reading, command

    def _not_run(self, title: str, reading: Reading | None, why: str) -> str:
        """``why`` for the model, and the step for the person, should the task end without it."""
        if reading is None:
            return why
        self._not_run_in_a_row += 1
        self._undone.append(_Undone(title, self._shown_in(reading), self._confirmations.withdrawals, self._commands.texts(reading)))
        return why if self._not_run_in_a_row < TOO_OFTEN else why + GIVE_UP.format(count=self._not_run_in_a_row)

    def _ran_after(self, title: str, reading: Reading) -> None:
        """A step sent input: it stands for those not run before it, but for one that was surely for another app. That one
        is done there too when it has the same title, or all of its text was typed since."""
        self._not_run_in_a_row, to = 0, self._shown_in(reading)
        texts = self._commands.texts(reading)
        left = [replace(step, texts=step.texts - texts) for step in self._undone
                if step.apps and to and not step.apps & to and step.title != title and not (step.texts and step.texts <= texts)]
        self._undone = left

    def _shown_in(self, reading: Reading) -> frozenset[str]:
        """The apps a step sends input to, by every name the driver showed them under. One it never showed may be no app."""
        return self._commands.shown_in(reading, {name.strip().lower(): titles for name, titles, _ in self._apps.listed.values()})

    def not_done(self) -> Message | None:
        """What the person is told when the task ends and a step of it was never sent. A new instruction ends the steps
        planned before it."""
        undone = [step.title for step in self._undone if step.withdrawals == self._confirmations.withdrawals]
        if not undone:
            return None
        step = instruction(undone[0])
        return Message("failed.stepNotSent", step=step) if step else Message("failed.stepNotSentPlain")

    async def _answers(self, code: str, numbers: Numbers, reading: Reading,
                       going: list[tuple[Site, Keyboard]]) -> bool | str:
        """Whether this step presses an OK, a Yes or a No that agrees to something hard to take back, or Enter where that
        does. It is what the window says around the button now, so it is read whole just before, whatever was read earlier.
        Only what still cannot be read is asked about; a text tells the model what to write instead, and nothing runs."""
        sites = reading.sites
        if not sites:
            return False  # it presses nothing: a look, a scroll, or a move of the focus
        pressed = self._labels.answers(code, numbers.possible)
        entered = []
        for site, at in going:
            if not (enters := _enters(site)) and not _is_space(site):
                continue
            # On a button, Enter and Space press that one.
            if at.sure and (buttons := [label for ref in at.refs for label in self._labels_at(ref) if _BUTTON.match(label)]):
                if any(answer(label) for label in buttons):
                    pressed.numbers.update(int(ref) for ref in at.refs if ref.isdecimal())
                    pressed.named.update(name for ref in at.refs if (name := _unquoted(ref)))
                elif any(map(risky_element, buttons)):
                    return True
            elif enters:
                entered.append(at)
        unclear = pressed.unsaid or not numbers.known
        if not (pressed.numbers or pressed.named or pressed.may_be or unclear and self._labels.any_answers()
                or any(at.refs and self._labels.any_answers() or at.risky for at in entered)):
            return False
        for name in pressed.named:
            if _pressed_after_more(code, name, going, sites):
                return ANSWER_LATER.format(name=name)
        apps = {self._name(self._front()) if app == FRONT else app.selector if isinstance(app, App) else None
                for site in sites for app in site.apps}
        if self._look is None:
            shown = dict.fromkeys(apps or {None}, await asyncio.to_thread(shown_in, self._last_read))
        elif None in apps or not apps:
            return ANSWER_APP_NOT_SAID if pressed.numbers or pressed.named or unclear else False
        else:
            shown, now = {}, ElementLabels()  # not self.saw: no step of the task showed this
            for app in apps:
                text = await self._looked(read_code(app))
                if text is None or "\nTree: full" not in text:
                    return True
                shown[app] = await asyncio.to_thread(shown_in, text)
                await asyncio.to_thread(now.saw, text)
                # The driver writes the model only what is new since the last tree read, also by us. After a picture it
                # writes the next one whole.
                await self._looked(f"computer.app({app!r}).read(view=\"image\")")
        for number in pressed.numbers:
            where = {app.selector for site in sites if str(number) in _elements_of(site)
                     for app in site.apps if isinstance(app, App)} & shown.keys() or shown.keys()
            if any(number not in shown[app] or shown[app][number].risky for app in where):
                return True
        # Where the keyboard is not known, any dialog it may be in counts.
        if any(one.enter and at.may_be_in(number, one.words)
               for at in entered for buttons in shown.values() for number, one in buttons.items()):
            return True
        for name in pressed.named | pressed.may_be:
            alike = [button for buttons in shown.values() for button in buttons.values()
                     if _name_of(button.words) == _name_of(f"button {name}")]
            if any(button.risky for button in alike):
                return True
            if name in pressed.named and not (alike if self._look else any(button.answers for button in alike)):
                return ANSWER_NOT_SEEN.format(name=name) if self._look else True
        if unclear and any(button.risky for buttons in shown.values() for button in buttons.values()):
            return WRITE_THE_NUMBER
        # Read just now, it may show something else at a number than when the step was planned.
        return self._look is not None and risky_element(now.to_ask_about(code, numbers.possible))

    def reads_with(self, look: Callable[[str], Awaitable[Any]], renewed: Callable[[], None] = lambda: None) -> None:
        """What finds out by itself which app a step means, in place of a question or of the model's next try. ``look``
        reads with the driver (it asks ``may_look`` first). ``renewed`` has the numbers dropped (AppNames.renumbered) when
        the connection began a new driver session by itself."""
        self._look, self._renewed = look, renewed

    def _labels_at(self, ref: str) -> list[str]:
        """What an element shows that the code gives by its number or its text."""
        name = _unquoted(ref)
        return self._labels.words(int(ref)) if ref.isdecimal() else self._labels.with_name(name) if name else []

    async def _looked(self, code: str) -> str | None:
        """What this read shows, or None when it could not be made."""
        if self._look is None:
            return None
        try:
            reply = await self._unless_held(self._look(code))
        except Exception:  # noqa: BLE001 - the step is judged by what is known without it
            log.warning("Could not look up which app a step means", exc_info=True)
            return None
        return reply.text if getattr(reply, "ok", False) else None

    async def _unless_held(self, work: Awaitable[Any], limit: float | None = None) -> Any:
        """What this work of the check gives, unless the run is paused or stopped meanwhile: then it is let go at once."""
        work, held = asyncio.ensure_future(work), asyncio.ensure_future(self._arbiter.held())
        try:
            await asyncio.wait({work, held}, timeout=limit, return_when=asyncio.FIRST_COMPLETED)
            if not work.done():
                raise TimeoutError
            return work.result()
        finally:
            held.cancel()
            work.cancel()

    async def _list_again(self, numbers: set[int]) -> bool:
        """List the apps, for numbers this task has no app for. The input goes to the app that has the number now, and
        that is judged. Only where it still is the app the model was told of, if it was: after a reset of the driver a
        number may be another app's."""
        session, before = self._apps.session, self._apps.listed
        if (text := await self._looked(LIST_APPS)) is None:
            return False
        self._list(text, session)
        now = {number: (self._app_name(number) or "").strip().lower() for number in numbers}
        if all(name and self._apps.told(number) in (None, name) for number, name in now.items()):
            return True
        if session == self._apps.session:
            self._apps.listed = before
        return False

    async def _step_apps(self, reading: Reading) -> tuple[Apps, str | None]:
        """The apps this step names, and the app keys go to."""
        if not self._commands.reads_one:
            return await self._unless_held(self._read_apps(), READ_APPS_S)

        self._apps_read_at = time.monotonic()

        def read() -> tuple[Apps, str | None]:
            keys_app = self._name(self._keys_go_to)
            return self._commands.apps(reading, keys_app), keys_app

        return await self._unless_held(asyncio.to_thread(read), READ_APPS_S)

    async def _read_apps(self) -> tuple[Apps, str | None]:
        """All open apps, and the app keys go to. One read at a time, which goes on when its step gives up: what it
        found out about each program is kept, so the next one is quicker."""
        if self._apps_read is not None and not self._apps_read.done():
            await asyncio.shield(self._apps_read)  # begun for an earlier step: too old by now, but the next is quick
        self._apps_read_at = time.monotonic()
        self._apps_read = asyncio.create_task(asyncio.to_thread(
            lambda: (self._commands.apps(), self._name(self._keys_go_to))))
        return await asyncio.shield(self._apps_read)

    def _warm_apps(self) -> None:
        """Begin the first such read, the slow one, while nothing waits for it yet: before the model's first step."""
        if self._commands is not None and self._gate.mode == "act" and self._apps_read is None:
            self._apps_read = asyncio.create_task(asyncio.to_thread(lambda: (self._commands.apps(), None)))

    def _command_question(self, title: str, command: Found, shown: dict | None) -> str:
        """The question's words: the command itself, not the model's title for it. What the step was to be asked about
        anyway (an overwrite, repeated clicking and its picture) stays in it, and so does the title of a step that sends
        other input too: a deletion next to the command, say."""
        step = instruction(title)
        if command.question is None:
            return command.about(step)
        if not step or shown is None and not command.more and not (self.outcome and self.outcome.asking):
            return command.question
        return Message("ask.stepRuns", step=step, question=command.question)

    def code_ran(self, code: str, whole: bool) -> None:
        """This code ended in the driver's worker; ``whole``: it ran to its end, with no failure and no cut."""
        if self._commands is not None:
            self._commands.ran(code, whole)

    async def _make_way(self, code: str, shared_mouse: bool, repeat: Agreement | None) -> None:
        """The app lets go of Esc for a step that presses it, and lets the step's clicks through its bar."""
        if presses_keys(code):
            await self._run.keys.hold()
        # Repeated clicking has the bar aside for the whole agreement (``hands_busy``).
        if self._bar and shared_mouse and repeat is None:
            await self._run.bar.hold()

    @property
    def taking_over_now(self) -> bool:
        """Whether a step that took over the mouse and keyboard runs, or ended within TAKEOVER_TAIL_S."""
        return self._step is not None or time.monotonic() < self._takeover_until

    def before_dispatch(self, *, cancelled: bool = False) -> str | None:
        """Check the current step again after the last wait, immediately before sending it."""
        epoch, withdrawn = self._admission
        steered = withdrawn != self._confirmations.withdrawals
        if not cancelled and not steered and self._arbiter.free and self.holds == epoch:
            return None
        # No tool result will arrive to return Esc for a step we never dispatched.
        self._run.step_over()
        self._step = None
        self._drags.clear()
        if self._give_back_after_step:
            self.give_back()
        return STEERED_NOTE if steered else INTERRUPTED

    @property
    def looks_only(self) -> bool:
        """Whether nothing this run does may click or type: Dry run and Guide."""
        return self._gate.mode != "act"

    def keep_names_in(self, kept: KeptNames) -> None:
        """The driver's worker that runs this run's steps: its names outlive the run when its reset is not confirmed."""
        self._kept = kept
        if self._commands is not None:
            self._commands.left_before(kept.may_send)

    def keep_names_of(self, labels: ElementLabels, apps: AppNames) -> None:
        """What elements and apps are, kept with the driver's numbers (IdLedger): a number read in an earlier task still
        names the same one, so a button read then is asked about now, and an app that is no terminal is not."""
        self._labels, self._apps = labels, apps
        if self._commands is not None:
            self._commands.names = apps

    def _refused(self, outcome: TaskOutcome, title: str, code: str) -> str | None:
        """What the check says of a step, and, when it may use stored input, of each step that stored some under other words."""
        asking: list[str] = []
        for step in self._kept.stored if self._kept.used_by(code) else []:
            if step.check is not outcome:
                if why := outcome.refusal(step.code, step.labels):
                    return f"{why} For another control, name the control again in the same step."
                asking += outcome.asking
        why = outcome.refusal(code, self._labels.of(code), title)
        outcome.asking = list(dict.fromkeys(asking + outcome.asking))
        return why

    def counts_as_input(self, code: str) -> bool:
        """Whether this step may send input, by its own code or by a name that an earlier step left."""
        return is_input(code) or self._kept.used_by(code)

    def _keys_go(self, reading: Reading) -> tuple[list[tuple[Site, Keyboard]], Keyboard]:
        """Where the keyboard is at each input of this step that types or presses a key, and after the step."""
        # The code may move the keyboard by itself, or close a window: then a dialog is judged wherever it is.
        at, going = Keyboard(risky=True) if reading.refocuses else self._keyboard, []
        for site in sorted(reading.sites, key=lambda site: site.place):
            refs = frozenset(_elements_of(site))
            apps = names(app.selector for app in site.apps if isinstance(app, App) and ":" not in app.selector)
            if site.method in TYPES:
                if refs or at.apps and apps and not at.apps & apps:
                    at = Keyboard(refs, apps, bool(refs))
                if site.method != "press_key":
                    at = at._replace(apps=at.apps or apps, risky=bool(site.text) and risky_words(site.text))
                going.append((site, at))
                if site.method == "press_key" and site.text is not None and len(site.text) != 1 and chord(site.text) not in EDITS:
                    at = at._replace(sure=False)  # Tab goes to another field, but not to another dialog
            elif site.method not in ("scroll", "set_value"):
                at = Keyboard(refs, apps, True) if refs and site.method == "click" else Keyboard()
        return going, Keyboard(risky=True) if reading.refocuses else at

    def _typed_into(self, going: list[tuple[Site, Keyboard]], possible: Iterable[int] = ()) -> list[str]:
        """What the fields this types into are, by their labels as last seen."""
        fields = []
        for site, at in going:
            if at.sure and (site.method != "press_key" or site.text is None or len(site.text) == 1):
                for ref in at.refs:
                    # A name of the code's may stand for any number the code has.
                    numbers = [int(ref)] if ref.isdecimal() else possible if ref.isidentifier() else ()
                    fields += map(self._labels.now, numbers)
        return fields

    def counts_as_drag(self, code: str) -> bool:
        """Whether this step may drag, by its own code or by a name left when an earlier step kept a drag for later."""
        return may_drag(code) or (any(may_drag(step.code) for step in self._kept.stored) and self._kept.used_by(code))

    def labels_of(self, number: int) -> list[str]:
        """Every label an element number had in the trees this run has seen: what a call on it was planned on."""
        return self._labels.words(number)

    def element_around(self, number: int) -> int | None:
        """The element, a button say, last seen with this one as the text inside it."""
        return self._labels.around(number)

    def saw_element(self, result) -> None:
        """A look of the bridge's own at one element, just before a step acts on it: its words go to the labels the
        gate judges. Not to the task's result checks, which read whole windows: a read of one element, with no app
        header, would empty what they know of the app (a Calculator's keys), nor to whether it is an item of a context
        menu (MENU_CLOSES), which a read of the element alone does not show."""
        self._labels.saw(result, element=True)

    async def asks(self, title: str, code: str) -> bool:
        """Whether this step would open a question."""
        taking_over = takes_over_input(code) or (self._missed and is_input(code))
        unsure = bool(self.outcome and self.outcome.asking)
        if self._gate.check(title, code, taking_over, label=self._labels.to_ask_about(code),
                            always_ask=unsure, kept=self._kept.used_by(code)) is Decision.CONFIRM:
            return True
        reading, command = await self._runs_command(code)
        read = reading or CodeApps().read(code, self._app_name)
        return command is not None or bool(await self._answers(code, element_numbers(code), read, self._keys_go(read)[0]))

    def saw(self, result, *, added: bool = False) -> None:
        """Observe both the toolkit's results and run_plan's separate verification reads."""
        self._labels.saw(result)
        text = result_text(result)
        if "Tree: full" in text:
            self._last_read = text
        if (focus := reported_focus(text)) is not None:
            app = _APP_SHOWN.search(text)
            self._keyboard = Keyboard(frozenset({str(focus)}), names([app[1]] if app else ()), True, self._keyboard.risky)
        if self.app_request:
            self.app_blocker = app_blocker(self.app_request, result)
        if self._commands is not None:
            self._commands.saw(result_text(result))
        if self.outcome:
            self.outcome.saw(result, added=added)
        if self.save is not None:
            self.save.saw(result)

    def _list(self, result: Any, session: int) -> None:
        """Note the apps the app list in this result shows, by number, unless the driver began anew since ``session``. The first line for a number counts: text
        further on (a window title, say) cannot rename it."""
        if session == self._apps.session and (listed := _apps_in(result_text(result))):
            self._apps.listed = listed

    def _app_of(self, code: str) -> tuple[str, tuple[str, ...]] | None:
        """The app the code binds first and its window titles: by number, as the last app list showed it; or by name.
        None for an app with no window to show, or one the gate's scope would not let a look reach (Private mode)."""
        bound = _bound_app(code)
        if isinstance(bound, int):
            listed = self._apps.listed.get(bound)
            if listed is None or listed[2] == 0:
                return None
            name, titles = listed[0], listed[1]
        elif isinstance(bound, str) and bound.strip():
            titles = next((shown for name, shown, _ in self._apps.listed.values() if name.casefold() == bound.casefold()), ())
            name = bound
        else:
            return None
        if self._gate.check("", f"computer.app({name!r}).read()") is not Decision.ALLOW:
            return None  # in Private mode, by its name only the shared app
        return name, titles

    async def _show_app(self, code: str) -> None:
        """Bring the app this step binds forward, unless it is the one last brought forward (see the class).

        Paused or stopped while it is brought forward, your app is brought back at once: the step itself is then
        stopped by ``before_dispatch``."""
        if self._show is None:
            return
        app = self._app_of(code)
        if app is None or app[0].casefold() == self._shown:
            return
        held, user_unread = self.holds, self._user_app is None

        def bring() -> tuple[int | None, bool, int | None]:
            user = self._front() if user_unread else None  # your app, before the agent brought any forward
            shown = self._show(*app)
            return user, shown, self._front() if shown else None

        try:
            user, shown, left = await asyncio.to_thread(bring)
        except Exception:  # noqa: BLE001 - showing is a courtesy: a failure never stops the step
            log.warning("Bringing the task's app forward failed", exc_info=True)
            user, shown, left = None, False, None
        if user_unread and self._user_app is None:
            self._user_app = user
        steered = self._confirmations.withdrawals != self._admission[1]
        if self.holds != held or not self._arbiter.free or steered:
            # The step will not run. Your app comes back as at a Pause: not when your hands paused it (you are at
            # the desk, in the app you chose), and only if the app in front is still the one just brought there.
            if shown and self._arbiter.holder != "user_input":
                await asyncio.to_thread(self._take_back, left)
            return
        if shown:
            self._shown = app[0].casefold()
        else:
            log.info("Could not bring the task's app forward (it may not be running yet)")

    def _take_back(self, left: int | None) -> None:
        app = self._user_app
        if app is None or left is None or self._foreground is None or app == left or self._front() != left:
            return
        try:
            self._foreground.bring_back(app)
        except (OSError, ValueError):
            log.info("Could not bring your app back to the front")

    async def may_look(self, code: str) -> str | None:
        """Whether a look the bridge makes on its own, not the model's call, may run; None once it may.

        Only the run's arbiter (it waits while the run is paused) and the gate's scope (Private mode
        refuses what reaches past the shared app). Unlike ``__call__`` it changes nothing this keeps
        about the steps: a look between a step's yes and its end must not end that step's accounting.
        """
        self._warm_apps()
        await self._arbiter.admit()
        decision = self._gate.check("", code)
        if isinstance(decision, OutOfScope):
            return decision.note
        return None if decision is Decision.ALLOW else NOT_RUN[self._gate.mode]

    def _agreed(self, repeat: Agreement) -> bool:
        kept = self._repeats.get(id(repeat))
        return kept is not None and kept[0] is repeat and kept[1] == self.holds

    def revoke(self, repeat: Agreement) -> None:
        """The repeated clicking is over: its agreement covers nothing more."""
        self._repeats.pop(id(repeat), None)

    async def hands_busy(self, repeat: Agreement, seconds: float) -> str | None:
        """Before the agreement's first click: the app steps its bar aside and holds Esc as the stop key.

        None once it says it has; else why not, and the agreement is over (nothing it covers runs)."""
        if not self._agreed(repeat):
            return REPEAT_ENDED
        why = await self._run.hands.busy(repeat.id, seconds)
        if why is not None:
            self.revoke(repeat)
        return why

    def hands_free(self, repeat: Agreement) -> None:
        """The agreement's clicking is over: the app may take the bar back (once for each busy)."""
        self._run.hands.free(repeat.id)

    def user_moved(self) -> None:
        """A loop of the agent's stopped because you used the mouse or keyboard: the run pauses, as for any step."""
        if self._arbiter.signal(user_input(YOU_MOVED)):
            self.paused(by_your_input=True)

    def pressed_unasked(self, shows: str) -> None:
        """A run_plan step's press may have landed on an element that changed after its check, to something hard to
        take back (``shows``, screen text), and the user was not asked about it: the run pauses, as on Pause, with
        that as the reason, and goes on only when they resume. The app stays in front, so they can see what it did."""
        reason = Message("paused.clickedUnasked", text=repr(shows))
        if self._arbiter.signal(Signal("run_plan", Action.PAUSE, BUTTON_PRIORITY, reason)):
            self._shown = None  # as paused(): going on shows the app again. Their app is not brought back over it

    def revoke_all(self) -> None:
        """A new instruction came: every agreement for repeated clicking ends."""
        self._repeats.clear()

    async def held(self) -> str:
        """Wait until the run is paused or stopped ("pause" or "stop"): code_loop.limited cancels the call then."""
        return await self._arbiter.held()

    async def admitted(self) -> None:
        """Wait until nothing holds the run (code_loop.reset_when_held waits for the next pause after a resume)."""
        await self._arbiter.admit()

    @property
    def holds(self) -> int:
        """How many times this run has been held so far (paused, or stopped): work can tell it was."""
        return self._arbiter.epoch

    def step_ended(self, kind: str, data: Mapping[str, Any]) -> None:
        """A step is over: read where it left the front app, and note global input nobody asked about."""
        code, self._step = self._step, None
        if code is not None:
            self._takeover_until = time.monotonic() + TAKEOVER_TAIL_S
        if kind == "tool_result":
            self.saw(data.get("result"), added=data.get("added") is True)
            if self._listing is not None:
                self._list(data.get("result"), self._listing)
        if kind == "tool_cancelled" and code is not None:
            self._may_still_send = True
            return
        used = kind == "tool_result" and used_global_input(data.get("result"))
        if used and code is None:
            log.warning("A step used the mouse and keyboard but was not recognised as doing so before it ran")
            self._missed = True
        self._noted_now()  # an earlier read still going is applied first, in order
        if code is not None:  # a step the gate missed may have left the user's own choice in front: not noted
            if self._foreground is None or self._give_back_after_step or not self._step_repeats:
                self._note(self._front(), code, used)
            else:
                # A click of repeated clicking: read now, off the loop's path (a subprocess on macOS, ~6 ms). The
                # next step, the loop's next click included, waits for it in ``__call__`` before deciding anything,
                # and ``give_back`` before it compares. Any other step is read here, before this returns.
                self._noting = (_READS.submit(self._front), code, used)
        if self._give_back_after_step:
            self.give_back()

    def _note(self, front: int | None, code: str, used: bool) -> None:
        self._agent_app = front
        if used and points_globally(code):
            # Where the front app can be read, a step whose end it cannot read aims nothing.
            self._aimed = self._foreground is None or front is not None
            self._keys_go_to = front

    async def _noted(self) -> None:
        """Wait for the read of where the last step left the front app, and apply it.

        Whatever happens to the read (it fails, the pool cancels it, this call is cancelled while waiting), it is
        taken off and counts as None, as ``_front`` gives for a read that fails; a cancellation of this call goes on.
        """
        if self._noting is None:
            return
        (read, code, used), self._noting = self._noting, None
        try:
            front = await asyncio.wrap_future(read)
        except asyncio.CancelledError:
            self._note(None, code, used)
            if read.cancelled() and not _cancelling():
                return  # the pool cancelled the read, not this call: None, and this call goes on
            raise
        except Exception:  # noqa: BLE001 - as _front: an unreadable front app is None
            front = None
        self._note(front, code, used)

    def _noted_now(self) -> None:
        """As ``_noted``, from code that cannot wait: blocks until the read is in (a few ms)."""
        if self._noting is None:
            return
        (read, code, used), self._noting = self._noting, None
        try:
            front = read.result()
        except (Exception, concurrent.futures.CancelledError):  # noqa: BLE001 - failed or cancelled: None, as _front
            front = None
        self._note(front, code, used)

    def paused(self, by_your_input: bool) -> None:
        """The task is paused. On Pause, bring your app back now, or when a step that took over ends."""
        self._shown = None  # going on, the agent's app is shown again
        if by_your_input:
            return
        if self._step is not None:
            self._give_back_after_step = True
        else:
            self.give_back()

    def resumed(self) -> None:
        """Resumed before a step that took over ended: nothing waits to be brought back after it."""
        self._give_back_after_step = False

    def ended(self, stopped: bool) -> None:
        """The task is over. Stopped inside a step that took over, its input may still be going: leave the front app."""
        self._repeats.clear()
        if stopped and (self._step is not None or self._may_still_send):
            log.info("Stopped while a step used the mouse and keyboard: your app is not brought back under it")
            return
        self.give_back()

    def give_back(self) -> None:
        """Bring your app back, if the app in front is still the one the agent left there."""
        self._give_back_after_step = False
        self._noted_now()
        app, left = self._user_app, self._agent_app
        if app is None or left is None or self._foreground is None:
            return
        front = self._front()
        if front == app or front != left:
            return
        self._agent_app = app
        try:
            brought = self._foreground.bring_back(app)
        except (OSError, ValueError):
            brought = False
        if not brought:
            log.info("Could not bring your app back to the front")

    async def _in_front(self, app: int | None, *, settle: bool) -> bool:
        """Whether this app is in front for keys, bringing it forward if another is there."""
        if self._foreground is None:
            return await self._bar_let_go()  # no app can be brought back here
        if app is None:
            return False
        if settle:
            await self._settled()
            if self.before_dispatch():
                return False
        if self._front() == app:
            return True
        try:
            self._foreground.bring_back(app)
        except (OSError, ValueError):
            return False
        deadline = time.monotonic() + BRING_LIMIT
        while time.monotonic() < deadline:
            if self._front() == app:
                return True
            await asyncio.sleep(0.05)
        return self._front() == app

    async def _bar_let_go(self) -> bool:
        """Whether openSkydive's bar is not in front, within BRING_LIMIT: it gives the keyboard back only after the
        event that ends a hold or a question, and keeps it while the person types there."""
        if self._bar_in_front is None:
            return True
        try:
            async with asyncio.timeout(BRING_LIMIT):
                while self._bar_in_front():
                    await asyncio.sleep(0.05)
        except TimeoutError:
            return False
        return True

    async def _settled(self) -> None:
        """Wait until the front app has stayed the same for SETTLE seconds, at most SETTLE_LIMIT."""
        deadline = time.monotonic() + SETTLE_LIMIT
        last, since = self._front(), time.monotonic()
        while time.monotonic() < deadline and time.monotonic() - since < SETTLE:
            await asyncio.sleep(min(0.05, SETTLE))
            now = self._front()
            if now != last:
                last, since = now, time.monotonic()

    def _front(self) -> int | None:
        if self._foreground is None:
            return None
        try:
            return self._foreground.front()
        except (OSError, ValueError):
            return None

    def _name(self, app: int | None) -> str | None:
        if app is None or self._foreground is None:
            return None
        try:
            return self._foreground.name(app)
        except (OSError, ValueError):
            return None

    def _keys_not_run(self, front: int | None, *, moved: bool = False) -> str:
        """Keys the agent did not aim would go to whatever app is in front, often the user's own."""
        app = self._name(front)
        where = f"{app}, the app in front" if app else "the app in front"
        why = (
            "the app the agent clicked last is no longer in front and could not be brought back"
            if moved
            else "no global click or drag of the agent's says where they go"
        )
        return (
            f"Not run: computer.type_text, press_key and paste type into {where}, and {why}. "
            "Type through the app instead, as app.element(n).type_text(...) does, which needs no app in front. "
            "Only if that cannot work: click the field with computer.click(target=...) first, then type."
        )

    def _pointer_not_run(self, front: int | None) -> str:
        app = self._name(front)
        where = f"{app} is in front" if app else "another app is in front"
        return (
            f"Not run: {where}, not the app the agent used last, and it could not be brought back; "
            "a click, scroll or drag at a point would land on it. Use app.element(n) input, "
            "or computer.click(target=...), which brings its target forward."
        )

    async def _hands_off_first(self) -> None:
        """If you are using the mouse or keyboard, wait for Resume before the agent takes them."""
        if self._hands_off is None or not self._hands_off.user_active():
            return
        self._arbiter.signal(user_input(YOU_MOVED))
        await self._arbiter.admit()

    async def _ask(self, title: str, taking_over: bool, keys: bool, shown: dict | None = None) -> bool:
        request_id, answer = self._confirmations.open()
        outcome, withdrawn = self.outcome, self._confirmations.withdrawals
        if taking_over:
            into = self._name(self._keys_go_to) if keys else None
            question, allow = take_over_question(title, into), TAKE_OVER_ALLOW
        else:
            question, allow = question_for(title), allow_label(title)
        self._run.say("confirm", id=request_id, question=question, allow=allow, **(shown or {}))
        try:
            yes = await answer
            if outcome and self._confirmations.withdrawals == withdrawn:  # a withdrawn question has no answer
                outcome.answered(yes)
            return yes
        except asyncio.CancelledError:
            # Given up by whoever asked (a plan out of time) or by a stop. The answer is no longer
            # awaited; while the run goes on, the bar leaves the question for "thinking".
            if not self._run.ended:
                self._run.say("thinking")
            raise
