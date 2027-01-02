"""The openJiuwen computer-use agent behind the AgentPort.

Nothing here can run without the computer-use library, so it is kept to
wiring: every decision lives in a module that is tested without it.
"""

import asyncio
import concurrent.futures
import contextvars
import json
import logging
import sys
import time
from typing import Any, Awaitable, Callable, Mapping, NamedTuple

from . import app_switch, code_loop, point_labels
from .agent_port import Authorize, OnEvent
from .chords import windows_input
from .code_check import KNOWN, check
from .after_pause import CHANGED, READ_NOW, UNSEEN, aims_of, covers, same_window, whole_window
from .code_loop import (CLEARED_SAID, NAMES_GONE, PAUSED_NAMES_GONE, VARIABLES, Cut, Worker, begin_run, limited,
                        reset_when_held)
from .app_bindings import Aim, Bindings, resolve
from .element_check import LOOK_TITLE, RECHECK_AFTER, ElementCheck, aimed, not_held
from .driver_connection import FORGET, RESET_TOOL, kept
from .driver_options import background_input
from .id_ledger import (OLD_NUMBERS_NOTE, PLANNED_BEFORE, READ_FOR_YOU, RENUMBERED_SAID, STALE_IDS, UNREAD, UNREAD_READ,
                        WINDOW_FOR_KEYS, IdLedger, apps_used, kept_behind, names_a_window, one_app, plan_app, shows_window)
from .model_config import (
    ANTHROPIC_CLIENT,
    ConfigError,
    CHATGPT,
    DROP_OUTDATED_THINKING,
    THINKING_BINDING_BETA,
    ModelSettings,
    checks_thinking_history,
    for_provider,
    reasoning_request,
    routing_request,
    from_env,
)
from . import driver_patches, model_proxy
from .messages import Message
from .gate import is_input
from .driver_warm import CONNECT_AND_LIST, CONNECT_ONLY, CONNECT_TITLE, Warmth
from .plan_access import PlanAccess
from .plan_runner import behind_note
from .window_frames import app_of
from .openjiuwen_shapes import AgentFailed, Call, answer_text, argument_names, as_sent, read_call
from .first_look import exchange, look_code, named_apps, running_apps
from .foreground import while_wanted
from . import open_first
from .read_ahead import aside, read_ahead, read_answers_ahead
from .restart import Refresher, with_apps
from .point_labels import GivenPictures, PointLabels, Seen, to_ask_about
from .screen_text import recognizer
from .screenshot_budget import ScreenshotBudget
from .task_outcome import app_step
from .undo_log import typed_fields
from . import undo_recording
from .undo_recording import Recording

GATED_TOOL = "computer_use"
MAX_NUMBERS = 100_000  # element numbers of one driver session, about 20 MB (400,000 took 80 MB): the next task gets a new one
DENIED = "permission denied"  # the macOS helper's error ends so: "screen recording permission denied"
KEYLESS = "not-needed"
NOT_INSTALLED = Message("failed.notInstalled")
# With no outputs of its own, openJiuwen's records reach only the root logger and the scrubbed stderr.
OPENJIUWEN_LOGS = {"output": [], "interface_output": [], "performance_output": []}
NO_RUN = "Not run: no task is running."
UNREADABLE = "Not run: the arguments were not one JSON object with a code string. Send the call again."
ARGUMENTS = frozenset(("title", "code"))  # what the driver's computer_use takes; it refuses a call with any other
CHECK_FAILED = "Not run: openSkydive could not check this step. Write it another way, or finish."
# The argument that marks a computer_use call for the driver (patch 0009), which sends it as request metadata, never to
# the server: "model", whose result the model gets, and "judged", the bridge's read of an element the gate judges next.
BASELINE = "_baseline"
# The argument that gives the driver the lines the person agreed to have pasted into a terminal (patch 0047).
AGREED_PASTE = "_agreed_paste"
# The argument that lets the driver press keys on the person's keyboard for a Windows app in front (patch 0069).
FRONT_KEYS = "_front_keys"
# The argument that tells the driver how many milliseconds the first look's reads may go on collecting (patch 0072).
READ_WITHIN = "_read_within"
READ_RESERVE = 2.0  # seconds of the first look's time kept for checking, writing out and returning what was read
# Patch 0071 refuses the shortcuts listed by the bridge at dispatch.
ASK_FIRST = "_ask_first"
# Set while the bridge runs a call of its own through the model's path whose text the model does not get (the outcome's
# readback, an open that is the whole request): the call is not marked (patch 0009).
_FOR_THE_BRIDGE: contextvars.ContextVar[bool] = contextvars.ContextVar("for_the_bridge", default=False)
# Set while the bridge makes its first look: that call's part of the limit on getting ready (code_loop.PREPARE_LIMIT).
_PREPARING: contextvars.ContextVar["_Preparing | None"] = contextvars.ContextVar("preparing", default=None)
LOOK_TIMEOUT = 120.0  # a look of the bridge's own on the driver connection, as jiuwen_agent.DRIVER_TIMEOUT

_LOG = logging.getLogger(__name__)


class _Preparing:
    """The seconds left for the first look, and whether it was cut there."""

    def __init__(self, left: float):
        self.left = left
        self.until = time.monotonic() + left
        self.cut = False


def _ignore(kind: str, data: dict[str, Any]) -> None:
    """No run is listening."""


async def _refuse(title: str, code: str, **options: Any) -> str | None:
    """No run is in charge, so nothing may be done, whatever the call asks with (the Authorizer's options)."""
    return NO_RUN


