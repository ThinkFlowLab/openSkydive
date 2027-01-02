"""The agent of a task that another agent drives: it carries out each step that agent sends."""

import asyncio
import inspect
import logging
import os
import time
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping, Protocol

from .agent_port import Authorize, OnEvent
from .app_bindings import Bindings
from .code_check import KNOWN, check
from .code_loop import Cut, WhenReady, Worker, begin_run, kept_may_send, limited, reset_when_held
from .element_labels import result_text
from .messages import Message, sentence_of
from .openjiuwen_shapes import AgentFailed
from .plan_runner import Reply, behind_note
from .protocol import Outcome, StepAnswer
from .read_ahead import read_ahead
from .redact import Redactor

log = logging.getLogger(__name__)

TOOL = "computer_use"
STOPPED = "The user stopped the task. Steps already taken are not undone."
FAILED = "The desktop helper failed. Something may have changed; look before going on."
NO_TASK = "No task is being driven. Call begin first."
READ_FIRST = "openSkydive read the app before this step. A later read says only what changed since:"
LOOK_TITLE = "Check the app"
LOOK_TIMEOUT = 120.0


class Desktop(Protocol):
    """Runs computer-use code on the user's desktop."""

    def turn(self) -> AbstractAsyncContextManager[Any]:
        """The span in which one task uses the desktop's apps; its steps run inside it."""
        ...

    async def call(self, title: str, code: str, *, real_keys: str | None = None,
                   front_keys: bool | dict[str, str] = ..., ask_first: list[str] | None = ...,
                   may: Callable[[], bool] = ...) -> Mapping[str, Any]:
        """The computer_use tool's result as MCP sends it: ``content`` blocks and ``isError``.

        ``real_keys``: the chord this call may press once on the person's keyboard, which only Instant's own step names.
        ``front_keys``: the driver may press an app's keys on that keyboard while the app is in front (patch 0069).
        ``may``: asked again right before the call is sent, which may be long after it was made."""
        ...

    async def close(self) -> None: ...


@dataclass(frozen=True)
class Driving:
    """What a session needs to let another agent drive: the desktop, and where step answers go."""

    desktop: Desktop
    answer: Callable[[StepAnswer], None]
    # The worker of the desktop's helper process, which outlives a task: reset on a pause or a stop between steps.
    worker: Worker = field(default_factory=Worker)
    bindings: Bindings = field(default_factory=Bindings)  # the names earlier steps left in that worker


@dataclass(frozen=True)
class _Step:
    id: str
    title: str
    code: str
    holds: int


@dataclass(frozen=True)
class _Finish:
    summary: str


@dataclass(frozen=True)
class StepExecution:
    """Result of executing one desktop step through code_check, authorize, before_dispatch and code_loop.limited."""

    outcome: Outcome
    content: tuple[Mapping[str, Any], ...] = ()
    is_error: bool = False
    note: str = ""
    uncertain: bool = False


