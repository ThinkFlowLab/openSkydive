"""Open the app a spoken request asks for before the brain's first call (on unless OPENSKYDIVE_OPEN_FIRST=0).

For "打开计算器，算 12*7" with Calculator closed the brain spent its first call (about 1.6 s on the Mac) only on
reading Calculator, which opens it. With the switch on:

* The ear (the live voice model) names the app in the start_task call it already makes (``open_app``), and says
  whether opening it is the whole request (``only_open``). The model judges what the words mean, in any language:
  "别打开计算器", "计算器怎么用", "打开计算器……算了" and an app named inside words to be typed name no app to open.
  ``LiveVoice`` keeps the two fields for the words it sends (``Hints``); nothing else of them leaves this computer.
* When that task starts, the bridge lists the closed apps with the running ones, in the same driver call
  (``with_closed``; on Linux and Windows only the closed app of the ear's exact name, with the installed
  ones whose longer name holds it); only the running ones go to the model, as before. The ear's name must be one
  closed app's name or another name of it, and the request's words must have that name, in any case ("打开
  calculator": the ear writes the words too), and no app's longer name (``choose_open``): a name the ear made up or
  translated opens nothing.
* The bridge then opens and reads it with the code the model would write (reading a closed app opens it), through
  the model's own path (``RealAgent._take_first_look``): code_check, the run's Authorizer (Private mode, app sharing,
  the gate), pause and stop. The model gets it as its first call with a note saying openSkydive made it.
* When the ear said that opening is the whole request and the open succeeded, the task ends there with no model call.

A running app is read as before (first_look.py), never opened again; the one the ear names is read when the words have
its name in another case too (``running_named``).

No model hears a typed task, or one that another program hands over (MCP), and the ear may name no app for a spoken
one. Such a task opens an app first only when all of it is the one command to open that app (``typed``: "打开计算器", "open
Calculator"), with the same checks of the name. Any more words may take the command back or ask something else
("打开计算器，算了"), and are the brain's.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass

from .first_look import OWN_APP, _names, running_apps
from .instant import whole_command

SWITCH = "OPENSKYDIVE_OPEN_FIRST"

OPEN_APP = {"type": "string", "description": (
    "The app the user clearly asks you to open or to use now for this task, as they named it; otherwise an empty "
    "string. A request about an app is not a request to open it: an app the user only mentions, asks about, reports a "
    "problem with, says not to open, calls off, or wants closed, moved or removed stays empty, and so does an app "
    "named only inside words to be typed or sent.")}
ONLY_OPEN = {"type": "boolean",
             "description": "True only when opening that app is the whole request, with nothing to do in it."}

# A line of its own, unquoted: every app line starts with a name in repr's quotes, so no app name or window title
# can make this line (split_listing compares whole lines).
CLOSED_MARK = "--- closed apps"
# Run in place of restart.OPENING_LIST: the same lines for the model, then the closed apps in the same line format
# with 0 windows, from the same list_apps call. Only an entry with a platform identity that no running app has. When a
# running app with a window has no identity, what is closed cannot be told: Linux lists a gnome-calculator (or a
# Firefox) the user started apart from its installed entry, and reading that entry starts a second (GPU run 12-22;
# review of 73797e7a). Then no app is listed, and the brain opens what it needs, as with the switch off. A windowless
# process without identity does not count: this Mac has 4 of 96 running, none with a window (12-22).
_LISTED = "apps = [a for a in computer.list_apps() if a.is_running]\n"
CLOSED_LIST = ("\nprint(" + repr(CLOSED_MARK) + ")\n"
               "ids = {a.identifier for a in apps if a.identifier}\n"
               "if all(a.identifier or not a.visible_window_count for a in apps):\n"
               "    for a in every:\n"
               "        if not a.is_running and a.identifier and a.identifier not in ids:\n"
               "            also = [n for n in dict.fromkeys(a.aliases or ()) if n != a.display_name]\n"
               "            print(repr(a.display_name), 0,\n"
               "                  'window(s)' + (', also ' + ', '.join(map(repr, also)) if also else ''))")


# On Linux and Windows the driver itself (patch 0011) says which app of one name is installed and not running, by what
# each system can tell: Linux has no identity for a running app, so there it is the processes' and windows' own
# evidence, and Windows lists running apps only, so there it is a lookup of the name and no process that may be the
# app's. The rows need no check here. After that app come the installed ones whose longer name holds its name; they
# may be running, and are never opened: they only tell open_or_why that the words name another app.
NAMED_CLOSED_LIST = ("\nprint(" + repr(CLOSED_MARK) + ")\n"
                     "for a in every:\n"
                     "    if not a.is_running:\n"
                     "        also = [n for n in dict.fromkeys(a.aliases or ()) if n != a.display_name]\n"
                     "        print(repr(a.display_name), 0,\n"
                     "              'window(s)' + (', also ' + ', '.join(map(repr, also)) if also else ''))")


def with_closed(opening: str, app: str = "", platform: str | None = None) -> str:
    """The opening listing's code, listing the closed apps too: on macOS all of them (see CLOSED_LIST), on Linux and
    Windows the one ``app`` names and those whose longer name holds its, if any. Without ``app`` (the names that go
    with a name no app answers to) every system lists what a plain list_apps gives: patch 0011 refuses an empty name."""
    if not opening.startswith(_LISTED):
        raise ValueError("the opening listing changed: list the closed apps another way")
    every, closed = ("computer.list_apps()", CLOSED_LIST)
    if app and (platform or sys.platform) != "darwin":
        every, closed = (f"computer.list_apps(closed={app!r})", NAMED_CLOSED_LIST)
    return f"every = {every}\napps = [a for a in every if a.is_running]\n" + opening[len(_LISTED):] + closed


OPENED_NOTE = ("\n(openSkydive made this call before your first turn, not you: the request asks for {app}, which was "
               "not running, so openSkydive opened it and read its window. Nothing else was done.)")
# On Windows, for an open whose read shows no window of the app: it was tried, and that is all there is to
# say. macOS and Linux have apps that open without a window, so there a read that worked says "opened", as before.
NO_WINDOW_NOTE = ("\n(openSkydive made this call before your first turn, not you: the request asks for {app}, which was "
                  "not running, so openSkydive tried to open it. No window of {app} is there yet, so do not say "
                  "that it is open: read it again first.)")
# For an open that failed or was cut (at code_loop.PREPARE_LIMIT, by a pause): it may have been sent, and cannot be
# taken back. The bridge does not open the app a second time.
UNFINISHED_NOTE = ("\n(openSkydive made this call before your first turn, not you: the request asks for {app}, which "
                   "was not running. The call did not finish, so {app} may still be opening or may be open already. "
                   "See what is running with computer.list_apps() before you open it or act in it.)")


def enabled(env) -> bool:
    """On unless OPENSKYDIVE_OPEN_FIRST is 0."""
    return (env.get(SWITCH) or "").strip() != "0"


def offered(env, platform: str | None = None) -> bool:
    """Whether the ear is given start_task's two extra fields: with the switch on, where the driver can tell a closed
    app from a running one (macOS lists both with their identity; Linux and Windows with patch 0011), with the default
    agent and not the Qwen brain (neither opens). Elsewhere the ear's tools stay as they were."""
    from . import agent_choice, driver_patches, live_brain

    if not enabled(env) or not ((platform or sys.platform) == "darwin" or driver_patches.offers_closed_apps()):
        return False
    try:
        return agent_choice.chosen(env) and not live_brain.chosen(env)
    except ValueError:  # a misspelt choice: the agent refuses to start, and nothing opens
        return False