class RealAgent:
    """Builds the agent once, at ``warm`` or on first use, and keeps it for the life of the bridge."""

    # The texts of the id ledger (id_ledger.py), which every brain's calls go through here.
    STALE_IDS = STALE_IDS
    RENUMBERED_SAID = RENUMBERED_SAID
    # Whether the model is asked again only once a pause is over: what a call cut by a pause may then say of it.
    _asks_after_pause = False

    def __init__(self, env: Mapping[str, str], *, other_apps: bool = False, plan_access: PlanAccess | None = None):
        """``other_apps``: the model may be told of apps besides the one it works in (never in Private mode).
        ``plan_access``: where the token of a ChatGPT plan comes from."""
        self._env = env
        self._plan_access = plan_access
        self._other_apps = other_apps
        self._screenshots = ScreenshotBudget()
        self._agent = None
        self._beside = None  # the same model, asked beside the work (``judge``)
        self._building: asyncio.Future | None = None  # the build under way in a worker thread, if any
        self._on_event: OnEvent = _ignore
        self._authorize: Authorize = _refuse
        self._refresher: Refresher | None = None
        self._runs = 0  # runs going on, waiting for the build included: a close put off to the build's end skips
        self._offers_watch = False  # whether the model has watch_and_click (code_loop's notes point to it)
        self._offers_plan = False  # whether the model has run_plan (the default agent's rail says so)
        self._offers_look = False  # whether a run starts with the bridge's first look (an agent with a rail to give it)
        self._look: tuple[dict, dict] | None = None
        self._hints = open_first.HINTS  # the ear's app to open for a spoken request (open_first.py)
        self._opened_only: str | None = None  # the app opened when that was the whole request: no model call
        # That open, as the model's call and reply, kept for the conversation's next run (a follow-up): the brain
        # then knows what was done in the turn it did not see.
        # Only what was done, not the window it read: its element numbers are not current by then. Not after
        # open_first.CARRY_S (review of 73797e7a).
        self._carried: tuple[str, float, tuple[dict, dict]] | None = None
        self._clock = time.monotonic
        self._worker = Worker()  # the driver's worker, and what a pause or a stop between calls does to it (code_loop.py)
        # Connected before a task (driver_warm.py), one that still waits for the agent's build included.
        self._warmth = Warmth(self._worker, lambda: self._runs > 0 and self._agent is not None)
        self._task_going = False  # a task of several runs (JiuwenAgent's follow-ups) clears the worker at its end
        # The driver session is the ledger's: counted up at each reset of the worker (a stop, and a call cut by a
        # pause or at its limit, all reset it through ``Worker.reset``), after which the driver numbers the elements anew. A driver
        # connection replaced or restarted, or one that resets by itself after a cancelled call, counts too
        # (``_driver_renewed``).
        self.ledger = IdLedger()  # which element numbers the model may use, per driver session (id_ledger.py)
        self._conversation: str | None = None  # the last run's
        self._pictures = GivenPictures()
        self._holds_ended = 0  # how often the last run had been held when it ended
        self._unchecked_task: Authorize | None = None  # the task whose clicks at a point are no longer read: one read was cut short
        self._bindings = Bindings()  # the app handles earlier calls left in the worker (app_bindings.py)
        self._denied = False  # macOS denied the driver a permission in this task
        self._takes_agreed: bool | None = None  # whether the driver has patch 0047
        self._takes_front: bool | None = None  # whether the driver has patch 0069
        self._takes_read_within: bool | None = None  # whether the driver has patch 0072's limit on collecting
        self._baseline: bool | None = None  # whether the driver keeps what the model saw of each element (patch 0009)
        self._toolkit = None
        # The driver connection made beside the agent's build (``_begin_early``), until the agent has it: what its maker
        # leaves, and the connection once it started.
        self._early: concurrent.futures.Future | None = None
        self._early_connection: Any = None
        self._dropping: asyncio.Future | None = None  # the close of one that no agent took
        self._driver: int | None = None  # the identity of the driver connection's session, as last seen
        self._self_reset = False  # whether the connection was last seen about to reset its worker by itself

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize,
                  held: int | None = None) -> str:
        """``held``: the run's ``holds`` as the request began, from a caller that has waited for something since."""
        self._runs += 1
        if held is None:
            held = getattr(authorize, "holds", 0)  # a pause since then, one that is over too, counts
        try:
            agent = await self._built()
            self._screenshots.begin(conversation_id)
            self._on_event, self._authorize = on_event, authorize
            if self._refresher is not None:
                self._refresher.started()
            new_task = authorize is not self._worker.task
            begin_run(authorize, self._worker)
            if hasattr(authorize, "reads_with"):
                authorize.reads_with(self._bridge_look, self._driver_renewed)
            # Code a call left running (a thread, another program) ends at a pause or a stop between calls too.
            watching = asyncio.ensure_future(
                reset_when_held(authorize, self._worker, self.ledger.paused if self._looks_after_pause(authorize) else None))
            self._look, self._opened_only = None, None
            if conversation_id != self._conversation:
                self._conversation = conversation_id
                self.ledger.new_conversation()
                self._worker.names_gone()  # nor were there names it knows
                self._worker.windows_left_out = False
            elif new_task and self._leaves_out_earlier():
                self.ledger.reads_left_out()  # of the tasks before it: a new conversation has none
                self._worker.windows_left_out = True
            self.ledger.began(new_task)
            if new_task and getattr(authorize, "free", True):  # one paused before it began is looked at, as after any pause
                self.ledger.next_task(self._holds_ended, self._holds())
            keep_names_of = getattr(authorize, "keep_names_of", None)
            if keep_names_of is not None:
                keep_names_of(self.ledger.labels, self.ledger.app_names)
            try:
                await self._warmth.ready(lambda event, **fields: self._mark(event, **fields))
                if self._refresher is not None and self._gives_apps():
                    words = self._asked_for()
                    hint = self._hints.take(words) if open_first.enabled(self._env) else None
                    named = "none" if hint is None else "given"
                    if hint is None and open_first.enabled(self._env) and (
                            hint := open_first.typed(words, getattr(authorize, "first_task", False) is True)):
                        named = "typed"
                    if not (self._offers_look and getattr(authorize, "acts_on_apps", False) is True):
                        # Opens only in a run that acts on apps (Act mode), as the session says.
                        hint, named = None, "none" if hint is None else "not_used"
                    # Under the watch above: the listing waits in may_look while the run is paused.
                    listing = await (self._refresher.opening(closed=hint.app)
                                     if hint and not open_first.is_place(hint.app) else self._refresher.opening())
                    self.ledger.know_apps(running_apps(listing) if listing else [])
                    old_numbers = sys.platform == "win32" and self.ledger.only_old_numbers()  # before the look adds new ones
                    if self._offers_look:
                        self._look = await self._take_first_look(listing, hint, named, held)
                    query = with_apps(query, listing, self._refresher.default_browser())
                    names_gone = self._worker.names_gone()
                    if old_numbers and not self.ledger.has_read():
                        query = OLD_NUMBERS_NOTE + query
                    elif names_gone and not self.ledger.only_old_numbers():
                        query = f"{self._worker.names_note()}\n\n{query}"
                carried, self._carried = self._carried, None
                if (self._look is None and carried is not None and carried[0] == conversation_id
                        and self._clock() - carried[1] <= open_first.CARRY_S):
                    self._look = carried[2]
                if self._opened_only is not None:  # opening it was the whole request, and it opened
                    result = {"output": open_first.only_answer(self._opened_only, self._asked_for())}
                    self._carried = (conversation_id, self._clock(), open_first.carried(self._opened_only))
                    self._look = None
                else:
                    on_event("model_asked", {})
                    result = await agent.invoke({"query": query, "conversation_id": conversation_id})
                await self._verify_outcome()
            except asyncio.CancelledError:  # a stop, which may have come before the watch above saw it
                self._worker.clear_soon()
                raise
            except Exception:
                await self._task_failed()
                raise
            finally:
                watching.cancel()
                self._holds_ended = self._holds()
                self._on_event, self._authorize = _ignore, _refuse
            await self._task_ended()
        finally:
            self._runs -= 1
            if not self._task_going:
                self.ledger.ended()
        return answer_text(result) if self._task_going else self._worker.told(answer_text(result))

    async def _verify_outcome(self) -> None:
        """A popup's parent can still show the old value in the dispatch result. Read once after
        the turn, only in the explicitly shared app, through the same gate and worker as other reads.
        Never choose an app from window text or a model response.
        """
        outcome = getattr(self._authorize, "outcome", None)
        if not outcome or not outcome.shared_app or not outcome.needs_readback() or self._toolkit is None:
            return
        code = f"computer.app({outcome.shared_app!r}).read(view='tree', full=True)"
        if await self._authorize.may_look(code) is not None:
            outcome.saw("", final=True)
            return
        if self._authorize.outcome is not outcome:
            return
        token = _FOR_THE_BRIDGE.set(True)
        try:
            result = await self._toolkit.call(GATED_TOOL, {"title": "Verify final state", "code": code})
        finally:
            _FOR_THE_BRIDGE.reset(token)
        if self._authorize.outcome is outcome:
            outcome.saw(_content(result), final=True)

    def _asked_for(self) -> str | None:
        """The user's own words, which the session gives on the run's authorizer: the request itself starts with a
        preamble naming its language (#292) and may start with hints (#291), so the words are not cut out of it."""
        return (getattr(self._authorize, "asked_for", "") or "").strip() or None

    async def _take_first_look(self, listing: str | None,
                               hint: "open_first.Hint | None" = None,
                               hinted: str = "none", held: int = 0) -> tuple[dict, dict] | None:
        """The bridge's read of the one running app the request names (first_look.py), as the model's own call and
        that call's reply, or None. Checked and run as the model's own computer_use call would be, so the overlay shows
        it, the run's limits, pause and stop apply, and its element numbers count as the model's.

        With a hint from the ear (open_first.py) naming a closed app the request names, the same read opens it first;
        the reply then says openSkydive made the call. When opening was the whole request and it opened, nothing is
        given: the run ends with no model call (``_opened_only``).

        The run log's ``first_look`` line says what was chosen from, in counts and fixed words only, never a name or
        the user's words: ``hint`` (``hinted``: the ear named an app to open or not, the words alone did, the
        ear's name fitted no app and the words' own is used ("words"), or this run does not use it),
        ``windowed`` and ``named`` (the running apps with a window, and those the request
        names as they are written), ``closed`` and
        ``open`` (with a hint: the closed apps listed, those of a longer name included, and what
        open_first.open_or_why said), ``list_ms`` (the listing, the closed app's lookup included) and,
        for a read that was made, ``ms`` (the open included) and ``cut`` (it reached the limit on getting ready, code_loop.PREPARE_LIMIT).

        On macOS the driver opens an app behind the others, so there an app that is to be opened and nothing more is
        brought forward after the read, and the run ends with no model call only when its window was seen in front
        (``open_shown``). An app that runs already is only brought forward, and not read (``why``: "shown", or "not_shown"
        when it has no window on the screen or that could not be confirmed, and the brain goes on). Both only when the whole of
        the user's words is the command to open that one app (``open_first.asked_app``), whatever the ear said, and nothing
        has held the run since it began (``held``): after a pause, a stop or a new instruction the bridge moves no window
        for it any more, and the brain goes on (``why``: "held")."""
        request = self._asked_for()
        apps = running_apps(listing) if listing else []
        closed = getattr(self._refresher, "closed_apps", [])
        only, target = hint is not None and hint.only, None
        mac = sys.platform == "darwin" and hint is not None and not open_first.is_place(hint.app)
        asked, why = open_first.asked_app(request, apps, closed) if mac else (None, "")
        if hint is not None and open_first.is_place(hint.app):
            opening, verdict = hint.app, "place"  # one of a fixed list, so there is no name to look for in the words
        else:
            # What was typed is told from the apps here, as a part of the name may look like the command's ("打开看一下").
            name = asked if asked is not None and hinted == "typed" else hint.app if hint is not None else ""
            opening, verdict = open_first.open_or_why(name, request, apps, closed) if name and request else (None, "not_asked")
        if mac:
            if why == "several":
                opening, verdict = None, why
            elif verdict == "unknown" and asked is not None:
                hinted = "words" if hinted == "given" else hinted  # the ear's name fits no app, and the words' own does
                opening, verdict = open_first.open_or_why(asked, request or "", apps, closed)
            only = only and asked is not None and opening in (asked, None)
            if only and opening is None and self._brings_forward() and asked in {name for name, *_ in apps}:
                # None when macOS knows two processes of that name, or only one without windows of its own (a menu bar app),
                # or two copies of the app.
                target = await asyncio.to_thread(open_first.process_of, asked)

        def wanted() -> bool:
            """Whether nothing has held the run or told it something new since the request began."""
            return (getattr(self._authorize, "free", True) and self._holds() == held
                    and not getattr(self, "steered", bool)())

        named = named_apps(apps, request) if request and verdict != "several" else []
        app = opening or (named[0] if len(named) == 1 else None)
        if app is None and not named and hint is not None and request and verdict != "several":
            app = open_first.running_named(hint.app, request, apps, closed)
        windowed = sum(1 for _, windows, _ in apps if windows > 0)
        seen = {"hint": hinted, "windowed": windowed, "named": len(named), "closed": len(closed), "open": verdict,
                "list_ms": getattr(self._refresher, "listing_ms", None)}
        if app is None and target is None or self._toolkit is None:
            why = ("no_words" if request is None else "no_toolkit" if app is not None else "not_listed" if not apps
                   else "several_named" if named else "none_named" if windowed else "no_window")
            self._mark("first_look", ok=None, why=why, request=request is not None, **seen)
            return None
        if getattr(self._refresher, "lookup_failed", False):
            # The words may name a closed app whose name holds the running one's (Outlook Express): not known now.
            self._mark("first_look", ok=None, why="lookup_failed", request=True, **seen)
            return None
        # What the driver took to list the apps counts too; what the user took (a pause, a question) does not.
        left = code_loop.PREPARE_LIMIT - getattr(self._refresher, "listing_driver_s", 0.0)
        if left <= 0:
            self._mark("first_look", ok=None, why="no_time", request=True, **seen)
            return None
        if target is not None:
            shown = wanted() and await self._shown(asked, wanted, _Preparing(left), target)
            self._mark("first_look", ok=None, why="shown" if shown else "not_shown", request=True, **seen)
            self._opened_only = asked if shown else None
            return None
        ends_here = mac and only and opening is not None  # only such a request ends without the brain
        if ends_here and not wanted():
            self._mark("first_look", ok=None, why="held", request=True, **seen)
            return None
        self.ledger.new_task()
        code, title = look_code(app), f"{'Open' if opening else 'Read'} {open_first.called(app)}"
        started = time.monotonic()
        call = await screen({"title": title, "code": code}, self._look_authorize(), self._offers_watch,
                            self._offers_plan)
        if not isinstance(call, Call):
            self._mark("first_look", ok=False, refused=True, **seen)
            return None
        if ends_here and not wanted():  # held while it was asked about, and let go on since
            self._mark("first_look", ok=None, why="held", request=True, **seen)
            return None
        # An open that is the whole request is given to no model when it works (``_opened_only``): its read may not
        # become what the driver compares an element with (patch 0009). One that fails is given unmarked.
        token = _FOR_THE_BRIDGE.set(bool(opening and only))
        preparing = _Preparing(left)
        prepared = _PREPARING.set(preparing)
        try:
            output = await self._toolkit.call(GATED_TOOL, dict(call.arguments))
        finally:
            _PREPARING.reset(prepared)
            _FOR_THE_BRIDGE.reset(token)
        ok = bool(getattr(output, "success", False))
        self._mark("first_look", ok=ok, ms=round((time.monotonic() - started) * 1000, 1), chars=len(_content(output)),
                   **({"opened": True, "only": hint.only} if opening else {}),
                   **({"cut": True} if preparing.cut else {}), **seen)
        content = _content(output)
        opened = await self._opened_after_read(ok, content, opening, hinted, preparing)
        behind = opened and sys.platform == "win32" and kept_behind(content)
        if opening and content.strip():
            note = (open_first.BEHIND_NOTE if behind else open_first.OPENED_NOTE if opened else
                    open_first.NO_WINDOW_NOTE if ok else open_first.UNFINISHED_NOTE)
            content += open_first.noted(note, app)
        done = only and bool(opening) and opened and not behind
        if done and ends_here:
            done = wanted()
            # The driver opens an app by its name: only the process of the app that was listed as closed is shown.
            target = await asyncio.to_thread(open_first.process_of, app, self._refresher.closed_ids) if (
                done and self._brings_forward()) else None
            if self._brings_forward() and (target is None or not await self._shown(app, wanted, preparing, target)):
                done, content = False, content + open_first.NOT_IN_FRONT_NOTE.format(app=app)
        if done:
            self._opened_only = app  # the run ends with no model call; the exchange is kept for a follow-up
        # Given even when the read failed: the model sees the failure and the toolkit's notes, as for its own read.
        # A reply with nothing in it is not given: some providers refuse an empty tool result.
        return exchange(call.code, call.title, content) if content.strip() else None

    def _brings_forward(self) -> bool:
        """Whether this run brings the apps it works in forward on macOS: in Act mode, not in Background mode."""
        return sys.platform == "darwin" and getattr(self._authorize, "_show", None) is not None

    async def _shown(self, app: str, wanted: Callable[[], bool], preparing: _Preparing,
                     target: "app_switch.MacTarget") -> bool:
        """Whether the person sees the window of this process of the app on top now, brought there if needed while it is
        ``wanted``."""
        left = preparing.until - time.monotonic()
        if preparing.cut or left <= 0 or await self._may_look(look_code(app)) is not None or not wanted():
            return False
        started, shown = time.monotonic(), False
        try:
            async with asyncio.timeout(left):
                shown = await while_wanted(lambda still: open_first.shown_in_front(app, still, target), wanted)
        except Exception:  # noqa: BLE001 - as Authorizer's _bring_forward: not shown, and the brain goes on with what was read
            _LOG.warning("Could not confirm the opened app in front", exc_info=True)
        self._mark("open_shown", in_front=shown, ms=round((time.monotonic() - started) * 1000, 1))
        return shown and wanted()

    async def _opened_after_read(self, ok: bool, content: str, opening: str | None, hinted: str, preparing: _Preparing) -> bool:
        if ok:
            return sys.platform != "win32" or names_a_window(content)
        if not opening or hinted != "typed":
            return False
        return await self._verified_launch(opening, preparing)

    async def _verified_launch(self, app: str, preparing: _Preparing) -> bool:
        if sys.platform not in ("darwin", "linux") or preparing.cut or open_first.is_place(app):
            return False
        left = preparing.until - time.monotonic()
        if left <= 0:
            return False
        holds = getattr(self._authorize, "holds", 0)
        code = open_first.foreground_code(app)
        try:
            async with asyncio.timeout(left):
                active = await self._in_foreground(app, code)
        except (OSError, TimeoutError):
            active = False
        if await self._may_look(code) is not None:
            return False
        return active and holds == getattr(self._authorize, "holds", 0)

    async def _in_foreground(self, app: str, code: str) -> bool:
        if sys.platform == "linux":
            if await self._may_look(code) is not None:
                return False
            if not await asyncio.to_thread(app_switch.first_focus) or await self._may_look(code) is not None:
                return False
            return await asyncio.to_thread(app_switch.linux_in_front, app)
        reply = await self._bridge_look(code)
        return not isinstance(reply, str) and reply.ok and reply.text.strip() == "True"

    def took_first_look(self) -> tuple[dict, dict] | None:
        """The first look not yet given to the model, once (the agent's first-look rail gives it)."""
        look, self._look = self._look, None
        return look

    def _look_authorize(self) -> Authorize:
        """What asks about the first look: the run's authorize, as the model's computer_use calls are asked here."""
        return lambda title, code: self._authorize(title, code)

    def _mark(self, event: str, **fields) -> None:
        """A line in the run log, where the agent keeps one (JiuwenAgent)."""

    def _gives_apps(self) -> bool:
        """Whether this run's request is given the apps listed at its start (restart.py): every run of this agent."""
        return True

    def _leaves_out_earlier(self) -> bool:
        """Whether a new task's model no longer has the windows that earlier tasks read (earlier_tasks.py)."""
        return False

    async def _task_ended(self) -> None:
        """A task ended as usual: the driver is kept for the next one, without what this one's code left in it."""
        if not self._task_going:
            await (self._worker.clear() if self._begins_anew() else self._worker.end_task())
            self._bindings.forget()

    def _begins_anew(self) -> bool:
        """Whether the driver is reset although the task ended as usual: it gave many numbers, which it keeps in memory; or
        macOS denied it something, and a permission given since may count only for a helper that starts after it."""
        denied, self._denied = self._denied, False
        return denied or self.ledger.labels.highest >= MAX_NUMBERS

    async def _task_failed(self) -> None:
        """How far its code came is not known: the driver begins anew."""
        if not self._task_going:
            await self._worker.clear()

    async def private_mode(self, on: bool) -> None:
        """Private mode was chosen or left: the driver keeps nothing it read before."""
        await (self._worker.let_go() if on else self._worker.keep_again())

    async def history_shortened(self) -> None:
        """Window text the model was given was cut out of its conversation (jiuwen_rails.HintRail)."""
        await self._worker.forget_shown()

    async def clear(self) -> None:
        """Reset the driver's worker if anything ran in it since its last reset: a stop with no task going."""
        await self._worker.clear()

    @property
    def judge(self) -> Callable[[str], Awaitable[str]] | None:
        """Asks the configured model one question beside the work (ask_first.py); None where none is configured."""
        try:
            from_env(self._env)
        except ConfigError:
            return None
        return self._judged

    async def _judged(self, question: str) -> str:
        await self._built()  # what a model needs is loaded by then
        if self._beside is None:
            self._beside = self._model(from_env(self._env), beside=True)
        began = time.perf_counter()
        reply = await self._beside.invoke([{"role": "user", "content": question}])
        self._mark("judged", ms=round((time.perf_counter() - began) * 1000))
        return reply.content if isinstance(reply.content, str) else ""

    async def _built(self):
        """The agent, built on first use in a worker thread: the build takes seconds (3.2 s on the desktop),
        and on the event loop it held up everything else meanwhile, the session's watch for your mouse and
        keyboard and a pause or a stop included.

        Runs that come during the build wait for that one build, not a second one. A stop cancels only the
        run's wait: the build goes on in its thread (a thread cannot be interrupted) and the next run uses the
        agent it leaves. ``_build`` only returns the agent, so nothing can take it while it is half made: the
        future's result is kept in ``_agent``, on the event loop, once the build has ended. A run that comes in
        the same loop step as that end may be given the result through the shield while ``_agent`` is still
        None, which is the same agent. A build that fails is tried again by the next run.
        """
        if self._agent is not None:
            return self._agent
        self.warm()
        self._warmth.warm(CONNECT_ONLY)  # for this run, meanwhile
        return await asyncio.shield(self._building)

    def warm(self) -> None:
        """Start the build now unless an agent is built or being built. It looks at nothing on screen and acts on
        nothing. A build that fails is tried again by the next run. On Windows the driver connection starts beside it."""
        if self._agent is None and self._building is None:
            self._warmth.expect()
            self._begin_early()
            self._building = asyncio.ensure_future(asyncio.to_thread(self._build))
            self._building.add_done_callback(self._build_ended)

    def _begin_early(self) -> None:
        """Start the driver connection beside the build (Windows). Most of the build is loading openJiuwen, which the
        connection does not need: 5.7 s, and only after it came the driver's 2.7 s, so a task given in the first seconds
        waited 3 s to list the apps (Windows 10, 2026-12-27). It starts the driver's local server, as
        ``_connect_driver`` does later elsewhere, and the agent takes this same connection (``_take_connection``)."""
        if self._warmth.platform != "win32" or self._early is not None:
            return
        early = self._early = concurrent.futures.Future()
        asyncio.get_running_loop().run_in_executor(None, _make, early, self._new_connection)
        asyncio.ensure_future(self._start_early(early)).add_done_callback(_connect_failed)

    def _new_connection(self) -> Any:
        """A driver connection with the agent's configuration, not started yet; made in a worker thread."""
        try:
            from computer_use_agent.connection import McpConnection
        except ModuleNotFoundError as error:
            raise AgentFailed(NOT_INSTALLED) from error
        driver_patches.require()
        return kept(McpConnection(self._config().mcp_config()))

    async def _start_early(self, early: concurrent.futures.Future) -> None:
        try:
            connection = await asyncio.wrap_future(early)
            if self._early is not early:
                return  # the build ended first, and starts it (``_build_ended``); or it was dropped
            await connection.start()
        except Exception:
            if self._early is early:
                self._early = None  # a build that has not taken it makes its own
            raise
        if self._early is early:
            self._early_connection = connection
            self._use_driver()
            self._warmth.catch_up()

    def _take_connection(self, toolkit: Any) -> None:
        """Give the agent's toolkit the connection made beside its build, if there is one: never two drivers."""
        early = self._early
        if early is None:
            return
        try:
            toolkit.connection = early.result()  # in the build's thread
        except Exception:  # noqa: BLE001 - the toolkit keeps its own, whose start meets the failure again
            return

    def _drop_early(self) -> None:
        """The build failed: the connection made beside it is closed, and the next build makes another."""
        early, self._early, self._early_connection = self._early, None, None
        self._warmth.use(None)
        if early is None:
            return
        self._worker.set_reset(None)
        self._worker.set_forget(None)
        self._dropping = asyncio.ensure_future(self._close_early(early))
        self._dropping.add_done_callback(_close_failed)

    async def _close_early(self, early: concurrent.futures.Future) -> None:
        try:
            connection = await asyncio.wrap_future(early)
        except Exception:  # noqa: BLE001 - none was made: ``_start_early`` said so
            return
        await connection.close()

    def _connection(self) -> Any:
        """The driver connection: the agent's, or the one started before it."""
        early = self._early_connection
        return early if early is not None else getattr(self._toolkit, "connection", None)

    def warm_driver(self, allowed: Callable[[], bool] = lambda: True) -> bool:
        """The user starts to speak with no task going: on Windows, start the driver's worker and connect it, for the task
        they may say (driver_warm.py). It reads nothing on screen and acts on nothing. ``allowed`` as in ``get_ready``.
        Whether it started to, or will once the driver is there."""
        return self._warmth.warm(CONNECT_ONLY, allowed)

    def get_ready(self, allowed: Callable[[], bool] = lambda: True) -> bool:
        """The user opens the bar with no task going: as ``warm_driver``, and the apps are listed once, for the driver's
        slow first listing to be over; nothing uses the list. ``allowed`` says whether the apps may still be listed. Whether it started to."""
        return self._warmth.warm(CONNECT_AND_LIST, allowed)

    def _build_ended(self, building: asyncio.Future) -> None:
        self._building = None
        # The error is taken here too: a run stopped during the build no longer waits for it.
        if not building.cancelled() and building.exception() is None:
            self._agent = building.result()
            self._early = self._early_connection = None  # the agent's own now
            self._connect_driver()
            self._warmth.catch_up()
        else:
            self._drop_early()

    def _connect_driver(self) -> None:
        """Start the driver connection now that the agent is built (``warm``, when the bridge starts), unless it started
        beside the build (``_begin_early``), instead of at the first task's first call: on the Mac that task listed the
        apps in 0.70 s against 0.46 s for later ones, the difference being the driver's server starting (run logs,
        2026-12-22). Starting it reads nothing and acts on nothing: it starts the driver's local server and asks it for its tools. A failure is left to the first call,
        which meets it again and tells the model as before."""
        start = getattr(getattr(self._toolkit, "connection", None), "start", None)
        if callable(start):
            asyncio.ensure_future(start()).add_done_callback(_connect_failed)

    def _config(self):
        from computer_use_agent import AgentConfig, RoutingConfig

        # Routing is off so that computer_use is the only tool that can act,
        # which makes it the only tool the authorize rail has to guard.
        # The agent's own wait for an idle desktop stays off: typing the task counts as input
        # to it, and nothing outside can end that wait. openSkydive pauses instead (hands_off.py).
        from .jiuwen_agent import with_driver_env

        config = AgentConfig(pause_on_user_input=False, routing=RoutingConfig(enabled=False),
                             allow_global_input=not background_input(self._env))
        config = driver_patches.with_driver_python(config, self._env)
        return with_driver_env(with_prestart(config, self._env),
                               {**driver_patches.NO_SAVED_METHODS_ENV,
                                driver_patches.UNREAD_PARENT: "0",
                                **driver_patches.opened_apps_env(self._other_apps),
                                **(driver_patches.ELEMENT_BASELINE_ENV if self._marks() else {})})

    def _marks(self) -> bool:
        """Whether the driver keeps, for each element number, what the model last saw of it (patch 0009): the bridge
        then marks the calls whose reads may set that, and only those (``BASELINE``)."""
        if self._baseline is None:
            self._baseline = driver_patches.offers_element_baseline()
        return self._baseline

    def _window_closed(self, text: str) -> bool:
        return False

    def _with_agreed_paste(self, inputs: Any, code: object) -> Any:
        """The call, with the lines the person agreed to have pasted into a terminal, if it does that (patch 0047).
        Read when the call is sent: a pause or a new instruction before that takes the agreement away."""
        agreed = getattr(self._authorize, "agreed_paste", None)
        text = agreed(code) if agreed is not None and isinstance(code, str) else None
        if text is None:
            return inputs
        if self._takes_agreed is None:
            self._takes_agreed = driver_patches.offers_agreed_paste()
        return {**inputs, AGREED_PASTE: text} if self._takes_agreed else inputs

    def _with_front_keys(self, inputs: Any, code: object) -> Any:
        """The call, saying that the driver may press an app's keys on the person's keyboard, where the task's mode
        allows that (patch 0069). Without the word it sends them to the app's window."""
        allowed = getattr(self._authorize, "front_keys", None)
        if allowed is None or not isinstance(code, str) or not (permission := allowed(code)):
            return inputs
        if self._takes_front is None:
            self._takes_front = driver_patches.offers_front_keys()
        return {**inputs, FRONT_KEYS: permission} if self._takes_front else inputs

    def _with_read_within(self, inputs: Any, preparing: "_Preparing") -> Any:
        """The first look, saying how long it may collect (patch 0072): a window with much in it then comes back in time
        with what was read and the driver's note that the rest is unread. Without the word the limit cuts the call, which
        loses what was read, and the driver's worker with it."""
        if self._takes_read_within is None:
            self._takes_read_within = driver_patches.offers_read_within()
        if not self._takes_read_within:
            return inputs
        return {**inputs, READ_WITHIN: max(0, int((preparing.until - READ_RESERVE - time.monotonic()) * 1000))}

    def _driver_inputs(self, inputs: Any, code: object, preparing: "_Preparing | None") -> Any:
        """The call as it is sent, with what the bridge tells the driver beside it."""
        inputs = self._with_front_keys(self._with_agreed_paste(inputs, code), code)
        not_asked = getattr(self._authorize, "not_asked", None)
        chords = not_asked(code) if not_asked is not None and isinstance(code, str) else None
        if chords is not None and isinstance(inputs, dict):
            inputs = {**inputs, ASK_FIRST: chords}
        return inputs if preparing is None else self._with_read_within(inputs, preparing)

    def _model_sees(self, code: str) -> bool:
        """Whether what this call of the model's returns goes to the model, as the driver returns it, when the call
        ends: only such a call is marked "model" (patch 0009)."""
        return True

    async def close(self) -> None:
        building = self._building
        if building is not None:  # an agent still being built is closed once it is
            try:
                await asyncio.gather(asyncio.shield(building), return_exceptions=True)
            except asyncio.CancelledError:  # the close itself was cancelled: close the agent when it is built
                building.add_done_callback(self._close_when_built)
                raise
        if self._dropping is not None:
            await asyncio.gather(asyncio.shield(self._dropping), return_exceptions=True)
        self._warmth.use(None)
        agent, self._agent = self._agent, None
        if agent is not None:
            await agent.close()

    def _close_when_built(self, building: asyncio.Future) -> None:
        """The close a cancelled ``close()`` put off: done only if the agent it built is still kept and no run
        has taken it meanwhile (a run that started during the build goes on with it)."""
        if building.cancelled() or building.exception() is not None:
            return
        if self._agent is not building.result() or self._runs:
            return
        asyncio.ensure_future(self.close()).add_done_callback(_close_failed)

    def _build(self):
        """The agent, made in a worker thread (``_built``), which keeps it."""
        settings = from_env(self._env)
        try:
            send_openjiuwen_logs_to_root()
            from computer_use_agent import create_agent
        except ModuleNotFoundError as error:
            raise AgentFailed(NOT_INSTALLED) from error
        driver_patches.require()
        agent = create_agent(
            self._model(settings),
            config=self._config(),
            # openJiuwen adds its own prompt sections in Chinese unless told otherwise.
            language="en",
            on_event=lambda kind, data: self._on_event(kind, data),
            rails=[_list_apps_rail(lambda: self._refresher),
                   _authorize_rail(lambda title, code, **options: self._authorize(title, code, **options),
                                   lambda: self._offers_watch, element_check=self._element_check)],
        )
        self._refresh_apps(getattr(agent, "toolkit", None))
        return agent

    def _refresh_apps(self, toolkit, mark=lambda event, **fields: None) -> None:
        """List the apps before a task's first computer_use call (the list-apps rail), and once more after
        a call meets an app that restarted (restart.py): the toolkit's computer_use goes through its ``call``."""
        if toolkit is None or not hasattr(toolkit, "call") or not hasattr(toolkit, "connection"):
            return
        self._take_connection(toolkit)
        toolkit.connection = kept(toolkit.connection)
        authorize = lambda: self._authorize  # noqa: E731 - read at each listing: the run's own
        # The connection is looked up at each call: it is the toolkit's, which may replace it.
        self._refresher = Refresher(toolkit.call, lambda name, inputs: toolkit.connection.call(name, inputs),
                                    authorize, mark)
        refreshed = self._refresher.call
        # The driver kills the worker running a call that was cut or stopped (code_loop.py): read at each reset.
        self._toolkit = toolkit
        toolkit.call = lambda name, inputs: self._limited_call(refreshed, name, inputs)
        self._use_driver()

    def _use_driver(self) -> None:
        """What the bridge itself asks of the driver goes to ``_connection`` from here on."""
        self._worker.set_reset(self._new_session(lambda: self._connection().call(RESET_TOOL, {})))
        self._worker.set_forget(self._have_forgotten)
        self._warmth.use(self._connect_worker)

    async def _have_forgotten(self, kinds: tuple[str, ...]) -> Any:
        """The driver told what to forget between calls (its patch 0057)."""
        self._driver_renewed()  # after a cancelled call the connection resets the worker first: the numbers are gone then
        result = await self._connection().call(GATED_TOOL, {FORGET: list(kinds)})
        if VARIABLES in kinds:
            self._bindings.forget()
        return result

    async def _connect_worker(self, code: str) -> Any:
        """The driver's worker started and connected by one of driver_warm.py's codes: not a step, and no run's."""
        self._driver_renewed()
        return await self._connection().call(GATED_TOOL, {"title": CONNECT_TITLE, "code": code})

    def _element_check(self) -> ElementCheck | None:
        """The check of what a call's elements show now (element_check), for the run going on: None between runs,
        and for an authorize that is not the bridge's Authorizer (which has every part it needs)."""
        authorize = self._authorize
        parts = [getattr(authorize, name, None) for name in ("labels_of", "saw_element", "saw", "may_look",
                                                               "before_dispatch")]
        if getattr(self._toolkit, "connection", None) is None or any(part is None for part in parts):
            return None
        self._driver_renewed()  # a reset still to come makes the call's numbers stale before any read is spent on them
        known, saw_element, saw, _, before_dispatch = parts
        around = getattr(authorize, "element_around", None) if sys.platform == "win32" else None
        judged = (lambda code: self._bridge_look(code, judged=True)) if self._marks() else None
        return ElementCheck(self._bridge_look, known, saw_element=saw_element, saw=saw,
                            given_back=lambda: before_dispatch(cancelled=True), mark=self._mark,
                            stale=self._outdated, names=lambda: self._bindings.names(self.session),
                            judged_look=judged, stale_note=self._outdated_note,
                            admitted=getattr(authorize, "admitted", not_held), around=around,
                            points=self._point_labels(), paused=self._changed_in_pause)

    def _point_labels(self) -> PointLabels | None:
        """The check of the text under a click at a point, or None where no text can be read (Linux without local-ocr)."""
        recognize = recognizer()
        if recognize is None and sys.platform.startswith("linux"):
            return None
        return PointLabels(lambda code: self._bridge_result(code, point_labels.READ_TIMEOUT), self._pictures_of, recognize,
                           self._mark, time.monotonic, self._leave_unchecked)

    def _pictures_of(self, app: int | str) -> list[Seen]:
        return [] if self._authorize is self._unchecked_task else self._pictures.of(app, self.session)

    def _leave_unchecked(self) -> None:
        self._unchecked_task = self._authorize

    async def _bridge_look(self, code: str, *, judged: bool = False, given: bool = False):
        """A read of the bridge's own on the driver connection, not a step: asked only of ``_may_look``. ``judged``:
        the read of an element the gate judges next, which the driver may then compare that element with (0009).
        ``given``: a read the model is given, so the driver may compare with it as with the model's own. Known
        gap: the call cut here at ``LOOK_TIMEOUT`` is cancelled in the driver, whose cancelled runs set nothing, and the
        connection resets the driver's worker before its next call; but a read the driver finished just before the
        cancel arrived still becomes that baseline, though the gate went on without it."""
        from .plan_runner import Reply

        result = await self._bridge_result(code, LOOK_TIMEOUT, **({BASELINE: "judged"} if judged else {}),
                                           **({BASELINE: "model"} if given and self._marks() else {}))
        if isinstance(result, str):
            return result
        text = "\n".join(getattr(block, "text", "") for block in getattr(result, "content", None) or []
                         if getattr(block, "type", "") == "text")
        await read_ahead(text)
        self._note_denied(text)
        return Reply(not getattr(result, "isError", True), text)

    async def _bridge_result(self, code: str, limit: float, **marks: str) -> Any:
        """The driver's answer to a read of the bridge's own within ``limit`` seconds, or the note why it may not look."""
        note = await self._may_look(code)
        if note is not None:
            return note
        self._driver_renewed()  # this read may be what has the connection reset the worker: counted before it
        return await asyncio.wait_for(self._toolkit.connection.call(GATED_TOOL, {"title": LOOK_TITLE, "code": code, **marks}), limit)

    def _note_denied(self, text: str) -> None:
        self._denied = self._denied or sys.platform == "darwin" and DENIED in text

    async def _may_look(self, code: str) -> str | None:
        """Whether the bridge may look on its own now: the run's pause and the gate's scope (``Authorizer.may_look``),
        which leaves a step's accounting alone."""
        return await self._authorize.may_look(code)

    def _mark(self, event: str, **fields: Any) -> None:
        """A run log's line, where the agent keeps one."""

    def _new_session(self, reset: Callable[[], Any]) -> Callable[[], Any]:
        """``reset``, counting a new driver session first: once asked for, the old numbers are not trusted, even if
        the driver does not confirm the reset."""
        def renew() -> Any:
            self.ledger.renew(notice=not self._worker.idle)
            return reset()
        return renew

    def _driver_renewed(self) -> None:
        """Count a new driver session for what does not go through ``Worker.reset``: the toolkit's connection replaced,
        or its server ended (``DriverConnection.seen``), or the connection about to reset the worker by itself before
        this call (it does after a cancelled call: computer_use_agent/connection.py ``_needs_reset``). Each counted
        once."""
        connection = self._connection()
        read_answers_ahead(connection)
        seen, session = getattr(connection, "seen", None), getattr(connection, "session", None)
        if seen is not None or session is not None:
            driver = seen() if seen is not None else hash((id(connection), id(session)))
            if self._driver is not None and driver != self._driver:
                self.session += 1
            self._driver = driver
        self_reset = getattr(connection, "_needs_reset", False) is True
        if self_reset and not self._self_reset:
            self.session += 1
        self._self_reset = self_reset

    async def _limited_call(self, call, name: str, inputs: Any, plan_step: bool = False) -> Any:
        """The model's computer_use call, through ``call``: cancelled at code_loop's limit or when the run is paused
        or stopped, the driver's worker then reset (``reset``), and the model told so in the tool's own failure
        shape."""
        if name != GATED_TOOL:
            return await call(name, inputs)
        code = inputs.get("code") if isinstance(inputs, dict) else None
        if isinstance(inputs, dict):
            # Only the bridge marks a call (patches 0009, 0047, 0069, 0071 and 0072): one of the model's own is dropped. A step
            # of run_plan's is not marked: its result goes to the plan, not to the model.
            inputs = {key: value for key, value in inputs.items()
                      if key not in (BASELINE, AGREED_PASTE, FRONT_KEYS, ASK_FIRST, READ_WITHIN, FORGET)}
            if (not plan_step and not _FOR_THE_BRIDGE.get() and self._marks() and isinstance(code, str)
                    and self._model_sees(code)):
                inputs[BASELINE] = "model"
        self._driver_renewed()
        if not plan_step and isinstance(code, str) and self.ledger.stale(code):
            # Numbers of an earlier session, or of an app the model had no read of in this one when it planned the
            # call (a read in this same code included): run_plan's steps are checked by the plan (plan_runner).
            from openjiuwen.core.foundation.tool.schema import ToolOutput

            said = await self._outdated_note(code)
            return ToolOutput(success=False, data={"content": said}, error=said)
        if not plan_step and not _FOR_THE_BRIDGE.get() and self.ledger.superseded():
            from openjiuwen.core.foundation.tool.schema import ToolOutput

            return ToolOutput(success=False, data={"content": PLANNED_BEFORE}, error=PLANNED_BEFORE)
        if not plan_step and not _FOR_THE_BRIDGE.get() and isinstance(code, str):
            changed = await self._changed_in_pause(code)  # a pause since ``screen`` looked
            if changed is not None:
                from openjiuwen.core.foundation.tool.schema import ToolOutput

                return ToolOutput(success=False, data={"content": changed}, error=changed)
        session, holds = self.session, self._holds()
        names_before = self._bindings.names(session)
        check_step = getattr(self._authorize, "before_dispatch", None)
        preparing = None if plan_step else _PREPARING.get()
        outcome = None
        try:
            outcome = await self._recorded(inputs, code, lambda: limited(
                lambda: call(name, self._driver_inputs(inputs, code, preparing)),
                code if isinstance(code, str) else "", getattr(self._authorize, "held", None),
                offers_watch=self._offers_watch, plan_step=plan_step, worker=self._worker, before_dispatch=check_step,
                prepare=None if preparing is None else preparing.left, after_pause=self._asks_after_pause,
                live=getattr(self, "_brain", None) is not None and sys.platform == "linux"))
            # Account for a refusal before code_ran and the worker bindings see the outcome.
            if (sys.platform == "win32" and not plan_step and not _FOR_THE_BRIDGE.get()
                    and isinstance(code, str) and not isinstance(outcome, Cut)):
                data = getattr(outcome, "data", None)
                progress = data.get("execution_progress") if isinstance(data, dict) else None
                if isinstance(progress, dict) and (receipt := windows_input(code, progress)):
                    intent, dispatch, advice = receipt
                    self._mark("windows_input", intent=intent, dispatch=dispatch)
                    if advice:
                        _with_note(outcome, advice, after=True)
                    if dispatch == "refused" and outcome.success:
                        outcome.success = False
                        outcome.error = advice
            if preparing is not None and isinstance(outcome, Cut):
                preparing.cut = outcome.timed_out
        finally:
            ran = getattr(self._authorize, "code_ran", None)
            if ran is not None and isinstance(code, str):
                ran(code, outcome is not None and not isinstance(outcome, Cut)
                    and getattr(outcome, "success", False) is True and not self._window_closed(_content(outcome)),
                    "" if outcome is None or isinstance(outcome, Cut) else _content(outcome))
            if not plan_step and session == self.session and isinstance(code, str):
                # The names this call left in the worker, for the element check of later calls (app_bindings). A call
                # that failed, was cut or never answered may have stopped anywhere.
                # A read the model does not get (``_FOR_THE_BRIDGE``) leaves its names unknown: the model never saw
                # what they name.
                whole = (outcome is not None and not isinstance(outcome, Cut)
                         and getattr(outcome, "success", True) is not False and not _FOR_THE_BRIDGE.get())
                self._bindings.ran(code, session, whole=whole)
        if not isinstance(outcome, Cut):
            self._note_denied(_content(outcome))
        # The first result the model gets after a new driver session says so, whatever made it (a reset of the worker,
        # a connection replaced): a brain that hands out a reply's actions one by one stops its queue there.
        told = not plan_step and self.ledger.notice()
        if not isinstance(outcome, Cut):
            note = self._worker.cleared_note()
            if told and note is not None and note.startswith((NAMES_GONE, PAUSED_NAMES_GONE)):
                note = CLEARED_SAID  # a new connection meanwhile: the numbers are gone too
            if not plan_step and session == self.session and isinstance(code, str) and not _FOR_THE_BRIDGE.get():
                self._pictures.given(code, names_before, outcome, session)
                self._given(code, _content(outcome), _blocks(outcome), holds)  # not one the model does not get
                if getattr(outcome, "success", False) and (request := getattr(self._authorize, "app_request", "")):
                    _with_note(outcome, app_step(request, _content(outcome))[1], after=True)
            if told:
                note = RENUMBERED_SAID if note is None else f"{note} {RENUMBERED_SAID}"
            if (not plan_step and session == self.session and isinstance(code, str) and not _FOR_THE_BRIDGE.get()
                    and getattr(outcome, "success", True) is False and UNREAD.search(_content(outcome))):
                where = f"\n{WINDOW_FOR_KEYS}" if sys.platform == "win32" else ""
                outcome.data["content"] += where + await self._read_again(code, UNREAD_READ)
            if not plan_step and isinstance(code, str):
                self._note_refused_shortcut(code, outcome)
            not_in_front = getattr(self._authorize, "not_in_front", None)
            if not_in_front is not None and not plan_step and not _FOR_THE_BRIDGE.get() and (behind := not_in_front(code)):
                _with_note(outcome, behind_note(behind, _content(outcome)), after=True)
            return _with_note(outcome, note)
        from openjiuwen.core.foundation.tool.schema import ToolOutput

        note = f"{outcome.note} {RENUMBERED_SAID}" if told else outcome.note
        return ToolOutput(success=False, data={"content": note}, error=note)

    async def _recorded(self, inputs: Any, code: Any, send: Callable[[], Any]) -> Any:
        """``send``'s outcome, with what the call typed over kept for an undo (undo_recording.py)."""
        recording = await self._read_before(inputs, code)
        if not isinstance(recording, Recording):
            return await send() if recording is None else recording
        try:
            outcome = await send()
        except BaseException:
            recording.cut()
            raise
        try:
            if not isinstance(outcome, Cut):
                await recording.after(_content(outcome), outcome.success)
            elif outcome.started:
                recording.cut()
        except Exception as error:  # noqa: BLE001 - the call ran: without its result the model would type again
            _LOG.warning("Keeping what was typed over failed: %s", type(error).__name__)
        self._mark("undo_read", ms=round(recording.read_ms, 1), fields=len(recording.words), stopped=recording.undo.stopped)
        return outcome

    async def _read_before(self, inputs: Any, code: Any) -> Recording | Cut | None:
        """The recording of this call, its fields read; None to send the call without one, a ``Cut`` not to send it. It comes
        after the yes, and ``limited`` still checks for a pause or a stop just before it sends."""
        authorize = self._authorize
        try:
            recording = self._recording(inputs, code)
            if recording is None:
                return None
            await recording.before()
        except asyncio.CancelledError:
            authorize.before_dispatch(cancelled=True)  # never sent: what the yes held is given back
            raise
        except Exception as error:  # noqa: BLE001 - keeping the text never stops the call
            _LOG.warning("What this call types over is not kept: %s", type(error).__name__)
            return None
        if self.session == recording.session:
            return recording
        # The read was cut and the driver reset, so the call's numbers are old: by a pause or a new instruction, or by its limit.
        if note := authorize.before_dispatch():
            return Cut(note, started=False)
        authorize.before_dispatch(cancelled=True)
        return Cut(STALE_IDS, started=False)

    def _recording(self, inputs: Any, code: Any) -> Recording | None:
        """What is to be kept of this call, or None: the run keeps nothing, or the call sends no input."""
        authorize = self._authorize
        undo = getattr(authorize, "undo", None)
        if undo is None or not isinstance(code, str) or not authorize.counts_as_input(code):
            return None
        fields, did_more = typed_fields(code, self._bindings.names(self.session))
        app = fields[0][0] if fields else ""
        return Recording(undo, str(inputs.get("title") or ""), app, authorize.app_name_of(code) if fields else None,
                         {number: authorize.labels_of(number) for _, number in fields}, did_more, self.session,
                         self._look_unless_held)

    async def _look_unless_held(self, code: str) -> Any:
        """A read for an undo, or None when it may not be made now: the run is held before or while it is made, or has a new
        instruction. It never waits for a hold to end: the call it belongs to is refused then, or has its result already."""
        authorize = self._authorize
        holds = authorize.holds

        async def look():
            return await self._bridge_look(code) if authorize.free else None

        reply = await limited(look, code, authorize.held, worker=self._worker, prepare=undo_recording.LIMIT_S)
        held = isinstance(reply, Cut) and (authorize.holds != holds or not authorize.free)
        return None if held or isinstance(reply, str) else reply

    def _rereads(self) -> bool:
        """Whether a call refused for its numbers is answered with a new read (a live brain looks again itself)."""
        return True

    def _outdated(self, code: str) -> bool:
        """Whether a call of the model's would be refused at dispatch, whatever the person says to it."""
        return self.ledger.stale(code) or self.ledger.superseded()

    async def _outdated_note(self, code: str) -> str:
        """What the model is told of such a call; for numbers of an earlier session, with the window as it is now."""
        if not self.ledger.stale(code):
            return PLANNED_BEFORE
        return STALE_IDS + await self._read_again(code, READ_FOR_YOU)

    def _note_refused_shortcut(self, code: str, outcome: Any) -> None:
        refused = getattr(self._authorize, "shortcut_refused", None)
        if refused is None or _FOR_THE_BRIDGE.get() or getattr(outcome, "success", True) is not False:
            return
        _with_note(outcome, refused(code, _content(outcome)), after=True)

    async def _read_again(self, code: str, said: str) -> str:
        """After a call refused for its numbers (``STALE_IDS``) or for a window not read yet (``UNREAD``): ``said`` and
        the window, read once for the model, which otherwise spends its next call on just that; "" when there is none
        to give. It only reads: nothing of the refused call is run, and the reply's other calls are refused, as they
        were planned before this read. A read by name opens an app that is not running, so only one that is running
        with a window is read, and a pause, in which the person may quit it, ends this as it does a call."""
        from .plan_runner import Reply

        app = one_app(code) if self._rereads() else None
        if app is None or getattr(self._authorize, "may_look", None) is None or not self.ledger.reread():
            return ""
        holds = self._holds()
        reply = await self._read_running(app, self.ledger.reread_started)
        if isinstance(reply, Cut):
            return f"\n{reply.note}"  # the names of the model's code are gone, or the run was paused
        return "" if reply is None else said + self._read_for_model(app, reply, holds)

    async def _read_running(self, app: str, started: Callable[[], None] = lambda: None, name: str = "") -> "Reply | Cut | None":
        """The whole window of an app that is running with one, as the model's own read would give it; None when there is none
        to give. ``started``: called when the read is sent. ``name``: what the app is listed under, where ``app`` is its id."""
        from .plan_runner import Reply

        look = _whole_read(app)

        async def read():
            if not await self._refresher.running(name or app):
                return None
            started()
            return await self._bridge_look(look, given=True)

        self._driver_renewed()
        session = self.session
        try:
            reply = await limited(read, look, getattr(self._authorize, "held", None), worker=self._worker,
                                  after_pause=self._asks_after_pause)
        except Exception as error:  # noqa: BLE001 - the refusal stands without it, as before
            _LOG.info("Reading the window again failed: %s", type(error).__name__)
            return None
        if isinstance(reply, Cut):
            return reply
        return reply if (isinstance(reply, Reply) and reply.ok and session == self.session and shows_window(reply.text)) else None

    def _read_for_model(self, app: str, reply: "Reply", holds: int) -> str:
        """The text of such a read, noted as given to the model."""
        saw = getattr(self._authorize, "saw", None)
        if saw is not None:
            saw(reply.text)  # the gate judges the model's next numbers by what the model saw
        self._given(_whole_read(app), reply.text, holds=holds)
        self.ledger.notice()  # said by the note: told once more after the next call, the model would read again
        return reply.text

    async def _changed_in_pause(self, code: str) -> str | None:
        """For the model's input to an app that it last read before a pause: None when the app is as it was then, or the note the
        model gets in the call's place, with the window as it is now (after_pause.py). One look for each app and pause;
        nothing is read when the run was not paused since. The app is read only while it runs: a read by name opens one
        that the person closed."""
        authorize = self._authorize
        if not self._looks_after_pause(authorize) or not getattr(authorize, "counts_as_input", is_input)(code):
            return None
        await self._worker.cleared()  # a pause that is over already: whether the driver kept its numbers is known then
        holds, names = self._holds(), self._bindings.names(self.session)
        apps = apps_used(code, names) or {None}
        before = self.ledger.unseen(apps, holds)
        if before is None:
            return None
        # Code whose app cannot be told most likely means the one that the model read: it is not run, but that app is shown.
        known = None not in apps
        app = one_app(code) or app_of(before) if known else self.ledger.only_app() if apps == {None} else None
        if app is None or len(apps) > 1 or not self.ledger.reread():
            return self._paused_note("not_known", UNSEEN)
        comparable = known and await aside(covers, before, aims_of(code, names))
        name = self.ledger.name_of(app) or app  # the list of running apps has names, no ids
        reply = await self._read_running(app, name=name)
        if isinstance(reply, Cut):
            return self._paused_note("cut", f"{UNSEEN}\n{reply.note}")
        if reply is None:
            if known and self.ledger.never_given(apps) and not await self._refresher.running(name):
                return None  # it is opened: the model planned on nothing that a pause could have changed
            return self._paused_note("not_read", UNSEEN)
        if comparable and await aside(same_window, before, whole_window(reply.text)) and self._holds() == holds:
            self.ledger.still_so(apps, holds)
            self.ledger.reread_undone()
            self._mark("after_pause", same=True)
            return None
        self.ledger.reread_started()
        return self._paused_note("changed" if comparable else "not_comparable", CHANGED,
                                 READ_NOW + self._read_for_model(app, reply, holds))

    def _looks_after_pause(self, authorize: Any) -> bool:
        """Whether the first input after a pause is compared with the app as it is, so that the driver may keep its numbers.
        A brain that hands out a reply's actions one by one has the worker reset: it reads again itself."""
        return self._rereads() and hasattr(authorize, "holds") and hasattr(authorize, "may_look")

    def _paused_note(self, why: str, note: str, read: str = "") -> str:
        """Why the step did not run, with ``read``, the app as it is now. The Python names went at the pause, and the model is
        told so here: this answer has it write the next call."""
        self._mark("after_pause", same=False, why=why)
        names = f"\n{self._worker.names_note()}" if self._worker.names_gone() else ""
        return note + names + read

    def unseen_since_pause(self, app: object) -> str | None:
        """For a run_plan on this app: ``IdLedger.unseen`` (run_plan's ``Watch``)."""
        if not self._looks_after_pause(self._authorize):
            return None
        return self.ledger.unseen(plan_app(app), self._holds())

    def _holds(self) -> int:
        """How often the run going on has been held so far (paused, or stopped)."""
        return getattr(self._authorize, "holds", 0)

    def _given(self, code: str, text: str, blocks: list | None = None, holds: int = 0) -> None:
        """A result that the model is given at its next call; ``holds`` as when its call began."""
        self.ledger.given(code, text, self._bindings.names(self.session), blocks, holds)

    @property
    def session(self) -> int:
        """The driver session: counted up at each reset of the worker, and when the connection is replaced."""
        return self.ledger.session

    @session.setter
    def session(self, value: int) -> None:
        while self.ledger.session < value:
            self.ledger.renew()

    def ids_current(self, app: object = None) -> bool:
        """Whether the model planned on a read of this app (or of any, when None) in the driver session now
        (run_plan's ``Watch``)."""
        self._driver_renewed()
        return self.ledger.current(plan_app(app))

    def _model(self, settings: ModelSettings, beside: bool = False):
        """``beside``: for questions beside the work, which have no screenshots to budget."""
        from computer_use_agent.resilience import install_stream_retry
        from openjiuwen.core.common.security.url_utils import UrlUtils
        from openjiuwen.core.foundation.llm import Model, ModelClientConfig, ModelRequestConfig

        from . import gemini_client  # noqa: F401 - registers GEMINI_CLIENT with openJiuwen before the model is made

        key = self._env[settings.api_key_env] if settings.api_key_env else KEYLESS
        headers, thinking = None, {}
        # Only when set: the other providers' config stays as it was, whatever fields this openJiuwen accepts.
        profile = {"endpoint_profile": settings.endpoint_profile} if settings.endpoint_profile else {}
        if settings.provider == CHATGPT:
            from . import chatgpt_client  # noqa: F401 - registers CHATGPT_CLIENT

            profile["api_mode"] = "responses"
        if not settings.marks_caching:
            profile["openrouter_enable_explicit_prompt_caching"] = False
        if settings.client_provider == ANTHROPIC_CLIENT and checks_thinking_history(settings.model):
            headers, thinking = {"anthropic-beta": THINKING_BINDING_BETA}, {"thinking": DROP_OUTDATED_THINKING}
        model = Model(
            model_client_config=ModelClientConfig(
                client_provider=settings.client_provider, api_base=settings.api_base, api_key=key,
                custom_headers=headers, **profile,
            ),
            model_config=ModelRequestConfig(model=settings.model, max_tokens=settings.max_tokens, **thinking,
                                            **reasoning_request(settings, self._env),
                                            **routing_request(settings, self._env)),
        )
        if settings.provider == "openai":
            _ask_as_openai_takes(model._client, settings)
        if settings.provider == CHATGPT:
            assert self._plan_access is not None, "nothing gives this agent the plan's token"
            model._client.use(self._plan_access)
        model_proxy.give_to(UrlUtils)
        _reach(model._client, settings.api_base, settings.through_gateway)
        install_stream_retry(model)
        if not beside:
            self._screenshots.install(model)
        return model


