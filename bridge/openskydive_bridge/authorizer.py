"""Answers the agent's question before each tool call: may this run?"""

import ast
import asyncio
import concurrent.futures
import functools
import logging
import ntpath
import os
import re
import sys
import threading
import time
import unicodedata
from dataclasses import KW_ONLY, dataclass, field, replace
from typing import Any, Awaitable, Callable, Mapping
from uuid import uuid4

from . import computer_lock, driver_patches, foreground
from .arbiter import BUTTON_PRIORITY, Action, Arbiter, Signal, user_input
from .chords import (
    DELETE_FOR_GOOD, IN_FINDER, RISKY_CHORDS, Pressed, app_shortcut, deletes_in_finder, normalize_chord, read_keys,
    refused_with_other_code, shown_chord,
)
from .confirmation import AFTER_NO, PLAIN_ALLOW, STEERED_NOTE, TAKE_OVER_ALLOW, Confirmations, allow_for, instruction, naming_keys, question_for, take_over_question
from .foreground import Foreground, Shower, Wanted, while_wanted
from .messages import Message
from .gate import (
    Decision,
    Gate,
    OutOfScope,
    _role_and_name,
    aims_its_keys,
    continues_drag,
    drags_held,
    is_input,
    keys_to_front,
    needs_confirmation,
    points_at_screen,
    points_globally,
    presses_keys,
    takes_over_input,
    used_global_input,
)
from .closed_last import ClosedLast
from .code_apps import App, CodeApps, Reading, Site
from .element_labels import ElementLabels, apps_read, did_nothing, result_text
from .element_numbers import Numbers, element_numbers
from .first_look import running_apps
from .given_password import Field, _of_system, fits, given as gave, names_of, no, sign_in_field, typed_text, wanted, window_question, words_question
from .id_ledger import apps_of
from .hands_off import OWN_SLACK, HandsOff, may_drag
from .kept_names import KeptNames, StoredStep
from .task_outcome import TaskOutcome, app_blocker, recovery_dialog
from .textedit_save import TextEditSave
from .app_question import LEFT, REPLACE, AppQuestion
from . import classic_menu, delete_item, delete_worker, replace_question
from .ask_first import AskFirst, Step, described
from .refused import Refused
from .plan_steps import WINDOW_GONE, app_handle, read_code
from .read_ahead import ahead
from .undo_log import UndoLog
from .window_close import (
    NO_CLOSE,
    ONLY_IF_ALL,
    ONLY_ONE,
    THE_LATEST,
    WINDOWS_CHANGED,
    ClosedWindows,
    Named,
    WindowClose,
    closes_by_key,
    list_windows,
    named_windows,
    same_windows,
    window_close,
    windows_in,
)
from .quoted_text import unquoted
from .redact import Redactor
from .restart import LIST_NAMES
from .secret_fields import SecretFields, Typed, TypedSecrets
from .typed_password import NOT_CONFIRMED, TypedPassword
from .run import Run
from .app_bindings import bound_apps
from .app_names import AppNames, Listed
from .runs_commands import TYPES, Apps, CommandInput, Found, Reader, _only_reads, _shown, _straight, chord, plain
from .runs_commands_fixed import WINDOWS_GLOBAL_KEYS

YOU_MOVED = Message("paused.byHands")

# Background mode: how long after a takeover step your mouse and keyboard still pause the task. While the step runs,
# HandsOff counts all input as the agent's own (up to OWN_SLACK past its end), so input of yours during the step is
# seen only as it goes on after it: this second past the slack is when (review, 2026-12-21).
TAKEOVER_TAIL_S = OWN_SLACK + 1.0

# One thread for the reads of the front app a step left (``Authorizer.step_ended``): they stay in order.
_READS = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="front-app")


# What the Windows driver's receipt says of a key it pressed on the person's keyboard for the one window it was meant for,
# after it checked that this window is in front (driver patch 0069).
CHECKED_KEYS = "SendInput to the checked window in front"


def _without_checked_keys(result: Any) -> Any:
    """The result without the receipts of such keys: they went to the app the step named, as the gate had read it."""
    if isinstance(result, dict):
        if result.get("mechanism") == CHECKED_KEYS and result.get("device") == "keyboard":
            return None
        return {name: _without_checked_keys(value) for name, value in result.items()}
    if isinstance(result, (list, tuple)):
        return [_without_checked_keys(value) for value in result]
    return result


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
NOT_SEEN = ("Not run: openSkydive could not read the app {app!r}, so it cannot tell whether this types into a field for a "
            "password or a code. Nothing was sent. Open the app or read it in a call of its own, then type in the next one. "
            "If it cannot be read, tell the user which step was not done and why.")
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


def _shortcut_window(chord: str) -> tuple[str, str] | None:
    """The window in front, for a shortcut. One that closes a window needs an app's: on the desktop or the taskbar it
    would offer to shut the computer down."""
    return foreground.shortcut_window(True) if closes_by_key(chord) else foreground.shortcut_window()


_FINDER = frozenset({"finder", "访达", "com.apple.finder"})


def _for_good(pressed: Pressed, reading: Reading | None) -> bool:
    """Whether this step presses a key that deletes for good, in the app that gets it."""
    return not DELETE_FOR_GOOD.isdisjoint(pressed.known) or _past_the_trash(reading)


def _past_the_trash(reading: Reading | None) -> bool:
    """Whether this step's own text shows a key that deletes past the Trash, and the Finder may get it."""
    return reading is not None and any(
        site.method == "press_key" and site.text is not None and deletes_in_finder(site.text)
        and not (site.apps and all(isinstance(app, App) and plain(app.selector).rsplit("/", 1)[-1] not in _FINDER for app in site.apps))
        for site in reading.sites)


# Letters and symbols by category that draw nothing: a Braille cell, fillers of Hangul, blank hieroglyphs, a notehead.
_DRAWN_EMPTY = "\u2800\u3164\u115f\u1160\uffa0\U00013441\U00013442\U0001d159"


def _shows(line: str) -> bool:
    """Whether a person sees anything of this line. An accent, a space or a control character alone does not count."""
    return any(unicodedata.category(c)[0] not in "CMZ" and c not in _DRAWN_EMPTY for c in line)


def _all_told(command: Found, reading: Reading) -> bool:
    """Whether all that a step runs as a command can be read in the step itself, so that the model's word on it is about
    that command: every input goes there, once and in order, its text is written out, and it is more than a key alone
    or a first line that shows nothing, which run what stands there already."""
    if not all(site.method in TYPES and _shown(site) is not None for site in command.sites):
        return False
    typed = next((site.text or "" for site in command.sites if site.method != "press_key"), "")
    return (command.question is not None and not command.unsure and not command.more and _straight(reading)
            and _shows(re.split(r"[\r\n]", typed)[0]))


@ahead
def _apps_in(text: str) -> dict[int, tuple[str, tuple[str, ...], int | None]]:
    """The apps an app list shows, by number: name, window titles, and how many windows (None: not said)."""
    listed: dict[int, tuple[str, tuple[str, ...], int | None]] = {}
    for number, name, count, titles in _LISTED.findall(text):
        name = unquoted(name)
        if name and int(number) not in listed:
            shown = tuple(t for t in (unquoted(q) for q in _TITLE.findall(titles)) if t)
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


def _lists_apps(code: str) -> bool:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    return any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
               and node.func.attr == "list_apps" for node in ast.walk(tree))


def not_in_front_note(bound: int | str) -> str:
    """What the model is told when the window of the app its code binds (``computer.app(bound)``) stayed where it was. It
    names the app only as that code does, and comes after the result: how a result begins says whether its step failed."""
    return (f"The window of computer.app({bound!r}) was not brought to the front: it may still be behind another window. "
            "This is only about which window the user sees; the result above stands. Do not say the window is in front "
            "unless a result shows it.")


NOT_RUN = {
    "act": f"Not run: the user said no. {AFTER_NO}",
    "dry": "Not run: this is a dry run. The step was added to the plan shown to the user.",
    "guide": "Not run: the user is being guided. The step was shown to the user to do themselves.",
}


# The person answers the ask-first card with a click on it, which closes any context menu open in the app: the item
# would then be pressed on a menu gone (v8.1 test 12-21: Notes' "删除", asked about twice, the note left).
MENU_CLOSES = ("Not run: this is an item of a context menu, and a context menu closes when the user answers the "
               "ask-first card. Use the menu bar or a keyboard shortcut for this step.")
MENU_MAY_CLOSE = MENU_CLOSES + (" If the menu is closed already, press Escape first. If that would close a window "
                                "that has opened since, click there by element number, or first click something there that asks nothing.")
_RIGHT_CLICK = re.compile(r"ClickOption\([^()\n]*[\"']right[\"']")
_LETS_GO = re.compile(r"^\w+\.release\(\)[ \t]*$", re.M)  # of a drag
_ESCAPE = re.compile(r"['\"]esc(?:ape)?['\"]", re.I)
_A_MENU = re.compile(r"^(?:Menu|Popup) (?:for window\b|source \d+:)(?![^\n]*\(main\b)", re.M)
_A_CHILD = re.compile(r'^Window \d+: "(?:[^"\\\n]|\\.)*" \((?![^()\n]*\bmodal\b)[^()\n]*\bparent=\d', re.M)
_TREE_SHOWN = re.compile(r"^Tree: (?:full|diff|unchanged)", re.M)
_AT_A_POINT = re.compile(r"\.click\([^\n]*\bat\s*=")
WRITE_THE_NUMBER = ("Not run: this call does not say which elements it acts on (their numbers come from the screen's text "
                    "or from an earlier call), and the app shows buttons the user must be asked about. Write each "
                    "element's number in this call, as in app.element(12).click().")
REPEAT_ENDED = ("Not run: the repeated clicking the user agreed to has ended (a pause, a stop, a new "
                "instruction, its limits, or a click it does not cover); it is not asked about again here.")
# Normal mode only.
THEIRS_TO_TYPE = ("Not run: this types into a field for a password or a code. Only a password that the user gave in this task, "
                  "word for word, for the app they named or the website whose address they gave, is typed for them, by one "
                  "type_text call with the field's number and nothing else in the step. A code, a payment password and one for "
                  "the computer itself never are. If this is not such a password, end here and ask the user to type it, then to "
                  "tell you to go on.")
NOT_THE_WINDOW = ("Not run: this is not the window of the app or website that the user gave the password for. Do not type it here. "
                  "Look at the user's words again, find or open the app or website they named, read it, and type the password into its "
                  "field there. If they named none or it cannot be found, end here and ask the user to type it, then to tell you to go on.")
# Safe mode only.
THEIRS_UNLESS_ASKED = ("Not run: this types into a field for a password or a code. Only a password to sign in to an app or a website is "
                       "typed for the user, who is asked first, by one type_text call with the field's number and nothing else in "
                       "the step. A code, a PIN, a payment password and one for the computer itself never are, nor is one whose "
                       "window may be for something else. If this step is not such a call, or was one already, end here and ask the "
                       "user to type it, then to tell you to go on.")
NAME_THE_FIELD = ("Not run: the app shows a field for a password or a code, and this call does not say which field the "
                  "keys go to. Read the app again and name the field's number in the call, "
                  "with no Tab or new line inside the text. A password or a code that the user did not give for it is theirs to type.")