def _content_blocks(result: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    blocks = result.get("content")
    return tuple(block for block in blocks if isinstance(block, Mapping)) if isinstance(blocks, list) else ()


async def _run_recheck(
    recheck_target: Callable[[], Awaitable[str | None] | str | None],
    held: Callable[[], Awaitable[str]] | None,
) -> tuple[bool, str | None]:
    """Run ``recheck_target`` asynchronously, racing against pause/stop (``held``) so Stop never blocks.

    Returns ``(interrupted_by_hold, reason)``.
    """
    outcome = recheck_target()
    if not inspect.isawaitable(outcome):
        return (False, outcome)
    check_task = asyncio.ensure_future(outcome)
    if held is None:
        try:
            return (False, await check_task)
        except BaseException:
            check_task.cancel()
            raise
    hold_task = asyncio.ensure_future(held())
    try:
        done, _ = await asyncio.wait({check_task, hold_task}, return_when=asyncio.FIRST_COMPLETED)
        if check_task in done:
            return (False, check_task.result())
        check_task.cancel()
        return (True, None)
    except BaseException:
        check_task.cancel()
        raise
    finally:
        if not hold_task.done():
            hold_task.cancel()


def _set(**options: bool) -> dict[str, Any]:
    """The options that are on: a stand-in for the Authorizer need not know the others."""
    return {name: on for name, on in options.items() if on}


def log_words(what: str, said: str) -> None:
    """What the driver, or a note for a model, says: for the log, without keys."""
    log.warning("%s: %s", what, Redactor.from_env(os.environ).scrub(" ".join(said.split())))


def plain_failure(error: Exception, failed: Message | None) -> Exception:
    """What to raise for ``error``: ``failed``, unless the error has the bridge's own words or whoever asked reads the driver's."""
    said = sentence_of(error)
    if failed is None or isinstance(said, Message):
        return error
    log_words("A step failed", f"{type(error).__name__}: {said}")
    return AgentFailed(failed)


def _key_options(authorize: Authorize, code: str) -> dict[str, bool | dict[str, str] | list[str]]:
    permission = getattr(authorize, "front_keys", lambda _: False)(code)
    allowed: dict[str, bool | dict[str, str] | list[str]] = {"front_keys": permission} if permission else {}
    blocked = getattr(authorize, "not_asked", lambda _: None)(code)
    if blocked is not None:
        allowed["ask_first"] = blocked
    return allowed


_TargetCheck = Callable[[], Awaitable[str | None] | str | None]
_DispatchCheck = Callable[..., str | None] | WhenReady


def _checks(authorize: Authorize, target: _TargetCheck | WhenReady | None) -> tuple[_DispatchCheck | None, _TargetCheck | None]:
    if isinstance(target, WhenReady):
        return target, None
    return getattr(authorize, "before_dispatch", None), target


async def run_step(
    desktop: Desktop,
    worker: Worker,
    title: str,
    code: str,
    on_event: OnEvent,
    authorize: Authorize,
    *,
    known: dict[str, str] | None = None,
    risky: bool = False,
    always_ask: bool = False,
    recheck_target: _TargetCheck | WhenReady | None = None,
    on_error: Callable[[], None] | None = None,
    timings: dict[str, float] | None = None,
    bridge_owned: bool = False,
    as_said: bool = False,
    bindings: Bindings | None = None,
    failed: Message | None = None,
) -> StepExecution:
    """Shared single-step desktop execution for Driver, InstantAgent and UndoAgent.

    ``bridge_owned`` and ``as_said``: see ``Authorizer.__call__``; told only to an ``authorize`` that knows them.
    ``bindings``: the names earlier steps left in the worker, told to ``authorize`` and kept up to date here.
    ``failed``: what the person is told in place of the driver's words when the call raises.
    """
    t_auth = time.perf_counter() if timings is not None else 0.0
    try:
        note = check(code, known=known)
        if note is None:
            auth_kwargs = _set(risky=risky, always_ask=always_ask)
            if own := _set(bridge_owned=bridge_owned, as_said=as_said):
                try:
                    taken = inspect.signature(authorize).parameters
                    auth_kwargs |= {name: True for name in own if name in taken}
                except (TypeError, ValueError):
                    pass
            if bindings is not None and (names := bindings.names(None)):
                auth_kwargs["names"] = names
            note = await authorize(title, code, **auth_kwargs)
    finally:
        if timings is not None:
            timings["authorize_ms"] = round((time.perf_counter() - t_auth) * 1000.0, 1)
    if note is not None:
        return StepExecution("not_run", note=note)

    check_step, recheck_target = _checks(authorize, recheck_target)
    held = getattr(authorize, "held", None)

    if recheck_target is not None:
        t_recheck = time.perf_counter() if timings is not None else 0.0
        try:
            try:
                interrupted, reason = await _run_recheck(recheck_target, held)
            except asyncio.CancelledError:
                if check_step is not None:
                    check_step(cancelled=True)
                raise
            if interrupted:
                cancelled_note = check_step(cancelled=True) if check_step is not None else None
                return StepExecution("not_run", note=cancelled_note or "Not run: interrupted before dispatch.")
            if reason is not None:
                if check_step is not None:
                    check_step(cancelled=True)
                return StepExecution("not_run", note=reason)
            if check_step is not None and (reason := check_step()) is not None:
                return StepExecution("not_run", note=reason)
        finally:
            if timings is not None:
                timings["recheck_ms"] = round((time.perf_counter() - t_recheck) * 1000.0, 1)

    sent = False

    async def send() -> Mapping[str, Any]:
        nonlocal sent
        sent = True
        on_event("tool_call", {"name": TOOL, "arguments": {"code": code, "title": title}})
        allowed = _key_options(authorize, code)
        if timings is None:
            return await desktop.call(title, code, **allowed)
        t_call = time.perf_counter()
        try:
            return await desktop.call(title, code, **allowed)
        finally:
            timings["driver_call_ms"] = round((time.perf_counter() - t_call) * 1000.0, 1)

    whole, answer = False, None
    try:
        # Cut at code_loop's limit, or when the run is paused or stopped; the desktop's worker is then reset.
        result = await limited(send, code, held, worker=worker, before_dispatch=check_step)
        whole = not isinstance(result, Cut) and dict(result).get("isError") is False
        if not isinstance(result, Cut):
            answer = dict(result)
            await read_ahead(result_text(answer))
    except asyncio.CancelledError:
        on_event("tool_cancelled", {"name": TOOL, "effect": "possible"})
        raise
    except Exception as error:
        if on_error is not None:
            on_error()
        told = plain_failure(error, failed)
        on_event("tool_error", {"name": TOOL, "error": sentence_of(told) or type(told).__name__})
        raise told
    finally:
        if bindings is not None:
            bindings.ran(code, None, whole=whole)
        # Told of code that was cut or failed too: it may have sent a part of its input.
        if sent and (ran := getattr(authorize, "code_ran", None)) is not None:
            ran(code, whole, "" if answer is None else result_text(answer))

    if isinstance(result, Cut):
        if not result.started:
            return StepExecution("not_run", note=result.note)
        on_event("tool_cancelled", {"name": TOOL, "effect": "possible"})
        return StepExecution(
            "ran",
            content=({"type": "text", "text": result.note},),
            is_error=True,
            note=result.note,
            uncertain=True,
        )

    on_event("tool_result", {"name": TOOL, "result": dict(result)})
    content = _content_blocks(result)
    cleared = worker.cleared_note()
    if cleared is not None:
        content = ({"type": "text", "text": cleared}, *content)
    not_in_front = getattr(authorize, "not_in_front", None)
    if not_in_front is not None and (behind := not_in_front(code)):
        content = (*content, {"type": "text", "text": behind_note(behind, result_text(result))})
    return StepExecution("ran", content=content, is_error=result.get("isError") is True)


@dataclass
class Driver:
    """An AgentPort whose decisions come from outside, one step at a time, until it is told to finish."""

    driving: Driving
    _queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    _current: _Step | None = None
    # What the bridge read for the step under way. The driver gives a later read as what changed since the last one, so
    # the other agent is given these too, or it would miss what changed before them.
    _read: list[str] = field(default_factory=list)
    _numbered: bool = False  # the other agent was shown an app since the driver last began to number its elements anew

    def step(self, step_id: str, title: str, code: str, *, holds: int = 0) -> None:
        self._queue.put_nowait(_Step(step_id, title, code, holds))

    def finish(self, summary: str) -> None:
        self._queue.put_nowait(_Finish(summary))

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        self.driving.worker.set_reset(getattr(self.driving.desktop, "reset", None))
        begin_run(authorize, self.driving.worker)
        if (reads_with := getattr(authorize, "reads_with", None)) is not None:
            reads_with(lambda code: self._look(authorize, code), finds_apps=False)
        # Code a step left running (a thread, another program) ends at a pause or a stop between steps too.
        watching = asyncio.ensure_future(reset_when_held(authorize, self.driving.worker))
        try:
            async with self.driving.desktop.turn():
                summary = await self._follow(on_event, authorize)
        except asyncio.CancelledError:
            self.cancel_pending()
            self.driving.worker.clear_soon()  # a stop, which may have come before the watch above saw it
            raise
        except Exception:
            self._answer_rest("failed", FAILED)
            await self.driving.worker.clear()
            raise
        finally:
            watching.cancel()
        self._answer_rest("no_task", NO_TASK)
        await self.driving.worker.clear()  # the task ended: what its steps left running ends with it
        return self.driving.worker.told(summary)

    async def close(self) -> None:
        """Join the stop's pending reset before the bridge closes the driver connection."""
        await self.driving.worker.clear()

    async def _follow(self, on_event: OnEvent, authorize: Authorize) -> str:
        while True:
            match await self._queue.get():
                case _Finish(summary):
                    return summary
                case _Step() as step:
                    self._current = step
                    answer = await self._carry_out(step, on_event, authorize)
                    self._current = None
                    self.driving.answer(answer)

    async def _look(self, authorize: Any, code: str) -> Reply | str | None:
        """The bridge's own read of the app a step works in, for the model that judges the step."""
        if self.driving.worker.fresh or not self._numbered:
            return None  # the read would number the elements anew, and the step names one by its old number
        if (note := await authorize.may_look(code)) is not None:
            return note
        try:
            result = dict(await asyncio.wait_for(self.driving.desktop.call(LOOK_TITLE, code), LOOK_TIMEOUT))
        except BaseException:
            self._numbered = False  # a call given up has the connection begin a new driver session
            raise
        text, ok = result_text(result), result.get("isError") is False
        await read_ahead(text)
        if ok:
            self._read.append(text)
        return Reply(ok, text)

    async def _carry_out(self, step: _Step, on_event: OnEvent, authorize: Authorize) -> StepAnswer:
        # A queued click may target the old screen. Only a fresh step can send input
        # after an interruption. Observations still wait for the usual admission.
        if step.holds != getattr(authorize, "holds", 0) and kept_may_send(step.code, self.driving.worker.kept):
            return StepAnswer(step.id, "not_run", note="Not run: interrupted while queued. Observe again before acting.")

        self._read = []
        self._numbered = self._numbered and not self.driving.worker.fresh

        def report_failed() -> None:
            # Answered here: the failure event cancels this task, which may land in the turn's cleanup.
            self._current = None
            self.driving.answer(StepAnswer(step.id, "failed", note=FAILED))

        execution = await run_step(
            self.driving.desktop,
            self.driving.worker,
            step.title,
            step.code,
            on_event,
            authorize,
            known=KNOWN,
            on_error=report_failed,
            bindings=self.driving.bindings,
        )
        self._numbered = self._numbered or any("Tree:" in str(block.get("text", "")) for block in execution.content)
        read = tuple({"type": "text", "text": f"{READ_FIRST}\n{text}"} for text in self._read)
        return StepAnswer(
            step.id,
            execution.outcome,
            (*read, *execution.content),
            is_error=execution.is_error,
            note=execution.note,
        )

    def cancel_pending(self) -> None:
        self._answer_rest("stopped", STOPPED)

    def _answer_rest(self, outcome: Outcome, note: str) -> None:
        """Every step not yet answered, the one under way first, gets this outcome."""
        waiting = [self._current] if self._current is not None else []
        self._current = None
        while not self._queue.empty():
            item = self._queue.get_nowait()
            if isinstance(item, _Step):
                waiting.append(item)
        for step in waiting:
            self.driving.answer(StepAnswer(step.id, outcome, note=note))