def _ask_as_openai_takes(client, settings: ModelSettings) -> None:
    """Only the request changes: openJiuwen reads the config's max_tokens to refuse a reply cut off at the limit."""
    build = client._build_request_params
    client._build_request_params = lambda **asked: for_provider(settings, build(**asked))


def _reach(client, address: str, gateway: bool) -> None:
    """How the connections openJiuwen makes for this model go: past the proxy or through it, and no further than a gateway."""
    names = ("_build_async_anthropic_client", "_build_async_openai_client")
    name = next((name for name in names if hasattr(client, name)), None)
    if name is None:
        if gateway:
            raise AgentFailed(Message("failed.gatewayUnsure"))
        return
    build = getattr(client, name)

    def built(*args, **kwargs):
        made = build(*args, **kwargs)
        if gateway:
            made._client.follow_redirects = False
        if model_proxy.direct(address):
            made._client._mounts.clear()
        return made

    setattr(client, name, built)


def _close_failed(closing: asyncio.Future) -> None:
    """A close nobody awaits: its error is logged, not left for asyncio to report as never retrieved."""
    if not closing.cancelled() and closing.exception() is not None:
        _LOG.warning("Closing the agent after its build failed: %s", type(closing.exception()).__name__)


PRESTART = "COMPUTER_USE_PRESTART_WORKER"  # the driver's switch (patches 0008, 0015): a clean worker after each reset