# In Normal mode, where the installed driver does not check the keys it sends (patch 0071).
WRITE_THE_KEY = ('Not run: this call does not show which key it presses. Write each key out in the call, such as '
                 'app.press_key("Tab"), with no variable, loop or method kept from an earlier call.')
SHORTCUT_REFUSED = "The approved window must be in front. No shortcut was sent. Use its menu or button."
SHORTCUT_WITHHELD = ("Not run: openSkydive presses no shortcut in a terminal, a developer tool with a terminal pane open, a remote desktop, "
                     "a virtual machine, a Windows prompt for a password or a permission, or a program it cannot identify. Nothing was sent. "
                     "Use a menu or a button there, or leave this step to the user.")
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

# Which check gave a note, for the run log: its name alone, since a note may have the name of an app.
NOT_RUN_WHY = {
    "only_one": ONLY_ONE, "closes_several": ONLY_IF_ALL, "not_the_latest": THE_LATEST, "windows_changed": WINDOWS_CHANGED,
    "declined": NOT_RUN["act"], "dry_run": NOT_RUN["dry"], "guided": NOT_RUN["guide"],
    "steered": STEERED_NOTE, "interrupted": INTERRUPTED, "repeat_ended": REPEAT_ENDED,
    "shortcut_refused": SHORTCUT_REFUSED, "shortcut_withheld": SHORTCUT_WITHHELD, "key_not_written": WRITE_THE_KEY,
    "number_not_written": WRITE_THE_NUMBER, "menu_closes": MENU_CLOSES,
    "menu_open": classic_menu.MENU_OPEN, "menu_may_open": classic_menu.MENU_MAY_OPEN, "menu_not_read": classic_menu.MENU_NOT_READ,
    "apps_not_read": APPS_NOT_READ, "app_not_read": NOT_READ, "app_not_seen": NOT_SEEN, "app_not_listed": NOT_LISTED,
    "password_not_confirmed": NOT_CONFIRMED, "bridge_only": BRIDGE_ONLY_NOTE, "not_spelled_out": SPELL_OUT_NOTE,
}
_WHY = {name: re.compile(".*?".join(map(re.escape, re.split(r"\{[^{}]*\}", note))), re.S) for name, note in NOT_RUN_WHY.items()}


def why_not_run(note: str | None) -> str:
    """The name of the check that gave this note; "other" for one that is not listed, "" for none."""
    return "" if note is None else next((name for name, written in _WHY.items() if written.match(note)), "other")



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
    # A direct key call with explicit options is independent of e.g. methodcaller("focus")
    # elsewhere in the script. Let the file-name guard diagnose that focus change.
    if "press_key" in words and (unread or indirect):
        direct = {node.func for node in nodes if isinstance(node, ast.Call)}
        if unread or any(_word(node) == "press_key" and node not in direct for node in nodes):
            return SPELL_OUT_NOTE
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