CARRY_S = 300.0  # a follow-up after this long is a new start: the open is not carried to it
CARRIED_NOTE = ("(Earlier in this conversation openSkydive opened {app} and read its window before the model's first "
                "call; opening it was the whole request, and that task ended. The window may have changed since, and "
                "the element numbers of that read are not current: read {app} again before acting on it.)")


def carried(app: str) -> tuple[dict, dict]:
    """The open-only task's open, for the conversation's next run: the call, and what was done instead of the
    window it read."""
    from .first_look import exchange, look_code

    return exchange(look_code(app), f"Open {app}", CARRIED_NOTE.format(app=app))


_CJK = re.compile(r"[\u4e00-\u9fff]")  # as live_brain.py tells a Chinese request for its step titles


def only_answer(app: str, request: str | None = None) -> str:
    """The task's answer when opening the app was all of it, in the request's language as the brain's would be."""
    return f"已打开{app}。" if _CJK.search(request or "") else f"Opened {app}."


FIELDS = ("open_app", "only_open")
# The ear's one tool (live_port.INTENT_TOOL, #284) takes them with any kind; only a request's are kept (live_voice).
_FOR_A_REQUEST = "Only for kind request; leave it out for any other kind. "


def with_open_fields(tools) -> tuple[dict, ...]:
    """The ear's tools with the two extra fields: on ``intent`` for a request (optional), on ``start_task`` (the tools
    before it) required; the others as they are."""
    out = []
    for tool in tools:
        if tool["name"] == "intent":
            params = tool["parameters"]
            tool = {**tool, "parameters": {**params, "properties": {
                **params["properties"],
                "open_app": {**OPEN_APP, "description": _FOR_A_REQUEST + OPEN_APP["description"]},
                "only_open": {**ONLY_OPEN, "description": _FOR_A_REQUEST + ONLY_OPEN["description"]}}}}
        elif tool["name"] == "start_task":
            params = tool["parameters"]
            tool = {**tool, "parameters": {**params, "required": [*params.get("required", []), "open_app", "only_open"],
                                           "properties": {**params["properties"], "open_app": OPEN_APP,
                                                          "only_open": ONLY_OPEN}}}
        out.append(tool)
    return tuple(out)