def with_prestart(config, env, platform: str = sys.platform):
    """``config`` (computer-use's ``AgentConfig``) with the driver told to start the next clean worker, and its native
    connection, right after each reset (scripts/computer-use-patches/0008), so the next
    call no longer waits for a worker to start: on the Mac the first step after a reset took about 235 ms
    instead of 515 ms (2026-12-22, 4 alternating sets of 4). The prestarted worker runs no code until a call comes.
    A value set where the bridge starts wins, as the driver's other COMPUTER_USE_ settings do.

    On Windows only the Python worker starts early ("worker", patch 0015). A native driver started early there would
    start before the session's input guard is set (it is set around each call), so a held drag cut by a pause or a
    stop would rest on the worker's own clean-up alone. It starts within the call, after the guard, as without a
    prestart. A driver without patch 0015 starts nothing early for "worker"."""
    if PRESTART in env:
        return config
    import dataclasses

    mcp = config.mcp_config()
    value = "worker" if platform == "win32" else "1"
    return dataclasses.replace(config, mcp=dataclasses.replace(mcp, env={**mcp.env, PRESTART: value}))


def _make(made: concurrent.futures.Future, make: Callable[[], Any]) -> None:
    """``make``'s result or its error, for the event loop and for the build's thread."""
    try:
        made.set_result(make())
    except BaseException as error:  # noqa: BLE001 - whoever waits for it meets it
        made.set_exception(error)