def quick_window_key(code: str) -> bool:
    """Only the bridge-generated, window-addressed form may omit a post-key picture."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    match tree.body:
        case [ast.Expr(value=ast.Call(
                func=ast.Attribute(value=ast.Call(
                    func=ast.Attribute(value=ast.Name(id="computer"), attr="app"),
                    args=[ast.Constant(value=app)], keywords=[]), attr="press_key"),
                args=[ast.Constant(value=key)],
                keywords=[ast.keyword(arg="window", value=ast.Constant(value=window)),
                          ast.keyword(arg="observe", value=ast.Constant(value="none"))]))]:
            return (type(app) in (str, int) and type(window) is int and window >= 0
                    and isinstance(key, str) and key.lower() in ("ctrl+s", "return", "enter"))
    return False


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


def _in_a_row(code: str) -> bool:
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    repeats = (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
    return (all(isinstance(line, (ast.Expr, ast.Assign, ast.Import)) or _only_reads(line) for line in tree.body)
            and not any(isinstance(node, repeats) for node in ast.walk(tree)))


def _closes_the_menu(code: str) -> str:
    if not _in_a_row(code) or len(apps_of(code)) != 1:
        return ""
    tree = ast.parse(code)
    calls = sorted((node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and is_input(ast.unparse(node))), key=lambda call: (call.end_lineno, call.end_col_offset))
    options = {ast.unparse(target) for line in tree.body if isinstance(line, ast.Assign) and _RIGHT_CLICK.search(ast.unparse(line.value))
               for target in line.targets}
    after: list[str] = []
    for call in calls:
        given = [ast.unparse(value) for value in (*call.args, *(word.value for word in call.keywords))]
        right = any(_RIGHT_CLICK.search(value) or value in options for value in given)
        after = [] if right else [*after, "click" if call.func.attr == "click" else
                                  "escape" if call.func.attr == "press_key" and given and _ESCAPE.fullmatch(given[0]) else ""]
    return "escape" if "escape" in after else "click" if "click" in after else ""


@dataclass(frozen=True)
class _Undone:
    """A step that was not run."""

    title: str
    apps: frozenset[str]  # those it was for
    withdrawals: int  # the count then
    texts: frozenset[str]  # what it was to type, of which nothing was typed since
    late: bool  # what its app is was not known in time


@dataclass(frozen=True)
class _Shortcut:
    chord: str
    window: tuple[str, str]

    def question(self, step: str) -> Message:
        return Message("ask.shortcut", keys=shown_chord(normalize_chord(self.chord), "win32"), app=self.window[0], step=step)


def _as_given(names: list[str]) -> list[str]:
    """Names of items as the task's model gave them: an item's own goes to a model only where the user said it."""
    return [ntpath.basename(name.rstrip("\\/")) for name in names]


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
        ``runs_commands``: reads which apps run their input as commands (runs_commands.py); in Safe mode such input is
        asked about, with the command in the question, unless the step was said to be harmless and the command can be
        shown whole. Normal mode does not ask about it. None: nothing is read (tests, --fake)."""
        self.pictures = pictures
        # The session's word that this run acts on the user's apps (Act mode): only then may the bridge open an app
        # before the model's first call (open_first.py). A dry run or a guide does nothing to an app itself.
        self.acts_on_apps = acts_on_apps
        self.scrub = scrub if scrub is not None else sent_scrub()
        self._run = run
        self._gate = gate
        self._confirmations = confirmations
        self._arbiter = arbiter
        self.dispatch_allowed: Callable[[], bool] = lambda: True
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
        self.under_way = False  # a call was let through and its end has not come (closing a window waits for it)
        self._real_keys = False  # the step that runs may press one chord on the person's keyboard (``real_keys_next``)
        self._takeover_until = float("-inf")  # the end of the tail after the last takeover step (TAKEOVER_TAIL_S)
        self._step_repeats = False  # that step is a click of repeated clicking the user agreed to
        # Global input that the gate does not see, used by a step or to be expected here: every later input step counts.
        self._missed = hands_only_taking_over and app_input_takes_over
        self.outcome: TaskOutcome | None = None
        self.save: TextEditSave | None = None
        self.app_question = AppQuestion()  # the app's own "save changes?" or "replace?", which is the user's to answer
        self.ask_first: AskFirst | None = None  # asks the model what must be asked about in both modes; set by the session
        self.undo: UndoLog | None = None  # where this run's typing is kept for an undo; set by the session
        # The user's own words for this task, as typed or said, without what the session puts around them: the
        # agent's first look (first_look.py) names the app from them. Set by the session; "" when there are none.
        self.asked_for = ""
        self.given: list[str] = []  # what the user said or typed for this task themselves, by the core's word
        self._elsewhere: set[tuple[int, str]] = set()  # the apps a given password was not for, by how much was said then
        self.first_task = False  # whether no task came before this one in its conversation; set by the session
        self.app_request = self.app_blocker = ""
        self.guard_windows = False
        self.blocked: Message | None = None
        self._menu_in: set = set()
        self._menu_before: set | None = None
        self._menu_closing = ""
        self._closed = ClosedWindows()  # by the user's latest request
        self._closing, self._closing_named = NO_CLOSE, None  # what the last step closes (``close_told``)
        self._after_close: dict[str, str] = {}  # what the model is told with that step's result
        self._own_apps = CodeApps()  # reads a step's code where no app is looked up
        self._closed_last = ClosedLast()
        self._labels = ElementLabels()  # what the trees this run read show on each element
        # The names earlier steps left that may send input: the driver's worker's own, once the agent gives it.
        self._kept = KeptNames()
        run.counts_as_input = self.counts_as_input
        run.counts_as_drag = self.counts_as_drag
        self._typed_secrets = TypedSecrets()
        self._password = TypedPassword()  # whether the one typed last is known to be whole
        self._secret_codes: set[str] = set()  # the steps that may have typed a password: never sent, now or later
        self.hides = run.hides = self._typed_secrets.hide
        self._drags: set[str] = set()  # names of drags begun through computer in a step that took over
        self._may_still_send = False  # a step that took over was cancelled: its input may still be going
        self._give_back_after_step = False  # paused with Pause while a step that took over ran
        # Repeated clicking the user agreed to: id -> (the agreement, the run's hold count then).
        self._repeats: dict[int, tuple[Agreement, int]] = {}
        # Where the step that just ended left the front app, still being read (see ``step_ended``): the read, the
        # step's code, and whether it used global input.
        self._noting: tuple[concurrent.futures.Future, str, bool] | None = None
        self._given_into: tuple[str, Callable[[], Awaitable[bool | None]]] | None = None  # the checked field: its focus, a new check
        self._show = show
        self._apps = AppNames()  # what the driver's numbers and ids of apps stand for
        # The driver session (AppNames.session), when the step last allowed lists the apps: its result is read for them.
        self._listing: int | None = None
        self._shown: str | None = None  # the app last brought forward, its name with case ignored
        self._not_in_front: dict[int | str, str] = {}  # the apps that stayed behind, and the step of each (``not_in_front``)
        self._commands = (CommandInput(runs_commands, self.scrub, lambda number: self._labels.words(number))
                          if runs_commands is not None else None)
        self.keep_names_of(self._labels, self._apps)
        self._look: Callable[[str], Awaitable[Any]] | None = None  # a read of the bridge's own: see ``reads_with``
        self._renewed: Callable[[], None] = lambda: None
        self._finds_apps = True
        self._apps_read: asyncio.Task | None = None  # the read of which apps run commands, on after its step gave up
        self._not_run_in_a_row = 0
        self._undone: list[_Undone] = []  # steps not run (``_not_run``)
        self._apps_read_at = 0.0  # when the last read of them began
        # For a step that may choose in a menu: the menus that were open as it was checked, its title and its reading.
        self._menus: tuple[frozenset[tuple[int, int]], str, Reading] | None = None
        self._secrets = SecretFields(lambda number: self._labels.words(number))
        self._agreed_paste: tuple[str, str, tuple[int, int]] | None = None  # see ``agreed_paste``
        self._driver_blocks = None if driver_patches.driver_python() else driver_patches.offers_ask_first()
        self._shortcut: tuple[str, tuple[int, int], dict[str, str]] | None = None
        self._asked_keys: tuple[str, tuple[int, int], tuple[str, ...]] | None = None  # see ``not_asked``
        self._sent_input = False  # whether a step of this task went that clicks or types: what is selected may be its doing
        self.refused = Refused()
        self._not_where_said: dict[str, list[str]] = {}  # items in another folder than the user said, by path, with the words said until then
        self._against: dict[tuple[str, ...], list[str | None]] = {}  # answers of which one keeps an item, by what was asked
        self._not_there: list[str] = []  # names it was asked to delete that no open folder has
        self.offers_delete = False  # whether the agent has the tool that deletes in File Explorer (``delete_item``)
        self.looks_in_explorer = sys.platform == "win32"  # whether a delete key there has its items looked at (``_past_the_bin``)
        self.delete_worker: Callable[[], delete_worker.DeleteWorker] = delete_worker.DeleteWorker

    async def __call__(
        self,
        title: str,
        code: str,
        *,
        risky: bool = False,
        harmless: bool = False,
        always_ask: bool = False,
        repeat: Agreement | None = None,
        probe: bool = False,
        preview: str | None = None,
        screen_text: list[str] | None = None,
        target: str | None = None,
        quick: bool = False,
        bridge_owned: bool = False,
        as_said: bool = False,
        names: dict | None = None,
    ) -> str | None:
        """Why this call may not run, told to the model, or None once it may.

        ``risky`` is the caller's own word that the step is hard to take back (run_plan marks such
        steps); the gate then asks as it does for a risky title. ``always_ask`` asks in Normal mode too (as does a step
        that ``ask_first`` finds to delete for good or to pay), except to begin repeated clicking (``repeat``): there the user's
        own words are the yes. ``harmless`` is the model's word that the step is not hard to take back: Safe mode
        then asks about a command only where the gate does, or where the question could not show all of it. Without
        that word, it asks about every command.

        ``repeat`` is the ``Agreement`` for repeated clicking. Begun with ``always_ask``, a yes
        (in Normal mode: the call itself) records it; later clicks it covers (its app and window, inside its area, within its count and time) are
        not asked about again, and everything else applies as to any step: the gate's mode and scope,
        a pause, your hands, and the note of the step that takes over, so its input is not taken for
        input nobody asked about. A click it does not cover is not run, the one asked about included.
        The agreement ends with any pause or stop, even one waited out inside this call, a new
        instruction (``revoke_all``), the caller's ``revoke``, and the task. ``probe`` only asks the gate whether the code could run at all
        (mode and scope), without asking you, waiting, or noting anything.

        ``quick`` is run_plan's word that it wrote this click or key itself, whose picture nobody looks at: only
        ``quick_element_click`` or ``quick_window_key`` may then use the corresponding bridge-only option.
        The step is judged, asked about and noted as any other.

        ``as_said``: the user said this very command and openSkydive wrote the step for it, so no model is asked what the step
        may do (``ask_first``). Every other check and question stays.

        ``preview`` (with ``screen_text``, the text read from the window, and ``target``, the
        assistant's own words for what it clicks) is shown with the question, apart from it. A question
        that has one is never asked without it: not when it is not a usable picture, not when the text
        or the target break their limits as they will be sent (after the scrub, which can lengthen them),
        and not when the overlay cannot show it (``pictures``).

        ``names``: what earlier calls of this driver session left in names (app_bindings), to find the element numbers
        that this call does not write itself.
        """
        self._closing, self._closing_named = NO_CLOSE, None
        shown = None
        if preview is not None or screen_text is not None or target is not None:
            if not sendable(preview, screen_text, target, self.scrub):
                return PICTURE_NOT_MADE
            if not self.pictures:
                return PICTURE_NOT_SHOWN
            shown = {"preview": preview, **({"screen_text": screen_text} if screen_text is not None else {}),
                     **({"target": target} if target is not None else {})}
        begins = repeat is not None and always_ask  # the repeated clicking
        always_ask = always_ask and (not begins or self._gate.safe_mode)
        taking_over = takes_over_input(code) or (self._missed and is_input(code))
        if probe:
            match self._gate.check(title, code, taking_over, risky=risky, always_ask=always_ask,
                                        kept=self._kept.used_by(code)):
                case OutOfScope(note=note):
                    return note
                case Decision.REFUSE:
                    return NOT_RUN[self._gate.mode]
            return None
        if reason := self.desktop_blocker():
            return reason
        self._agreed_paste = self._shortcut = self._menus = None
        self._typed_secrets.drop()
        if self.outcome and (why := self._refused(self.outcome, title, code)):
            return why
        if self.outcome and self._gate.safe_mode and (
                question := self.outcome.question(title, self.save.sure_path if self.save else "")):
            always_ask, title = True, question
        if self._gate.mode == "act" and (lost := self.app_question.not_theirs(
                self._labels.as_listed(code), [step.code for step in self._kept.stored] if self._kept.used_by(code) else [])):
            if not self._gate.safe_mode:
                return LEFT[lost]
            always_ask = True
        if self.save and (why := self.save.refusal(code)):
            return why
        own = repeat is not None or bridge_owned or (quick and (quick_element_click(code) or quick_window_key(code)))
        bridge_only = None if own else bridge_only_note(code)
        if bridge_only is not None:
            # Only openSkydive's own calls may say observe= or settle=: the repeated clicking's clicks
            # (``agreed_click``), Instant's steps, and run_plan's quick clicks and keys.
            return bridge_only
        if self.ask_first is not None and self.ask_first.judge is None:
            harmless = False  # the step's own word for it, and no second model is there to check it
        self.under_way = False  # a call that asks comes after the end of the one before it
        withdrawn = self._confirmations.withdrawals  # a new instruction from here on: this call was planned before it
        await self._noted()  # where the last step left the front app is in before anything this call decides
        await self._arbiter.admit()
        if self._confirmations.withdrawals != withdrawn:
            return STEERED_NOTE
        agreed = repeat is not None and not begins
        if repeat is not None and not repeat.covers(code):
            return REPEAT_ENDED
        if agreed and not self._agreed(repeat):
            return REPEAT_ENDED
        own_step = bridge_owned or (repeat is not None and not begins)  # not a step that a model chose
        continuing = continues_drag(code, self._drags)  # the same drag, asked about when it began
        taking_over = takes_over_input(code) or (self._missed and is_input(code) and not continuing)
        looked_at = self.holds
        self._renewed()
        pressed = await self._pressed(code)
        close = self._closing = await self._window_close(code)
        named = always_ask
        reading, command = await self._runs_command(code, named) if repeat is None or begins else (None, None)
        replaces, told_to, over = (False, False, None) if as_said else await self._may_replace(code, reading)
        if self.holds != looked_at:
            return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
        if over is not None and self.refused:  # whatever they said before, and however this step would do it
            try:
                refused = await self._unless_held(asyncio.to_thread(self.refused.file, over), READ_APPS_S)
            except TimeoutError:  # paused or stopped, or the disk gave no answer
                refused = True
            if self.holds != looked_at:
                return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
            if refused:
                return NOT_RUN["act"]
        untold, command = (command, None) if isinstance(command, str) else (None, command)
        if isinstance(replaces, str):
            if reading is None:  # a click repeated, whose code was judged before
                return replaces
            untold = untold or replaces
        elif replaces:
            if agreed or not self._gate.safe_mode:  # what was agreed to is to click again, not this
                return LEFT[REPLACE]
            always_ask = True
        always_ask = always_ask or told_to is None or _for_good(pressed, reading)
        numbers = element_numbers(code, names)
        apps = self._apps_of(code, names)
        asks_about = command is not None and not (harmless and _all_told(command, reading))
        not_read = self._labels.not_read(code, numbers.possible, numbers.known)
        decision = self._gate.check(title, code, taking_over, risky=any((risky, not_read, pressed.known, pressed.unread, close is not NO_CLOSE)),
                                    label=self._labels.to_ask_about(code, numbers.possible, apps),
                                    always_ask=any((always_ask, asks_about)), kept=self._kept.used_by(code))
        match decision:
            case OutOfScope(note=note):
                return note
            case Decision.REFUSE:
                self._on_refused(title, code)
                return NOT_RUN[self._gate.mode]
        on_menu = await self._on_a_menu(title, code, reading, False)
        if self.holds != looked_at:
            return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
        if on_menu is not None:
            return on_menu
        if self._password.unconfirmed and self.counts_as_input(code) and not self._secrets.only_fields(reading, numbers):
            return NOT_CONFIRMED
        if not (as_said or bridge_owned) and await self._deletes_by_key(code, apps):
            return delete_item.USE_THE_TOOL
        shortcut = await self._foreground_shortcut(code, bridge_owned)
        if isinstance(shortcut, str):
            return shortcut
        # A shortcut that closes a window is a close like any other: Normal mode does not ask about it.
        asks_keys = shortcut is not None and (close is NO_CLOSE or self._gate.safe_mode)
        if asks_keys and command is None and untold is None and not named:
            named = True  # looked up in both modes: a question says what the key would run, too
            reading, command = await self._runs_command(code, named)
            if isinstance(command, str):
                untold, command = command, None
        # Normal mode asks about any other only when it is known to be hard to take back, an app would run it as a command,
        # or another program may take it.
        if asks_about or asks_keys and (self._gate.safe_mode or pressed.known or command is not None or chord(shortcut.chord) in WINDOWS_GLOBAL_KEYS):
            decision = Decision.CONFIRM
        if untold is not None:
            return self._not_run(title, reading, untold)
        try:
            if reading is not None and (app := await self._not_readable(reading, apps, numbers)) is not None:
                return NOT_SEEN.format(app=app)
            # A said command goes at once. What only may close a window matters to a question alone (below).
            windows = await self._windows(NO_CLOSE if as_said and not self._gate.safe_mode else close, self._gate.safe_mode)
        except TimeoutError:  # paused or stopped meanwhile
            return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
        if self.holds != looked_at:
            return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
        closing = named_windows(close, windows, shortcut is not None)
        self._closing_named = closing if all(target.app in windows for target in close.targets) else None
        if not (as_said or self._gate.safe_mode):
            for target in close.targets:
                if (note := self._closed.not_now(self.app_request, target, windows.get(target.app))) is not None:
                    return note
        secret = self._secrets.typed(reading, apps, numbers) if reading is not None else None
        kept = self._kept_by(code)
        private = secret is not None or not self._secret_codes.isdisjoint(kept)
        if secret is not None and (command is None or secret is Typed.SECRET):  # a command is shown whole to be agreed to
            self._typed_secrets.expect(reading, kept)
        given, field = None, None
        if secret is Typed.UNKNOWN:
            return NAME_THE_FIELD
        if secret is Typed.SECRET:
            try:
                if not named and (repeat is None or begins):
                    named = True  # in both modes: an app that would run the text as a command is no place for it
                    reading, command = await self._runs_command(code, named)
                if command is not None:
                    no("a command")
                elif self._gate.safe_mode:
                    field = await self._sign_in_field(reading, apps)
                else:  # nothing would ask before it is typed
                    given = await self._given(reading, apps)
            except TimeoutError:
                no("paused or stopped")
            if self.holds != looked_at:
                return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
            if isinstance(command, str):
                self._typed_secrets.went(True)
                return self._not_run(title, reading, command)
            if field is None and not given:
                self._typed_secrets.went(True)  # not typed, but the next title may still have it
                if self._gate.safe_mode:
                    return THEIRS_UNLESS_ASKED
                return THEIRS_TO_TYPE if given is None or self._looked_enough(apps) else NOT_THE_WINDOW
        if decision is Decision.ALLOW and not numbers.known and self._gate.check(
                title, code, taking_over, label=self._labels.asked_about(apps),
                kept=self._kept.used_by(code)) is Decision.CONFIRM:
            return WRITE_THE_NUMBER  # it may be one of those buttons, and a question could not say which
        # In Safe mode the user said yes to the repeated clicking since. Held back, a release would leave the mouse pressed.
        exempt = bridge_owned or as_said or agreed and self._gate.safe_mode or (
            _LETS_GO.search(code) is not None and not self.counts_as_input(_LETS_GO.sub("", code)))
        if not exempt and self.refused.step(code):
            return NOT_RUN[self._gate.mode]
        past_bin = None
        if self._gate.safe_mode and not agreed and not continuing and not _for_good(pressed, reading) and self.counts_as_input(code):
            past_bin = await self._past_the_bin(code, kept, apps, names)
            if self.holds != looked_at:
                return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
        step = None
        if decision is Decision.ALLOW and not agreed and not continuing and self.counts_as_input(code):
            step = described(title, code, reading, apps, sorted(numbers.possible), kept, secret=private, once=repeat is None)
            try:
                # What the task was judged to do tells nothing of a password.
                # One that the user gave is all that this step types: it deletes and pays nothing.
                # The user's own words asked for just what this one press does, so neither what else the window shows nor whether
                # it was all read is a reason to ask them again.
                told_to = told_to and step.alone and not step.withheld and not self._gate.safe_mode and not self.refused
                asks = past_bin is not None or private and self._gate.safe_mode or not (given or as_said or told_to) and await self._asks_first(step)
            except TimeoutError:  # paused or stopped meanwhile
                asks = True
            if asks and self.holds == looked_at:
                if not named and (repeat is None or begins):
                    reading, command = await self._runs_command(code, True)
                named = always_ask = True
            if self.holds != looked_at:
                return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
            if isinstance(command, str):
                return self._not_run(title, reading, command)
            if asks:
                decision = Decision.CONFIRM
        if self.refused and not (own_step or as_said or continuing or private) and self.counts_as_input(code):
            step = step or described(title, code, reading, apps, sorted(numbers.possible), kept, once=repeat is None)
            if await self._no_again(step, self._pressed_names(code, *kept)):
                return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else NOT_RUN[self._gate.mode]
            if self.holds != looked_at:
                return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
        if agreed and decision is Decision.CONFIRM and (close is NO_CLOSE or not self._gate.safe_mode):
            decision = Decision.ALLOW  # asked when the repeated clicking began
        if field is not None:
            decision = Decision.CONFIRM
        keys = keys_to_front(code)  # through computer only: App and Element input is never held to the aim rule
        aimed_here = aims_its_keys(code)
        if taking_over and self._user_app is None:
            self._user_app = self._front()
        if keys and not aimed_here and not self._aimed:
            return self._keys_not_run(self._front())
        asked = decision is Decision.CONFIRM
        on_menu = await self._on_a_menu(title, code, reading, True, asked, asks_about)
        if self.holds != looked_at:
            return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
        if on_menu is not None:
            return on_menu
        if pressed.unread and not asked and not own_step and self._gate.mode == "act" and not self._gate.safe_mode:
            return WRITE_THE_KEY  # no question is due for it, and this driver does not check the keys it sends
        if asked and _AT_A_POINT.search(code) and not _RIGHT_CLICK.search(code) and self._menu_in & apps_of(code):
            return MENU_MAY_CLOSE
        if asked and self._labels.in_menu(code, numbers.exact):
            return MENU_CLOSES  # answering the card closes the menu: the item would be pressed on a menu gone
        if asked and not as_said and any(target.app not in windows for target in close.targets):
            try:  # the question names each window that the step may close
                windows = await self._windows(close, known=windows)
            except TimeoutError:  # paused or stopped meanwhile
                return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
            if self.holds != looked_at:
                return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else INTERRUPTED
            closing = self._closing_named = named_windows(close, windows, shortcut is not None)
        # A pause while the question is open invalidates the action, even if a
        # yes and a quick resume both arrive before the waiting task wakes.
        asked_at = self.holds
        # Where the password goes, not the model's title for it: this one call is all that the step does.
        about = title if field is None else Message("ask.typesPassword", field=field.name, app=field.app)
        if asked and not await self._ask(about, command, close, closing, shown, taking_over, keys and not aimed_here, pressed, shortcut, past_bin):
            if self._confirmations.withdrawals != withdrawn:  # new words took the question back: that is no no
                return STEERED_NOTE
            self.refused.add(*(() if private else (title, self._pressed_names(code, *kept))), over=over, step=hash(code))
            return NOT_RUN[self._gate.mode]
        if field is not None and asked_at == self.holds:
            try:
                there = await self._sign_in_field(reading, apps)
            except TimeoutError:  # paused or stopped meanwhile
                there = field
            if there != field:  # the window changed while the question was open
                self._typed_secrets.went(True)
                return THEIRS_UNLESS_ASKED
        if asked and asked_at == self.holds and any(each.titles and not each.fixed for each in closing):
            try:  # the code does not say the number: the windows it was asked about must still be the ones it may close
                there = named_windows(close, await self._windows(close), shortcut is not None)
            except TimeoutError:  # paused or stopped meanwhile
                there = closing
            if not same_windows(closing, there):
                return WINDOWS_CHANGED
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
        self._admission = (asked_at if shortcut else self.holds, withdrawn)
        if shortcut is None:
            await self._show_app(code)
        if keys and not aimed_here and not await self._in_front(self._keys_go_to, settle=asked):
            return self._keys_not_run(self._front(), moved=True)
        # A click, scroll or drag at a point lands on whatever is there: after a question, the bar may have
        # handed the focus to another app.
        if asked and self._agent_app is not None and points_at_screen(code):
            if not await self._in_front(self._agent_app, settle=True):
                return self._pointer_not_run(self._front())
        # An app may have opened a command line while a question or a pause was waited out: look once more.
        if reading is not None and command is None and time.monotonic() - self._apps_read_at > LOOK_AGAIN_S:
            opened = (await self._runs_command(code, named))[1]
            if note := self.before_dispatch():
                return note  # paused or steered while the apps were read: asking anew would take the step as a new one
            if isinstance(opened, str):
                self.before_dispatch(cancelled=True)  # not sent: give back what the wait took
                return self._not_run(title, reading, opened)
            if opened is not None:
                return await self.__call__(title, code, risky=risky, harmless=harmless,
                                           always_ask=always_ask or begins, repeat=repeat, preview=preview,
                                           screen_text=screen_text, target=target, quick=quick,
                                           as_said=as_said, names=names)
        if not await self._keys_ready(code, bridge_owned, shortcut):
            return SHORTCUT_REFUSED
        await self._make_way(code, taking_over or continuing, repeat)
        if note := self.before_dispatch():
            return note
        if given and sys.platform == "win32":
            try:
                same = await self._focus_given()
            except TimeoutError:  # paused or stopped meanwhile
                return self.before_dispatch(cancelled=True)
            if note := self.before_dispatch(cancelled=not same):
                if self.holds != self._admission[0] or note == STEERED_NOTE:
                    return note
                self._typed_secrets.went(True)
                return THEIRS_TO_TYPE
        self._step = code if taking_over or continuing else None
        self.under_way = True
        self._real_keys = shortcut is not None
        self._shortcut = self._permission(code, shortcut)
        self._step_repeats = agreed
        self._drags |= drags_held(code) if taking_over else set()
        if is_input(code):
            opens = _RIGHT_CLICK.search(code) is not None
            self._menu_before = set() if asked else self._menu_in
            self._menu_in = apps_of(code) if opens else self._menu_before
            self._menu_closing = _closes_the_menu(code) if self._menu_in & apps_of(code) else ""
        for target in () if as_said else close.targets:  # what follows is told to a model
            if (note := self._closed.goes(target, windows.get(target.app), titled=self._may_list())) is not None:
                self._after_close = {code: "\n".join(filter(None, (self._after_close.get(code), self.scrub(note))))}
        self._kept.allow(StoredStep(code, self._labels.of(code), self.outcome))
        self._on_allowed(title, code)
        sends = self.counts_as_input(code)
        self._sent_input = self._sent_input or sends
        self._typed_secrets.went(sends)
        if secret is Typed.SECRET:
            self._password.typing(code)
        if private:
            self._secret_codes |= {code, *kept}
        if self.ask_first is not None:  # what may be a password is not kept to be sent with a later question
            anywhere = taking_over or continuing or reading is not None and any(site.shared for site in reading.sites)
            self.ask_first.went(self._commands.texts(reading) if reading is not None and not private else (),
                                () if not sends else None if anywhere else apps, secret=private, named=apps,
                                asked=asked or agreed)
        if reading is not None:
            self._commands.allowed(reading, command, self._moment)
            self._secrets.ran(reading, apps, numbers)
            if self._commands.sends(reading):
                self._ran_after(title, reading)
        if reading is not None and (text := self._shown_paste(code, reading, command)) is not None:
            self._agreed_paste = code, text, self._moment
        self._asked_keys = code, self._moment, (*pressed.known, *(IN_FINDER if _past_the_trash(reading) else ()))
        self._listing = self._apps.session if _lists_apps(code) else None
        if repeat is not None:
            if begins:
                self._repeats[id(repeat)] = (repeat, self.holds)
            else:
                repeat.used += 1
        return None

    @property
    def _moment(self) -> tuple[int, int]:
        """The same until the run is held or gets a new instruction."""
        return self.holds, self._confirmations.withdrawals

    async def _pressed(self, code: str) -> Pressed:
        if self._driver_blocks is None:
            self._driver_blocks = await asyncio.to_thread(driver_patches.offers_ask_first)
        pressed = read_keys(code)
        if pressed.unread or self._kept.may_press(code):
            return replace(pressed, again=frozenset(pressed.known), unread=not self._driver_blocks)
        return pressed

    def not_asked(self, code: str) -> list[str] | None:
        """Shortcuts the driver must refuse for this step: in Normal mode only those that delete for good."""
        if not self._driver_blocks or self._gate.mode != "act":
            return None
        asked = self._asked_keys[2] if self._asked_keys is not None and self._asked_keys[:2] == (code, self._moment) else ()
        if self._gate.safe_mode:
            return [chord for chord in RISKY_CHORDS if chord not in asked]
        held = [chord for chord in RISKY_CHORDS if chord in DELETE_FOR_GOOD]
        if read_keys(code).unread or self._kept.may_press(code):
            # Written out for another app, the Finder's keys mean something else there and may go.
            held += sorted(IN_FINDER)
        return [chord for chord in held if chord not in asked]

    def agreed_paste(self, code: str) -> str | None:
        """The text of several lines that this step pastes into an app that runs commands, when the person saw all of
        it and said yes, or no question was due: Normal mode, or a step said to be harmless. The driver pastes several
        lines into a terminal only with this word (patch 0047). It decides nothing about what is asked, and ends with
        the next step, a pause, a stop or a new instruction."""
        if self._agreed_paste is None or self._agreed_paste[0] != code or self._agreed_paste[2] != self._moment:
            return None
        return self._agreed_paste[1]

    async def _foreground_shortcut(self, code: str, bridge_owned: bool) -> _Shortcut | str | None:
        if bridge_owned or not self._allows_front(code):
            return None
        chord = app_shortcut(code)
        if not chord or not self._gate.allows_foreground_shortcut:
            return None
        moment = self._moment
        if not await self._bar_let_go() or not (window := _shortcut_window(chord)):
            return SHORTCUT_REFUSED
        withheld = await self._withheld(window[0])
        if self._moment != moment:
            return INTERRUPTED
        return SHORTCUT_WITHHELD if withheld else _Shortcut(chord, window)

    def shortcut_refused(self, code: str, said: str) -> str | None:
        """What the model is told of a shortcut the driver refused; None where this run asks about none."""
        if not self._gate.allows_foreground_shortcut or not self._allows_front(code):
            return None
        return refused_with_other_code(code, said)

    async def _withheld(self, program: str) -> bool:
        """Whether this program gets no shortcut, whoever agreed. Yes too when it cannot be told in time what it is."""
        if self._commands is None or _of_system(plain(program)):
            return True
        try:
            return await self._unless_held(asyncio.to_thread(self._commands.takes_no_shortcut, program), READ_APPS_S)
        except TimeoutError:
            return True

    async def _keys_ready(self, code: str, bridge_owned: bool, shortcut: _Shortcut | None) -> bool:
        if bridge_owned or not self._allows_front(code):
            return shortcut is None
        released = await self._bar_let_go()
        if shortcut is None:
            return True
        return released and _shortcut_window(shortcut.chord) == shortcut.window and not await self._withheld(shortcut.window[0])

    def _permission(self, code: str, shortcut: _Shortcut | None) -> tuple[str, tuple[int, int], dict[str, str]] | None:
        if shortcut is None:
            return None
        return code, self._moment, {"chord": shortcut.chord, "window": shortcut.window[1]}

    def front_keys(self, code: str) -> bool | dict[str, str]:
        """Consume this step's permission for one shortcut or allow ordinary foreground keys."""
        permission, self._shortcut = self._shortcut, None
        if permission and permission[:2] == (code, self._moment):
            return permission[2]
        return self._allows_front(code) and not app_shortcut(code)

    def _allows_front(self, code: str) -> bool:
        return (sys.platform == "win32" and not self._hands_only_taking_over
                and (presses_keys(code) or self._kept.used_by(code)))

    def _shown_paste(self, code: str, reading: Reading, command: Found | None) -> str | None:
        """The step's one paste, if a question about it shows exactly that text and the app, and the step does it once
        and types nothing that a question could not show (which may be the same paste again). In Normal mode there is no
        question, and what the app is was not read."""
        pastes = [site for site in reading.sites if site.method == "paste"]
        if len(pastes) != 1 or not _straight(reading):
            return None
        if any(site.method in TYPES and _shown(site) is None for site in reading.sites):
            return None
        text = pastes[0].text
        if text is None or "\n" not in text or self.scrub(text) != text:
            return None
        if not self._gate.safe_mode:
            return text
        return text if command and pastes[0] in command.sites and command.question and not command.unsure else None

    def new_app_request(self, words: str) -> None:
        self.app_request, self.app_blocker = words, ""
        self.refused.clear()
        self._closed = ClosedWindows()
        self.app_question.heard(words)

    async def _window_close(self, code: str) -> WindowClose:
        if self._gate.mode != "act":
            return NO_CLOSE
        code = self._labels.as_listed(code)  # a click at a button's own place is a click on the button
        pressed = read_keys(code)
        names: dict[int, str] = {}
        front = functools.cache(lambda: self._name(self._front()) or "")  # on macOS each read starts programs

        def read(name_of: Callable[[int], str | None]) -> WindowClose:
            reads = self._own_apps.read if self._commands is None else self._commands.reading
            return window_close(reads(code, name_of), pressed, self._kept, front,
                                self._labels.closed_by, every=self._gate.safe_mode, refuses=bool(self._driver_blocks))

        close = read(lambda number: names.setdefault(number, ""))
        if close is NO_CLOSE or not names:
            return close
        for number in names:
            names[number] = await self._close_app(number)
        return read(names.get)

    def close_told(self, note: str | None = None) -> dict[str, str] | None:
        """How the last step wrote the close of a window, why the question had not one title, and which check gave ``note``, for
        which it was not run: for the run log, without any title, name or code. None where it closes none."""
        if self._closing is NO_CLOSE:
            return None
        why = "not_looked" if self._closing_named is None else ",".join(sorted({n.why for n in self._closing_named if n.why}))
        return {"ways": self._closing.ways, "unnamed": why, "why": why_not_run(note)}

    async def _windows(self, close: WindowClose, unsure: bool = True,
                       known: dict[str, list[tuple[int, str]] | None] | None = None) -> dict[str, list[tuple[int, str]] | None]:
        """The open windows of each app that this step closes one of; None for one that cannot be read. ``unsure``: also of
        each that it only may close one of. ``known``: those that were read already."""
        found = dict(known or {})
        for target in close.targets:
            if target.app in found or not (unsure or target.sure):
                continue
            text = await self._looked(list_windows(target.app)) if target.app else None
            found[target.app] = None if text is None else windows_in(text, newest_last=sys.platform.startswith("linux"))
        return found

    async def _close_app(self, number: int) -> str:
        # A model step can print a second app list beside the driver's output.
        session = self._apps.session
        text = await self._looked(LIST_APPS)
        if not text or session != self._apps.session:
            return ""
        names = [match[2] for match in _LISTED.finditer(text) if int(match[1]) == number]
        if len(names) != 1:
            return ""
        return unquoted(names[0]) or ""

    def _app_name(self, number: int) -> str | None:
        listed = self._apps.listed.get(number)
        return listed[0] if listed is not None else None

    def app_is(self, number: int, name: str) -> None:
        """The driver's number for an app that an earlier task of the bridge's own found, for a step that says only the number."""
        self._apps.listed = {**self._apps.listed, number: (name, (), None)}

    def _apps_of(self, code: str, names: dict | None) -> set[str] | None:
        """The names of the apps this step binds, or None where one is not known."""
        found = {self._app_name(app) if isinstance(app, int) else self._apps.of(app) or app
                 for app in bound_apps(code, names) or (None,)}
        return None if None in found else {name.casefold() for name in found}

    async def _runs_command(self, code: str, asked: bool = False) -> tuple[Reading | None, Found | str | None]:
        """Where this step's input goes, and what of it an app would run as a command. A text says why that cannot be
        told, for the model: then the step is not run, and not asked about. Normal mode asks about no command, so there
        no app is read for it, and no step waits for that, unless it is ``asked`` about anyway: the question then shows
        the command."""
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
        if self._gate.mode != "act" or not (self._gate.safe_mode or asked) or not self._commands.sends(reading):
            return reading, None
        try:
            if unlisted and await self._list_again(set(unlisted)):
                unlisted.clear()
                reading = self._commands.reading(code, name_of)
            apps, keys_app = await self._step_apps(reading)
            if self._look is not None and self._finds_apps and not unlisted and (app := self._commands.not_found(reading, apps, keys_app)) is not None:
                # A picture: the driver writes the model only what is new in a tree since the last one read, also by us.
                if (shown := await self._looked(f"computer.app({app!r}).read(view=\"image\")")) is None:
                    return reading, NOT_READ.format(app=app)
                self.saw(shown, asked=app.casefold())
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

    async def _on_a_menu(self, title: str, code: str, reading: Reading | None, keys: bool, asked: bool = False,
                         runs: bool = False) -> str | None:
        """Safe mode: why this step is not run, where it may choose an item of a menu that Windows draws and does not show which
        (classic_menu.py). ``keys``: whether it is looked at for what it types, too; a key in a step that the user is ``asked``
        about is in the question. ``runs``: whether that question says what its keys would run. Normal mode asks about no such
        step, so there nothing is read."""
        if self._commands is None or not self._commands.knows_menus or self._gate.mode != "act" or not self._gate.safe_mode:
            return None
        reading = reading or self._commands.reading(code, self._app_name)
        if keys and not (asked and runs and classic_menu.only_unshown_keys(reading)) and classic_menu.opens_and_chooses(reading):
            return self._not_run(title, reading, classic_menu.MENU_MAY_OPEN)

        def unseen(keys: bool) -> list[Site]:
            return classic_menu.unseen(reading, keys, lambda number: bool(self._labels.words(number)))

        if not unseen(keys):
            return None
        looked_at = self.holds
        try:
            menus = await self._unless_held(asyncio.to_thread(self._commands.open_menus), READ_APPS_S)
        except TimeoutError:  # Windows gave no answer
            menus = None
        if self.holds != looked_at:  # paused or stopped, which the caller sees
            return None
        if menus is None:
            return self._not_run(title, reading, classic_menu.MENU_NOT_READ)
        self._menus = (menus.shown, title, reading)
        if classic_menu.reached(unseen(keys and not asked), reading, menus, self._commands):
            return self._not_run(title, reading, classic_menu.MENU_OPEN)
        return None

    def _menu_came(self) -> str | None:
        """Why this step is not run after all: a menu opened while it waited, whichever app's, and the step may choose in it."""
        if self._menus is None:
            return None
        (before, title, reading), now = self._menus, self._commands.menus_shown()
        if now is not None and now <= before:
            return None
        return self._not_run(title, reading, classic_menu.MENU_NOT_READ if now is None else classic_menu.MENU_OPEN)

    async def _may_replace(self, code: str, reading: Reading | None) -> tuple[bool | str, bool | None, str | None]:
        """Whether this step may answer a system window that asks whether to replace a file, where the user did not say
        to, or why that cannot be told, for the model; and whether they surely said to, of the very file that it is
        about (None: a model was to tell, and gave no answer). Then, where it may answer one, the file that would be
        replaced, "" when that is not sure."""
        if self._commands is None or self._gate.mode != "act" or self.app_question.answers is None:
            return False, False, None
        reading = reading or self._commands.reading(code, self._app_name)
        if not self._commands.sends(reading):
            return False, False, None
        try:
            windows = await self._unless_held(asyncio.to_thread(self._commands.file_windows), READ_APPS_S)
        except TimeoutError:  # paused or stopped, which the caller sees, or Windows gave no answer
            log.warning("Reading whether a window asks to replace a file was let go")
            return False, False, None
        if windows is None:
            return False, False, None
        may = replace_question.answers(reading, windows, self._commands, self._labels.words)
        over = replace_question.over(windows) if may is True else None
        if self.app_question.undecided(REPLACE):
            return may, False, over
        # Their words speak of replacing something. Of what, a model tells: "replace Monday with Friday" is about a text.
        if may is not True or not self.given or self.ask_first is None or self.ask_first.judge is None:
            return False, False, over
        question = replace_question.answered(reading, windows, self._commands, self._labels.words)
        target = replace_question.file_said(question or replace_question.FileQuestion(frozenset(), frozenset(), None), self.given)
        if (words := delete_item.to_send(target, self.given)) is None:
            return False, False, over
        try:
            answers = await self._unless_held(self.ask_first.about_replace(replace_question.questions_of_words(target, words)))
        except TimeoutError:  # paused or stopped, which the caller sees
            return False, False, over
        if answers is None:
            return False, None, over
        return not replace_question.said_so(answers), question is not None and replace_question.said_of_it(target, answers, words), over

    def _not_run(self, title: str, reading: Reading, why: str) -> str:
        """``why`` for the model, and the step for the person, should the task end without it."""
        self._not_run_in_a_row += 1
        self._undone.append(_Undone(title, self._shown_in(reading), self._confirmations.withdrawals, self._commands.texts(reading),
                                    why == APPS_NOT_READ))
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
        if self._password.unconfirmed:
            return Message("failed.passwordNotConfirmed")
        undone = [step for step in self._undone if step.withdrawals == self._confirmations.withdrawals]
        if not undone:
            return None
        if step := instruction(undone[0].title):
            return Message("failed.appNotReadInTime" if undone[0].late else "failed.stepNotSent", step=step)
        return Message("failed.stepNotSentPlain")

    def reads_with(self, look: Callable[[str], Awaitable[Any]], renewed: Callable[[], None] = lambda: None, *,
                   finds_apps: bool = True) -> None:
        """What finds out by itself which app a step means, in place of a question or of the model's next try. ``look``
        reads with the driver (it asks ``may_look`` first). ``renewed`` has the numbers dropped (AppNames.renumbered) when
        the connection began a new driver session by itself. ``finds_apps`` False: it only reads the app of a step anew,
        for the model that judges the step (``_asks_first``)."""
        self._look, self._renewed, self._finds_apps = look, renewed, finds_apps

    async def _looked(self, code: str) -> str | None:
        """What this read shows, or None when it could not be made."""
        reply = await self._own_look(code) if self._finds_apps else None
        return reply.text if reply is not None and reply.ok else None

    async def _own_look(self, code: str) -> Any:
        """The driver's reply to this read, an error too; None where it was not asked or gave none."""
        if self._look is None:
            return None
        try:
            reply = await self._unless_held(self._look(code))
        except Exception:  # noqa: BLE001 - the step is judged by what is known without it
            log.warning("Could not read an app for the check of a step", exc_info=True)
            return None
        return reply if hasattr(reply, "ok") else None  # else the note why it may not look

    async def is_command_line(self, *called: str) -> bool:
        """Whether the app in front, which has these names, is a terminal or the like. Yes too where that is not read in time."""
        if self._commands is None:
            return False
        try:
            return await self._unless_held(asyncio.to_thread(self._commands.is_command_line, *called), READ_APPS_S)
        except TimeoutError:
            return True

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
        if self._commands is not None and self._gate.mode == "act" and self._gate.safe_mode and self._apps_read is None:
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

    def code_ran(self, code: str, whole: bool, said: str = "") -> None:
        """This code ended in the driver's worker; ``whole``: it ran to its end, with no failure and no cut. ``said``: its
        result."""
        self._password.ran(code, whole, said)
        self._closed_last.ran(code)
        if self._commands is not None:
            self._commands.ran(code, whole)

    def bring_forward_with(self, show: Shower | None) -> None:
        """From now on the app a step acts on is brought forward with ``show``."""
        self._show = show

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

    def desktop_blocker(self) -> Message | None:
        # Keep a confirmed interruption through to the final answer, even if Windows unlocks meanwhile.
        if self.guard_windows and not self.blocked and computer_lock.session_locked():
            self.blocked = Message("failed.sessionLocked")
        return self.blocked

    def before_dispatch(self, *, cancelled: bool = False) -> str | None:
        """Check the current step again after the last wait, immediately before sending it."""
        epoch, withdrawn = self._admission
        steered = withdrawn != self._confirmations.withdrawals
        note = STEERED_NOTE if steered else INTERRUPTED
        if not cancelled and not steered and self._arbiter.free and self.holds == epoch and self.dispatch_allowed() and not self.desktop_blocker():
            if (note := self._menu_came()) is None:
                return None
        self._password.not_sent()
        # No tool result will arrive to return Esc for a step we never dispatched.
        self._run.step_over()
        self._step = None
        self._drags.clear()
        if self._give_back_after_step:
            self.give_back()
        return note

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
        listed = self._labels.as_listed(code)
        why = outcome.refusal(listed, self._labels.of(listed), title, self._labels.newest(listed))
        outcome.asking = list(dict.fromkeys(asking + outcome.asking))
        return why

    def counts_as_input(self, code: str) -> bool:
        """Whether this step may send input, by its own code or by a name that an earlier step left."""
        return is_input(code) or self._kept.used_by(code)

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
        self._secrets.saw(result_text(result))
        if self.ask_first is not None:
            self.ask_first.saw(result_text(result))

    def _kept_by(self, code: str) -> list[str]:
        """The earlier steps' code whose names this step may use."""
        return [step.code for step in self._kept.stored] if self._kept.used_by(code) else []

    async def asks(self, title: str, code: str) -> bool:
        """Whether this step would open a question."""
        taking_over = takes_over_input(code) or (self._missed and is_input(code))
        unsure = bool(self._gate.safe_mode and self.outcome and self.outcome.asking)
        close = await self._window_close(code)
        pressed = await self._pressed(code)
        if self._gate.check(title, code, taking_over, risky=any((self._labels.not_read(code), pressed.known, pressed.unread, close is not NO_CLOSE)),
                            label=self._labels.to_ask_about(code), always_ask=unsure, kept=self._kept.used_by(code)) is Decision.CONFIRM:
            return True
        reading, command = await self._runs_command(code)
        if command is not None or _for_good(pressed, reading):
            return True
        if not self.counts_as_input(code):
            return False
        numbers, apps, kept = element_numbers(code), self._apps_of(code, None), self._kept_by(code)
        private = not self._secret_codes.isdisjoint(kept) or (
            reading is not None and self._secrets.typed(reading, apps, numbers) is not None)
        if private:
            return True
        if self.ask_first is None:
            return False
        step = described(title, code, reading, apps, sorted(numbers.possible), kept, secret=private)
        if self._only_closes(step):
            return False
        if self.ask_first.judge is None:
            return await self._unjudged(step)
        return not self.ask_first.never  # it would be judged first, and the answer is not known here

    async def _not_readable(self, reading: Reading, apps: set[str] | None, numbers: Numbers) -> str | None:
        """Reads each app that the step types into and that nobody read yet: it may show a field for a password or a code.
        Gives the one that could not be read. TimeoutError: paused or stopped meanwhile."""
        if self._look is None or self._gate.mode != "act":
            return None
        for app in self._secrets.unread(reading, apps, numbers):
            reply = await self._own_look(read_code(app))
            if reply is None or not reply.ok or not reply.text:
                return app
            self.saw(reply.text, asked=app)
            self._secrets.read_for(app)
        return None

    async def _sign_in_field(self, reading: Reading | None, apps: set[str] | None) -> Field | None:
        """The field this step types one text into, where a new read of its whole window shows it as one for a password to sign
        in with. None: any other step or field. TimeoutError: paused or stopped meanwhile."""
        typed = typed_text(reading)
        if typed is None or not apps or len(apps) != 1:
            return None
        _, element, window = typed
        app = next(iter(apps))
        reply = await self._own_look(read_code(app, window))
        if reply is None or not reply.ok or not reply.text:
            return None
        self.saw(reply.text, asked=app)
        return sign_in_field(reply.text, element)

    def _looked_enough(self, apps: set[str]) -> bool:
        """Whether the model at work was sent to find the right window twice since the user last said something, or was just
        in this app before. It may have another name for the user, so no more looking: they type the password."""
        now = len(self.given)
        before = {app for said, app in self._elsewhere if said == now}
        self._elsewhere |= {(now, app) for app in apps}
        if len(before) < 2 and before.isdisjoint(apps):
            return False
        no("sent to look for the window before")
        return True

    async def _given(self, reading: Reading | None, apps: set[str] | None) -> bool | None:
        """Whether this step types a password that the user gave in this task, into the field it is for, by a new read of the
        whole window and by the model's word on what they want (given_password.py). False: the user gave it for another app or
        website. None: it is theirs to type. TimeoutError: paused or stopped meanwhile."""
        typed, ask_first = typed_text(reading), self.ask_first
        if typed is None:
            return no("not one text into one element")
        if not apps or len(apps) != 1:
            return no("not one app")
        if not gave(typed[0], self.given):
            return no("not as the user gave it")
        if ask_first is None or ask_first.judge is None:
            return no("no model to ask")
        text, element, window = typed
        app = next(iter(apps))
        listing = await self._own_look(LIST_NAMES)
        running = running_apps(listing.text if listing is not None and listing.ok else None)
        asked = ""

        async def judged() -> bool | None:
            """One read of the window, judged. The first asks the model; each later one must show the same as that one."""
            nonlocal asked
            reply = await self._own_look(read_code(app, window))
            if reply is None or not reply.ok or not reply.text:
                return no("window not read")
            self.saw(reply.text, asked=app)
            also, others = names_of(next(iter(apps_read(reply.text)), ""), running)  # by the window, not by the code's name
            known = {*self._secrets.apps, *(listed[0].casefold() for listed in self._apps.listed.values()), *others}
            if not (right := fits(reply.text, element, self.given, known, also)):
                return right
            now = window_question(reply.text, element, text)
            if asked:
                return True if now == asked else no("window changed")
            asked = now
            answers = await self._unless_held(ask_first.about_password(words_question(text, self.given), asked))
            if not answers:
                return no("no answer")
            if not (right := wanted(*answers, reply.text, element, also)):
                return no("answered no") if right is None else False
            return True

        if not (right := await judged()) or not (right := await judged()):  # it may have changed while the model was asked
            return right
        self._given_into = f"{app_handle(app)}.element({element}).focus()", judged
        return True

    async def _focus_given(self) -> bool:
        """Give the field that ``_given`` checked the keyboard focus, once, and check the whole window again after it. Whether
        the password may still be typed there. Windows only: there the driver types into a password field that has the focus,
        and gives it to none. It checks the focus itself before each key. TimeoutError: paused or stopped meanwhile."""
        focus, judged = self._given_into
        await self._own_look(focus)
        return bool(await judged())

    async def _asks_first(self, step: Step) -> bool:
        """Whether this step may delete for good or pay what the user did not name (ask_first.py): asked in both modes.
        TimeoutError: paused or stopped while the model was asked."""
        if self.ask_first is None or self._gate.mode != "act" or self._only_closes(step):
            return False
        if self.ask_first.judge is None:
            return await self._unjudged(step)
        if self.ask_first.never:
            return False

        async def look(window: str) -> bool:
            app = next(iter(step.apps or ()))
            reply = await self._own_look(read_code(app, int(window) if window else None))
            if reply is None or not reply.text:
                return False
            if reply.ok:
                self.saw(reply.text, asked=app)
            elif window and any(gone in reply.text for gone in WINDOW_GONE):
                self.ask_first.closed(app, window)
            else:
                return False
            return True

        async def judged() -> bool:
            return await self.ask_first.might() and await self.ask_first.step(step, look, self.refused.told())

        return await self._unless_held(judged())

    def _pressed_names(self, *codes: str) -> str:
        """What the elements that this code, with the earlier code it uses, names are called, one line each, without what a field holds."""
        listed = dict.fromkeys(line for code in codes for line in self._labels.newest(self._labels.as_listed(code)).splitlines())
        return "\n".join(filter(None, (" ".join(filter(None, _role_and_name(line))) for line in listed)))

    async def _no_again(self, step: Step, names: str = "") -> bool:
        """Whether this step does what the user said no to, in the same or another way. It goes where that is not known."""
        if self.ask_first is None or not self.refused:
            return False
        try:
            return await self._unless_held(self.ask_first.again(step, names, self.refused.told()))
        except TimeoutError:  # paused or stopped meanwhile: the caller sees that
            return False

    def _only_closes(self, step: Step) -> bool:
        """The direct close check already matched the request or required confirmation."""
        return step.closes and not self._gate.safe_mode

    async def _unjudged(self, step: Step) -> bool:
        """Normal mode where no model can be asked beside the work: asked about as in Safe mode, and about a command, which
        may delete for good in ways that no word here tells. Safe mode has asked by now, or needed not to."""
        if self._gate.safe_mode:
            return False
        label = self._labels.to_ask_about(step.code, step.numbers, step.apps)
        if needs_confirmation(step.title, step.code, takes_over_input(step.code), label, bool(step.kept)):
            return True
        return (await self._runs_command(step.code, True))[1] is not None

    def saw(self, result, *, added: bool = False, asked: str | None = None, of_step: bool = False) -> None:
        """Observe both the toolkit's results (``of_step``) and run_plan's separate verification reads. ``asked``: the
        app's name in the code of a read of the bridge's own."""
        self._labels.saw(result)
        self._secrets.saw(result_text(result))
        if self.ask_first is not None:
            self.ask_first.saw(result_text(result), asked, of_step=of_step)
        if asked is None:  # the brain is not given the bridge's own reads
            self._closed_last.saw(result)
        if self.guard_windows and not self.blocked and recovery_dialog(result):
            self.blocked = Message("failed.appModal")
        if self.app_request:
            self.app_blocker = app_blocker(self.app_request, result)
        if self._commands is not None:
            self._commands.saw(result_text(result))
        self.app_question.saw(result)
        if self.outcome:
            self.outcome.saw(result, added=added)
        if self.save is not None:
            self.save.saw(result)

    def closed_last(self) -> str | None:
        """What to tell the brain that ends the task now, when its last action closed the window and nothing was looked at
        since (closed_last.py). Nothing for a run that failed."""
        return None if self._run.ended else self._closed_last.note(self.app_request or self.asked_for)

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
        return (name, titles) if self._in_scope(name) else None

    def _in_scope(self, name: str) -> bool:
        """Whether a look may reach this app: in Private mode, by its name only the shared one."""
        return self._gate.check("", f"computer.app({name!r}).read()") is Decision.ALLOW

    def app_name_of(self, code: str) -> str | None:
        """The name of the app the code binds first, by which another driver process finds it too."""
        app = self._app_of(code)
        if app is None or self._apps.unsure(app[0]):
            return None
        return self._apps.of(app[0]) or app[0]  # an id of the driver's stands for the app only in its own process

    async def _show_app(self, code: str) -> None:
        """Bring the app this step binds forward, unless it is the one last brought forward (see the class).

        Paused, stopped or told something new while it is brought forward, nothing more is asked for, and your app is
        brought back at once where it can be: the step itself is then stopped by ``before_dispatch``."""
        if self._show is None:
            return
        bound, held = _bound_app(code), self.holds
        if bound is None:
            return
        self._not_in_front.pop(bound, None)
        app = self._app_of(code)
        name = app[0] if app is not None else None
        if name is not None and name.casefold() == self._shown:
            return
        shown = app is not None and await self._bring_forward(app, held)
        if not shown and not self._will_not_run(held) and not self._has_window(bound):
            # The model has the app from elsewhere (``list_windows``), or it had no window when it was listed.
            entry = await self._look_up(bound)
            if (not self._will_not_run(held) and entry is not None and self._in_scope(entry[0])
                    and (entry[2] or app is None and entry[2] is None)):
                name = name or entry[0]
                shown = await self._bring_forward(entry[:2], held)
        else:
            entry = self._listed_app(bound)
        if self._will_not_run(held):
            return
        if shown:
            self._shown = name.casefold()  # as the next step's ``_app_of`` names it
            return
        log.info("Could not bring the task's app forward (it may not be running yet)")
        if entry[2] if entry is not None else isinstance(bound, int) and self._may_list():
            self._not_in_front[bound] = code

    async def _bring_forward(self, app: tuple[str, tuple[str, ...]], held: int) -> bool:
        """Whether this app, by its name and window titles, is in front now and the step still runs."""
        user_unread = self._user_app is None

        def bring(wanted: Wanted) -> tuple[int | None, bool, int | None]:
            user = self._front() if user_unread else None  # your app, before the agent brought any forward
            shown = self._show(*app, wanted)
            return user, shown, self._front() if shown else None

        try:
            user, shown, left = await while_wanted(bring, lambda: not self._will_not_run(held))
        except Exception:  # noqa: BLE001 - showing is a courtesy: a failure never stops the step
            log.warning("Bringing the task's app forward failed", exc_info=True)
            user, shown, left = None, False, None
        if user_unread and self._user_app is None:
            self._user_app = user
        if self._will_not_run(held):
            # The step will not run. Your app comes back as at a Pause: not when your hands paused it (you are at
            # the desk, in the app you chose), and only if the app in front is still the one just brought there.
            if shown and self._arbiter.holder != "user_input":
                await asyncio.to_thread(self._take_back, left)
            return False
        return shown

    def _listed_app(self, bound: int | str, listed: Mapping[int, Listed] | None = None) -> Listed | None:
        """The app this number, name or id stands for in ``listed``, or in the last app list."""
        listed = self._apps.listed if listed is None else listed
        if isinstance(bound, int):
            return listed.get(bound)
        names = {name.casefold() for name in (bound, self._apps.of(bound)) if name}
        return next((app for app in listed.values() if app[0].casefold() in names), None)

    def _has_window(self, bound: int | str) -> bool:
        """Whether the last app list showed this app with a window."""
        app = self._listed_app(bound)
        return app is not None and bool(app[2])

    def _may_list(self) -> bool:
        return self._gate.check("", LIST_APPS) is Decision.ALLOW  # not in Private mode

    async def _look_up(self, bound: int | str) -> Listed | None:
        """The app as a new list of the apps shows it, or as the last one did when none can be made. A number counts only
        while it is the app the model was told of (``_list_again``)."""
        if not self._may_list():
            return self._listed_app(bound)
        if isinstance(bound, int):
            await self._list_again({bound})
            return self._listed_app(bound)
        text = await self._looked(LIST_APPS)
        return self._listed_app(bound, None if text is None else _apps_in(text))

    def _will_not_run(self, held: int) -> bool:
        """Whether the admitted step was paused, stopped or given a new instruction since ``held``."""
        return self.holds != held or not self._arbiter.free or self._confirmations.withdrawals != self._admission[1]

    def not_in_front(self, code: str | None = None) -> str | None:
        """What the model is told, once and with the step's result, when the app it acts on is not in front as in Act mode
        it should be; None when it is, or is not open yet. ``code``: the step the result is of, as a step that never ran
        left its words behind; None for a whole plan."""
        behind, self._not_in_front = self._not_in_front, {}
        closed, self._after_close = self._after_close, {}
        return "\n".join([*(not_in_front_note(bound) for bound, step in behind.items() if code in (None, step)),
                          *(note for step, note in closed.items() if code in (None, step))]) or None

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
        that as the reason, and goes on only when they resume. The app stays in front, so they can see what it did.
        In Normal mode, which asks about no such press, the run goes on and says it at its end."""
        if not self._gate.safe_mode:
            self._run.note = Message("done.clickedUnasked", text=repr(shows))
            return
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

    @property
    def free(self) -> bool:
        """Whether nothing holds the run now: no pause, no stop, and nobody speaking to it."""
        return self._arbiter.free

    def _note_menu(self, said: str) -> None:
        last = said.rsplit("Action [", 1)[-1]
        read = _TREE_SHOWN.search(last) is not None
        if did_nothing(said):
            self._menu_in = self._menu_before
        elif "ComputerUseError" not in said and not _A_MENU.search(last if read else said) and (
                self._menu_closing == "escape" or self._menu_closing == "click" and read and not _A_CHILD.search(last)):
            self._menu_in = set()

    def step_ended(self, kind: str, data: Mapping[str, Any]) -> None:
        """A step is over: read where it left the front app, and note global input nobody asked about."""
        code, self._step = self._step, None
        self.under_way = False
        if code is not None:
            self._takeover_until = time.monotonic() + TAKEOVER_TAIL_S
        if kind == "tool_result" and self._menu_before is not None:
            self._note_menu(result_text(data.get("result")))
        self._menu_before, self._menu_closing = None, ""
        if kind == "tool_result":
            self.saw(data.get("result"), added=data.get("added") is True, of_step=True)
            if self._listing is not None:
                self._list(data.get("result"), self._listing)
        if kind == "tool_cancelled" and code is not None:
            self._may_still_send = True
            return
        used = kind == "tool_result" and used_global_input(data.get("result"))
        if used and code is None:
            # Background mode allows no key on the person's keyboard without asking, so there the driver's check is no excuse.
            result = data.get("result") if self._hands_only_taking_over else _without_checked_keys(data.get("result"))
            if used_global_input(result):
                self._used_unannounced()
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
        self._typed_secrets.clear()
        self._secret_codes.clear()
        if self.ask_first is not None:
            self.ask_first.ended()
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

    async def real_keys_next(self) -> None:
        """The step just allowed is a command of the person's that presses its one chord on their keyboard (Instant, on
        Windows). The driver does that only in the window in front, which a browser is not while the bar has the keyboard."""
        self._real_keys = True
        await self._bar_let_go()

    def _used_unannounced(self) -> None:
        """A step used the mouse or keyboard and the gate had not seen that it would."""
        if self._real_keys:
            self._real_keys = False
            return
        log.warning("A step used the mouse and keyboard but was not recognised as doing so before it ran")
        self._missed = True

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

    async def _deletes_by_key(self, code: str, apps: set[str] | None) -> bool:
        """Whether this step would delete one item in File Explorer by a key, which ``delete_item`` does whole. Several
        selected items are left to the keys, and so is a key with nothing selected: it edits a field."""
        if not self.offers_delete or not delete_item.presses_delete(code):
            return False
        front = self._name(self._front()) if keys_to_front(code) else None
        if not {plain(app) for app in (*(apps or ()), *([front] if front else ()))} & delete_item.EXPLORER:
            return False
        try:
            selected = (await asyncio.to_thread(self._in_worker, {"do": "selected"}))["selected"]
        except delete_worker.Lost:
            return True  # the tool then says what is wrong
        return selected == 1 or selected == 0 and (points_at_screen(code) or ".click(" in code)

    def _in_explorer(self, code: str, apps: set[str] | None) -> bool:
        front = self._name(self._front()) if keys_to_front(code) else None
        return any(map(delete_item.is_explorer, (*(apps or ()), *([front] if front else ()))))

    async def _past_the_bin(self, code: str, kept: list[str], apps: set[str] | None, names: dict | None) -> str | None:
        """What to ask (a ``Message``'s code) when a delete key of this step in File Explorer deletes for good, as on a drive
        without a Recycle Bin, or may do so because that cannot be told. It is read from Windows, since no window shows it."""
        if not self.looks_in_explorer or not any(map(delete_item.may_press_delete, (code, *kept))):
            return None
        used = {code: apps, **{each: self._apps_of(each, names) for each in kept}}
        front = self._name(self._front())
        for each, to in used.items():
            if to is not None and any(app.startswith("application:") for app in to):  # no list named it
                used[each] = None
            elif to is None and front is not None and delete_item.only_to_front(each):
                used[each] = {front}
        known = {app for to in used.values() for app in to or ()}
        if not any(self._in_explorer(each, to) if to is not None else delete_item.presses_delete(each) or self._in_explorer(each, known)
                   for each, to in used.items() if delete_item.may_press_delete(each)):
            return None  # another app gets the keys, or nothing tells that File Explorer gets one that is not written out
        try:
            asked = {"do": "keys_bin", "moves": bool(kept) or delete_item.does_more(code)}
            takes = (await asyncio.to_thread(self._in_worker, asked))["bin"]
        except delete_worker.Lost:
            takes = None
        return None if takes is True else "ask.keysNoBin" if takes is False else "ask.keysMaybeNoBin"

    def _in_worker(self, request: dict) -> dict:
        worker = self.delete_worker()
        try:
            return worker.ask(request)
        finally:
            worker.close()

    async def delete_item(self, names: list[str], for_good: bool) -> tuple[bool, str]:
        """Deletes items of a folder open in File Explorer, start to finish, for the model that names them (delete_item.py).
        Whether it was done, and what the model is told.

        It sends no input, so it needs no window in front and does not wait for the user's hands. Everything else holds as
        for a step: the mode, Private mode's app, a pause, a stop and a new instruction. Those are checked again before each of
        several items, and hold back the files of a folder that are not deleted yet."""
        if reason := self.desktop_blocker():
            return False, reason
        self.under_way = False
        withdrawn = self._confirmations.withdrawals
        await self._noted()
        await self._arbiter.admit()
        if self._confirmations.withdrawals != withdrawn:
            return False, STEERED_NOTE
        self._admission = self.holds, withdrawn
        names = [name.strip() for name in names]
        title = delete_item.step([ntpath.basename(name) for name in names], for_good)
        shared = next((app for app in delete_item.EXPLORER_NAMES if self._in_scope(app)), delete_item.EXPLORER_NAMES[0])
        code = f'computer.app({shared!r}).press_key("Delete")'  # what the gate knows such a step by; it is never run
        match self._gate.check(title, code):
            case OutOfScope(note=note):
                return False, note
            case Decision.REFUSE:
                self._on_refused(title, code)
                return False, NOT_RUN[self._gate.mode]
        worker = await asyncio.to_thread(self.delete_worker)
        try:
            return await self._deleted(worker, [delete_item.whole(name) for name in names], for_good, withdrawn)
        except delete_worker.Lost:
            return False, delete_item.NOT_LOOKED
        except TimeoutError:  # paused or stopped while it was looked up
            return False, self.before_dispatch(cancelled=True)
        finally:
            # Not waited for: a stop is told at once and must not be held up by a file under way.
            threading.Thread(target=worker.close, daemon=True).start()

    async def _plans_to_delete(self, worker: delete_worker.DeleteWorker, names: list[str], for_good: bool, withdrawn: int) -> "list[delete_item.Plan] | str":
        """How to delete each of these items; or why none of them is deleted, for the model: one that is not certain keeps all."""
        words = self.given or [self.asked_for]  # words another device sent only name an item: what they ask for is asked about
        sought: list[tuple[delete_item.Target, set[str] | None, list[str] | None, tuple[str, ...], int]] = []
        for name in names:
            found = await self._unless_held(asyncio.to_thread(
                worker.ask, {"do": "find", "name": name, "words": "\n".join(words), "missed": self._not_there}))
            if not found["fit"]:
                self._not_there.append(ntpath.basename(name))
            several, told_apart = {*found["fit"], *found["rivals"]}, None
            if not ntpath.isabs(name) and (one := delete_item.only_one(found, words)):
                found = await self._unless_held(asyncio.to_thread(
                    worker.ask, {"do": "find", "name": one, "words": "\n".join(words), "missed": self._not_there}))
                told_apart = one
            target = delete_item.target(found, told_apart or name, words)
            if told_apart and (isinstance(target, str) or not target.alone or not delete_item.said_with_folder(target, words)):
                target = delete_item.which(several)
            elif len(names) > 1 and not isinstance(target, str) and not target.named:
                target = delete_item.not_named(name)
            if isinstance(target, str):
                return delete_item.none_of(len(names), target)
            sent = delete_item.to_send(target, self.given) if self.given and self.ask_first is not None else None
            asks = delete_item.questions(target, sent) if sent else ()
            sought.append((target, several if told_apart else None, sent, (*asks, *delete_item.place_questions(target, sent)) if sent else (), len(asks)))
        # About all of them at once: the answers for five items take no longer than for one. One that does not come is missing for its item only.
        answered = await self._unless_held(asyncio.gather(*(
            self._about_delete(target, sent, questions, asks) for target, _, sent, questions, asks in sought)))
        plans, further_up = [], []
        for (target, several, sent, _, asks), (answers, against, elsewhere) in zip(sought, answered, strict=True):
            if against:
                return delete_item.none_of(len(names), against)
            there, above = delete_item.said_folder(target, answers and answers[asks:], sent or words)
            there, path = False if elsewhere else there, target.item["path"]
            if several and (not answers or there is not True):
                return delete_item.none_of(len(names), delete_item.which(several))
            if answers and target.by_folder:
                target = replace(target, sure=target.alone)
            if there is False and self._not_where_said.setdefault(path, list(words)) != words:
                there = None  # they were told, and have said something new since: it may be this one after all
            plan = delete_item.plan(target, answers and answers[:asks], for_good, self._gate.safe_mode or not self.given, self._sent_input, there)
            if isinstance(plan, str):
                return delete_item.none_of(len(names), plan)
            plans.append(plan)
            further_up.append(above if target.named else ())
        if len(names) > 1 and (why := delete_item.together(plans)):
            return why
        title = delete_item.step(_as_given(names), for_good)
        if any(self.refused.item(plan.item["path"]) for plan in plans) or await self._no_again(Step(title, title)):
            return STEERED_NOTE if self._confirmations.withdrawals != withdrawn else delete_item.DECLINED
        for at, (name, above) in enumerate(zip(names, further_up, strict=True)):
            path = plans[at].item["path"]
            for folder in above:  # said too, and further up: it may have one of this name itself
                rivals = (await self._unless_held(asyncio.to_thread(
                    worker.ask, {"do": "above", "folder": folder, "path": path, "words": "\n".join(words), "missed": self._not_there})))["rivals"]
                if rivals and not ntpath.isabs(name):
                    return delete_item.none_of(len(names), delete_item.which({path, *rivals}))
                if rivals is None or rivals:
                    plans[at] = replace(plans[at], asks=True)
        return plans

    async def _about_delete(self, target: "delete_item.Target", sent: list[str] | None, questions: tuple[str, ...],
                            asks: int) -> tuple[list[str] | None, str | None, bool]:
        """The model's answers, when every one came. When not: None, as with no model, and what those that came say against it
        (``delete_item.against``). That is kept, also when a pause lets this go: the next time it may be the one that does not come."""
        if not questions:
            return None, None, False
        if (answers := self._against.get(questions)) is None:
            came: list[str | None] = []
            try:
                answers = await self.ask_first.about_delete(questions, came)
            finally:
                if came and any(delete_item.against(target, came, asks, sent)):
                    self._against[questions] = answers = came
        return (answers, None, False) if None not in answers else (None, *delete_item.against(target, answers, asks, sent))

    async def _deleted(self, worker: delete_worker.DeleteWorker, names: list[str], for_good: bool, withdrawn: int) -> tuple[bool, str]:
        plans = await self._plans_to_delete(worker, names, for_good, withdrawn)
        if isinstance(plans, str):
            return False, plans
        items, asks = [plan.item for plan in plans], any(plan.asks for plan in plans)
        about = [{"path": item["path"], "id": item["id"]} for item in items]

        async def allowed(for_good: bool, no_bin: bool) -> str | None:
            if not await self._answer(delete_item.ask(items, for_good, no_bin), PLAIN_ALLOW):
                if self._confirmations.withdrawals != withdrawn:
                    return STEERED_NOTE
                for name, item in zip(_as_given(names), items, strict=True):
                    self.refused.add(delete_item.step([name], for_good), path=item["path"])
                return delete_item.DECLINED
            await self._arbiter.admit()
            return None

        def word() -> str:
            return "stop" if self._confirmations.withdrawals != withdrawn else "go" if self._arbiter.free else "hold"

        async def may_begin() -> bool:
            """A pause is waited out; after it, as after any other wait, the rest is checked anew."""
            await self._arbiter.admit()
            self._admission = self.holds, withdrawn
            return self.before_dispatch() is None

        async def deleted(for_good: bool) -> list[dict] | str:
            if note := self.before_dispatch():
                return note  # paused, stopped or steered since it was looked up
            self._run.waits(delete_item.step([item["name"] for item in items], for_good))
            self._run.heard("acted", {})
            try:
                return await delete_worker.each_deleted(worker, about, for_good, word, may_begin)
            except delete_worker.Lost:  # of several, none was begun
                return delete_item.NO_ANSWER if len(about) == 1 else delete_item.NOT_LOOKED

        if asks:  # the question says whether it can be restored
            no_bin = not for_good and (await self._unless_held(asyncio.to_thread(worker.ask, {"do": "has_bin", "items": about})))["bin"] is False
            if note := await allowed(for_good, no_bin):
                return False, note
            for_good = for_good or no_bin
        results = await deleted(for_good)
        if not asks and not isinstance(results, str) and delete_item.had_no_bin(results):  # Windows told so right before, and nothing is deleted
            if note := await allowed(False, True):
                return False, note
            results = await deleted(True)
        if isinstance(results, str):
            return False, results
        if self.ask_first is not None:
            self.ask_first.went((), None)  # what the windows showed before is old now
        done, text = delete_item.is_done(results), delete_item.told(results, items)
        return done, text if done or self._confirmations.withdrawals == withdrawn else f"{text}\n{delete_item.STEERED}"

    async def _hands_off_first(self) -> None:
        """If you are using the mouse or keyboard, wait for Resume before the agent takes them."""
        if self._hands_off is None or not self._hands_off.user_active():
            return
        self._arbiter.signal(user_input(YOU_MOVED))
        await self._arbiter.admit()

    def _key_question(self, title: str, taking_over: bool, keys: bool, pressed: Pressed, shortcut: _Shortcut | None) -> tuple[str, str]:
        if shortcut:
            question, allow = shortcut.question(instruction(title)), PLAIN_ALLOW
        elif taking_over:
            into = self._name(self._keys_go_to) if keys else None
            question, allow = take_over_question(title, into), TAKE_OVER_ALLOW
        else:
            question, allow = question_for(title), allow_for(title, pressed)
        return naming_keys(question, pressed), allow

    async def _ask(self, title: str, command: Found | None, close: WindowClose, closing: tuple[Named, ...], shown: dict | None,
                            taking_over: bool, keys: bool, pressed: Pressed, shortcut: _Shortcut | None, past_bin: str | None) -> bool:
        if command is not None:
            title = self._command_question(title, command, shown)
            shown = {**(shown or {}), "whole": True}
        title = close.question(title, closing, self.scrub)
        if past_bin is not None:  # told besides all the rest
            title = Message(past_bin, step=instruction(title) or Message("ask.press", key="Delete", where="Explorer"))
        return await self._answer(*self._key_question(title, taking_over, keys, pressed, shortcut), shown)

    async def _answer(self, question: str, allow: str, shown: dict | None = None) -> bool:
        request_id, answer = self._confirmations.open()
        outcome, withdrawn = self.outcome, self._confirmations.withdrawals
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