@dataclass(frozen=True)
class Hint:
    app: str
    only: bool
    at: float


class Hints:
    """The ear's open_app and only_open for the words of the request it just sent, until that task takes them."""

    TTL_S = 5.0  # the app starts a spoken request at once; a typed task with the same words later is not it

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._by_words: dict[str, Hint] = {}

    def remember(self, words: str, app, only) -> None:
        app = str(app or "").strip()
        if not app:
            return
        self._by_words = {w: h for w, h in self._by_words.items() if self._clock() - h.at <= self.TTL_S}
        self._by_words[words.strip()] = Hint(app, only is True, self._clock())

    def take(self, words: str | None) -> Hint | None:
        """The hint for the task that starts now, if it is the spoken one. Only the very next task may be: every
        hint goes, whichever task starts."""
        hint = self._by_words.get((words or "").strip())
        self._by_words = {}
        return hint if hint is not None and self._clock() - hint.at <= self.TTL_S else None


# Not "start": "start music" asks to play, also where an app is called Music.
_OPEN = re.compile(r"(?:open|launch)\s+(?:the\s+)?(.+)|(?:打开|启动)\s*(.+)", re.IGNORECASE)


def typed(words: str | None) -> Hint | None:
    """The hint of a request for which no ear named an app: the whole of it is a command to open what may be an app's
    name. Whether it is one is told by the apps of this computer (``open_or_why``), so other words open nothing."""
    said = _OPEN.fullmatch(whole_command(words) or "")
    return Hint(said[1] or said[2], True, time.monotonic()) if said else None


HINTS = Hints()  # one bridge process: LiveVoice remembers, the agent takes (an in-memory app list may replace it)


def split_listing(text: str | None) -> tuple[str | None, list[tuple[str, int, tuple[str, ...]]]]:
    """(what the model is given: the running apps, the closed apps as running_apps reads them)."""
    lines = (text or "").split("\n")
    if CLOSED_MARK not in lines:  # the mark's own line, never a name that contains it
        return text, []
    at = lines.index(CLOSED_MARK)
    return "\n".join(lines[:at]).rstrip("\n") or None, running_apps("\n".join(lines[at + 1:]))


def _resolve(said: str, apps) -> str | None:
    """The one app the ear's name is: equal to one of its names, case aside. Not the start of a name: "Microsoft"
    for "Microsoft Teams" is not Microsoft Edge (review of 73797e7a)."""
    said = said.strip().lower()
    if not said:
        return None
    exact = {name for name, _, others in apps if said in (n.lower() for n in (name, *others))}
    return exact.pop() if len(exact) == 1 else None


def _names_a_longer(request: str, app: str, names, apps) -> bool:
    """Whether the words have, in any case, another app's name that holds one of this app's names and more."""
    others = [n for name, _, rest in apps if name != app for n in (name, *rest)]
    return any(_names(request, n, any_case=True) for n in others
               if any(m.lower() in n.lower() and m.lower() != n.lower() for m in names))


def running_named(said: str, request: str, running, closed) -> str | None:
    """The running app with a window that the ear names, when it is the only app of that name and the words have the
    name in any case; or None. Read, never opened."""
    apps = [(name, windows, tuple(rest[0]) if rest else ()) for name, windows, *rest in [*running, *closed]]
    app = _resolve(said or "", apps)
    names = next(((name, *others) for name, windows, others in apps if name == app and windows > 0), ())
    if any(n.strip().lower().startswith(OWN_APP) for n in names) or _names_a_longer(request, app, names, apps):
        return None
    return app if any(_names(request, n, any_case=True) for n in names) else None


def choose_open(said: str, request: str, running, closed) -> str | None:
    """The closed app to open, as the listing names it, or None."""
    return open_or_why(said, request, running, closed)[0]


def open_or_why(said: str, request: str, running, closed) -> tuple[str | None, str]:
    """(The closed app to open or None, why: a fixed word for the run log, which never has a name)."""
    apps = [(name, 0, tuple(rest[0]) if rest else ()) for name, _, *rest in [*running, *closed]]
    app = _resolve(said or "", apps)
    if app is None:
        return None, "unknown"  # no app of that name was listed, or several were
    if app not in {name for name, *_ in closed}:
        return None, "running"  # read as today
    others = next(rest for name, _, rest in apps if name == app)
    names = (app, *others)
    lowered = {n.lower() for n in names}
    if any(n.lower() in lowered for name, _, *rest in running for n in (name, *(rest[0] if rest else ()))):
        return None, "running"  # a running app has one of its names: it may be that app, and is read, not opened again
    if any(n.strip().lower().startswith(OWN_APP) for n in names):
        return None, "own_app"
    if not any(_names(request, n, any_case=True) for n in names):
        return None, "not_in_words"  # the words do not name it: a name the ear made up or translated opens nothing
    if _names_a_longer(request, app, names, apps):
        return None, "longer_name"  # the words name another app whose name holds this one's (科学计算器, not 计算器)
    return app, "chosen"