def _connect_failed(starting: asyncio.Future) -> None:
    """A connection started early that did not start: the task's first call meets it again. Its type only is logged:
    an error's words can carry a path."""
    if not starting.cancelled() and starting.exception() is not None:
        _LOG.info("Starting the driver connection early failed: %s", type(starting.exception()).__name__)


def send_openjiuwen_logs_to_root() -> None:
    """Stop openJiuwen writing ./logs files, which nothing scrubs, and a second copy of each console line."""
    from openjiuwen.core.common.logging.log_config import configure_log_config

    configure_log_config(OPENJIUWEN_LOGS)


def _whole_read(app: str) -> str:
    return f"computer.app({json.dumps(app, ensure_ascii=False)}).read(view=\"tree\", full=True)"


def _content(output: Any) -> str:
    data = getattr(output, "data", None)
    content = data.get("content") if isinstance(data, dict) else None
    return content if isinstance(content, str) else ""


def _blocks(output: Any) -> list | None:
    """The texts of a result as the driver sent them, one for each block; None where the output does not keep them."""
    data = getattr(output, "data", None)
    result = data.get("mcp_result") if isinstance(data, dict) else None
    content = result.get("content") if isinstance(result, dict) else None
    if not isinstance(content, list):
        return None
    return [block["text"] for block in content if isinstance(block, dict) and isinstance(block.get("text"), str)]


def _with_note(output: Any, note: str | None, after: bool = False) -> Any:
    """The tool's output with ``note`` before or ``after`` its text (the toolkit's ToolOutput: data["content"])."""
    data = getattr(output, "data", None)
    if note is not None and isinstance(data, dict) and isinstance(data.get("content"), str):
        data["content"] = f"{data['content']}\n\n{note}" if after else f"{note}\n\n{data['content']}"
    return output


def unknown_arguments(names: list[str], offers_plan: bool = False) -> str:
    """What the model is told of arguments computer_use does not have: the driver names only the wrong one, which a
    model took for a broken tool. The arguments of a plan are run_plan's: told to send the call again, a model sent the
    same plan to computer_use up to four times."""
    said = ", ".join(json.dumps(name[:40], ensure_ascii=False) for name in names[:3])
    if offers_plan and "steps" in names:
        return (f"Not run: computer_use has no argument {said}. Those are run_plan's arguments, and run_plan is a tool "
                "of its own. Nothing ran and both tools work: call run_plan with this plan, its steps as a list.")
    return (f"Not run: computer_use has no argument {said}. It takes only \"code\" (a string) and, if you like, "
            "\"title\" (one short string). Nothing ran and the tool works: send the call again with those.")


async def _refuse_outdated(call: Call, authorize: Authorize, element_check: ElementCheck | None) -> str | None:
    """The note for a call planned before a driver reset or a new read. A yes could not make it run, so the person is
    not asked. Dispatch checks again, for a reset after the yes."""
    if element_check is None or not element_check.stale(call.code):
        return None
    await element_check.admitted()  # paused: the window is read, and the model told, once the person resumes
    if await authorize(call.title, call.code, probe=True) is not None:
        return None
    element_check.unchecked({}, "stale_session")
    return await element_check.stale_note(call.code)


async def _refuse_changed(call: Call, authorize: Authorize, element_check: ElementCheck) -> str | None:
    """The note for input to an app that changed while the run was paused, before the person is asked about it."""
    if not is_input(call.code) and not getattr(authorize, "counts_as_input", is_input)(call.code):
        return None
    await element_check.admitted()
    if await authorize(call.title, call.code, probe=True) is not None:
        return None  # not run anyway: a dry run or a guide has its own answer
    return await element_check.paused(call.code)


class _Points(NamedTuple):
    """The clicks of a call at a written point, and the text read under them at ``read_at``."""

    aims: list[Aim]
    texts: dict[Aim, str]
    read_at: float


async def _points_of(code: str, names: dict, title: str, authorize: Authorize, check: ElementCheck | None) -> _Points | str:
    """The points the call clicks, or the note why it may not run. A call the gate would not run anyway reads nothing."""
    aims = resolve(code, names).aims if check is not None and check.points is not None else []
    if not aims or await authorize(title, code, probe=True) is not None:
        return _Points([], {}, 0.0)
    note, texts = await check.points.before(aims)
    return note if note is not None else _Points(aims, texts, check.clock())


async def _asked(call: Call, authorize: Authorize, names: dict, under: str) -> str | None:
    """The gate's answer. ``under``: a text under a click of the call that is asked about, which the question names."""
    options = {"names": names} if names else {}
    if not under:
        return await authorize(call.title, call.code, **options)
    return await authorize(f"{call.title} (“{under}”)", call.code, risky=True, **options)


async def _still_there(check: ElementCheck, seen: dict, asked_at: float, points: _Points) -> str | None:
    """After a slow yes: why the call may not be sent, for what it acts on changed meanwhile, or None."""
    note = None
    if seen and _slow(check, asked_at):
        note = await check.after(seen)
    if note is None and points.aims and _slow(check, points.read_at):
        note = await check.points.after(points.aims, points.texts)
    return note


def _slow(check: ElementCheck, since: float) -> bool:
    return check.clock() - since > RECHECK_AFTER


async def screen(arguments: object, authorize: Authorize, offers_watch: bool = False, offers_plan: bool = False,
                 element_check: ElementCheck | None = None) -> Call | str:
    """The call to run, as it was checked, or the note the model is told in its place.

    Code that code_check.py refuses (an own tool called in the code, what computer_use code may not use, clicks in a
    loop that reads the screen) is not asked about. With ``element_check``, the elements the call acts on by number
    are read just before it is asked about, and again after a slow yes (element_check.py); a call the gate would not
    run anyway (a dry run, a guide, out of Private mode's app: ``probe``) reads nothing."""
    granted = False
    try:
        call = read_call(arguments)
        unknown = [name for name in argument_names(arguments) if name not in ARGUMENTS and name != BASELINE]
        if unknown:
            return unknown_arguments(unknown, offers_plan and call is None)
        if call is None:
            return UNREADABLE
        note = check(call.code, offers_watch, KNOWN, offers_plan)
        if note is not None:
            return note
        seen, asked_at = {}, 0.0
        names = element_check.names() if element_check is not None else {}
        if (note := await _refuse_outdated(call, authorize, element_check)) is not None:
            return note
        if element_check is not None and (note := await _refuse_changed(call, authorize, element_check)) is not None:
            return note
        aims, missed = aimed(call.code, names) if element_check is not None else ([], {})
        if missed:
            element_check.unchecked(missed)  # by shape and count only: never the code's or the app's text
            note = element_check.unnamed(call.code, aims, names)
            if note is not None and await authorize(call.title, call.code, probe=True) is None:
                return note  # a dry run or a guide has its own answer below
        if aims and await authorize(call.title, call.code, probe=True) is None:
            note, seen = await element_check.before(aims)
            if note is not None:
                return note
            asked_at = element_check.clock()
        points = await _points_of(call.code, names, call.title, authorize, element_check)
        if isinstance(points, str):
            return points
        note = await _asked(call, authorize, names, to_ask_about(points.texts))
        granted = note is None
        if granted and element_check is not None:
            note = await element_check.paused(call.code) or await _still_there(element_check, seen, asked_at, points)
            if note is not None:
                granted = False
                element_check.given_back()  # not sent: no call result will give back what the yes held
    # openJiuwen logs a rail's error and runs the call anyway, so a check that fails must refuse it here.
    except Exception:
        _LOG.exception("The check before a computer_use call failed")
        if granted and element_check is not None:
            element_check.given_back()
        return CHECK_FAILED
    return call if note is None else note


def _list_apps_rail(refresher):
    """A rail, placed before the authorize rail, that lists the apps before a task's first computer_use
    call (restart.Refresher.before_call): nothing then runs between a call's yes and its dispatch."""
    from openjiuwen.core.single_agent.rail.base import AgentRail, ToolCallInputs

    class ListAppsRail(AgentRail):
        async def before_tool_call(self, ctx):
            inputs = ctx.inputs
            current = refresher()
            if current is not None and isinstance(inputs, ToolCallInputs) and inputs.tool_name == GATED_TOOL:
                await current.before_call()

    return ListAppsRail()


def _authorize_rail(authorize: Authorize, offers_watch: Callable[[], bool] = lambda: False, offers_plan: bool = False,
                    element_check: Callable[[], ElementCheck | None] = lambda: None):
    """A rail that asks before each computer_use call and skips a refused one; ``offers_watch`` says whether
    the model has watch_and_click, read at each call, ``offers_plan`` whether it has run_plan (the default agent),
    ``element_check`` the run's check of the elements a call acts on by number, read at each call."""
    from openjiuwen.core.foundation.llm import ToolMessage
    from openjiuwen.core.single_agent.rail.base import AgentRail, ToolCallInputs

    class AuthorizeRail(AgentRail):
        async def before_tool_call(self, ctx):
            inputs = ctx.inputs
            if not isinstance(inputs, ToolCallInputs) or inputs.tool_name != GATED_TOOL:
                return
            outcome = await screen(inputs.tool_args, authorize, offers_watch(), offers_plan, element_check())
            if isinstance(outcome, Call):
                # openJiuwen runs these in place of the arguments it was sent, which it would repair if broken.
                inputs.tool_args = as_sent(outcome, inputs.tool_args)
                return
            note = outcome
            # The shared rail contract for rejecting a call: the tool body is
            # skipped and the model is given this result in its place.
            call_id = str(getattr(inputs.tool_call, "id", "") or "")
            ctx.extra["_skip_tool"] = True
            inputs.tool_result = {"error": note}
            inputs.tool_msg = ToolMessage(content=note, tool_call_id=call_id)

    return AuthorizeRail()
