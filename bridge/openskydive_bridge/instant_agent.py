"""An ``AgentPort`` that runs a single target-bound ``InstantStep`` via ``driver.run_step``."""

from __future__ import annotations

import asyncio
import inspect
import math
import time
from dataclasses import replace
from typing import Any, Awaitable, Callable, Mapping, Protocol, runtime_checkable

from .agent_port import Authorize, OnEvent
from .arbiter import VOICE_SOFT
from .commands.scroll import CONTINUOUS, Scrolling
from .authorizer import INTERRUPTED, NOT_RUN
from .code_loop import WhenReady, Worker, begin_run, reset_when_held
from .confirmation import STEERED_NOTE
from .driver import Desktop, StepExecution, log_words, plain_failure, run_step
from .error_kind import error_kind
from .failure import causes
from .instant import (
    ABORT_PREFIX,
    BINDING_PREFIX,
    MARKER_PRESSED,
    MARKER_SENT,
    MARKER_VERIFIED,
    MARKERS,
    NOTHING_SENT,
    TIMING_PREFIX,
    InstantStep,
    InstantTiming,
    abort_message,
    shown_step,
    turn_step,
    whole_command,
)
from .messages import Message
from .openjiuwen_shapes import AgentFailed
from .page_focus import PageFocus
from .page_wheel import PLACES, Seen, page_moved, picture_in
from .run_log import RunLog


# The script ends with these before it sends anything, because the driver does not list the browser or all its windows.
NOT_FOUND = frozenset({"missing", "incomplete"})


def _joined_text(content: tuple[Mapping[str, Any], ...]) -> str:
    parts = [b.get("text", "").strip() for b in content if isinstance(b.get("text"), str)]
    return "\n".join(p for p in parts if p)


def _parse_outcome(content: tuple[Mapping[str, Any], ...]) -> tuple[str, str]:
    """Parse structured markers emitted by the instant script: ``('abort', code)``, ``('verified', '')``, or ``('sent', '')``."""
    text = _joined_text(content)
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(ABORT_PREFIX):
            return ("abort", stripped[len(ABORT_PREFIX):].strip())
        if stripped == MARKER_VERIFIED:
            return ("verified", "")
    return ("sent", "")


def _came_to_its_end(content: tuple[Mapping[str, Any], ...]) -> bool:
    """Only discount the driver's report of a caught refusal after the script finished."""
    lines = [line.strip() for line in _joined_text(content).splitlines() if line.strip()]
    markers = [line for line in lines if line.startswith(MARKERS)]
    if not markers or not (markers[-1] in (MARKER_VERIFIED, MARKER_SENT) or markers[-1].startswith(ABORT_PREFIX)):
        return False
    if lines[-1].startswith("Shortcuts that this call sent: "):
        lines.pop()
    return (lines[-1].startswith("Presses that were not sent: ")
            and lines[-1].endswith("The code went on after this error: what it did before and after it stands.")
            and NOTHING_SENT in lines and any(line.startswith("ComputerUseError: ") for line in lines))



def _parse_binding(content: tuple[Mapping[str, Any], ...]) -> tuple[int, int] | None:
    """Parse numeric ``INSTANT_BINDING app_id=<int> window_ref=<int>`` emitted by the EveryApp script."""
    text = _joined_text(content)
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith(BINDING_PREFIX):
            continue
        vals: dict[str, int] = {}
        for token in stripped[len(BINDING_PREFIX):].split():
            key, sep, raw = token.partition("=")
            if not sep or key not in ("app_id", "window_ref"):
                continue
            try:
                vals[key] = int(raw)
            except ValueError:
                continue
        if "app_id" in vals and "window_ref" in vals:
            return (vals["app_id"], vals["window_ref"])
    return None


def _parse_script_timings(content: tuple[Mapping[str, Any], ...]) -> dict[str, float]:
    """Parse numeric ``INSTANT_TIMING lookup=... input=... verify=...`` markers from script output."""
    text = _joined_text(content)
    parsed: dict[str, float] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith(TIMING_PREFIX):
            continue
        for token in stripped[len(TIMING_PREFIX):].split():
            key, sep, raw = token.partition("=")
            if not sep or key not in ("lookup", "input", "verify"):
                continue
            try:
                val = float(raw)
            except ValueError:
                continue
            if math.isfinite(val) and val >= 0.0:
                parsed[key] = round(val, 1)
    return parsed


class _WithRealKeys:
    """The desktop for the one step whose chord the person's keyboard may press."""

    def __init__(self, desktop: Desktop, chord: str) -> None:
        self._desktop, self._chord = desktop, chord

    async def call(self, title: str, code: str, **allowed: bool | list[str]) -> Mapping[str, Any]:
        return await self._desktop.call(title, code, real_keys=self._chord, **allowed)


@runtime_checkable
class NamesApps(Protocol):
    """An authorize that judges a step by the app it is for (the bridge's Authorizer; a stand-in need not)."""

    def app_is(self, number: int, name: str) -> None: ...


def _name_app(authorize: Authorize, step: InstantStep) -> None:
    if step.bound_app is not None and isinstance(authorize, NamesApps):
        authorize.app_is(step.bound_app, step.target.app)


class WindowNotFound(Exception):
    """The driver lists no such window or refused the key, or a control would take it: nothing was sent and the agent can have it."""


def _after_driver_error(step: InstantStep, content: tuple[Mapping[str, Any], ...]) -> str:
    if step.seen is not None and MARKER_PRESSED in _joined_text(content).splitlines():
        return step.sent_summary
    raise _failure(step, content)


def _failure(step: InstantStep, content: tuple[Mapping[str, Any], ...]) -> Exception:
    """``WindowNotFound`` only when the driver says that it sent nothing and the script never came past its key press."""
    lines = [line.strip() for line in _joined_text(content).splitlines()]
    log_words("An instant command failed", " ".join(lines))
    if step.turn is not None:
        return WindowNotFound("unseen")  # a look sends nothing
    if MARKER_PRESSED in step.code and NOTHING_SENT in lines and MARKER_PRESSED not in lines:
        return WindowNotFound("refused")
    return AgentFailed(step.failed_summary)


def _sideways(step: InstantStep) -> bool:
    return step.action in {"scroll_left", "scroll_right"} and step.seen is not None


def _turned_once(step: InstantStep) -> bool:
    return step.seen is not None and (step.turn is not None or step.seen.place > 0)


def _not_sent(step: InstantStep, note: str) -> str:
    """What the person is told of a step that was not run. A note without a code is written for a model."""
    if _turned_once(step):
        return step.sent_summary
    if isinstance(note, Message):
        return note
    if note == NOT_RUN["act"]:
        return step.skipped_summary
    if note in (INTERRUPTED, STEERED_NOTE):
        return _worded(step, Message("done.interrupted"), "未执行：任务在发送前被中断。")
    log_words("An instant command was not run", note)
    return _worded(step, Message("done.notSent", title=step.command_title), f"未执行：{step.command_title}。没有发送任何操作。")


def _worded(step: InstantStep, message: Message, chinese: str) -> Message:
    return message.worded(chinese) if step.cjk else message


def _unsure(step: InstantStep) -> Message:
    return _worded(step, Message("failed.instantUnsure", title=step.command_title), f"此命令可能已执行，也可能没有：{step.command_title}。")


def _kind(said: str) -> str | None:
    """A fixed word for the run log; None for a refusal of which the outcome says as much."""
    kind = error_kind({"error": said or "no words"})
    return None if kind == "not_run" else kind


def _chain(error: Exception) -> str:
    return "\n".join(f"{type(cause).__name__}\n{cause}" for cause in causes(error))


class Reobserve(Message):
    def __new__(cls, look: InstantStep) -> "Reobserve":
        note = super().__new__(cls, "done.windowsChanged")
        note.look = look
        return note


class LeftToTheAgent(Message):
    """What the last look before the step found: nothing was sent, and the request goes to the agent."""


class InstantAgent:
    """Runs one verified ``InstantStep`` sharing ``driver.run_step`` (turn, gate, recheck, reset, events).

    Once committed to ``InstantAgent``, a refusal, stale target, cancellation or timeout after dispatch
    never falls back to the planner for a second attempt. ``WindowNotFound`` is raised before any input.
    """

    def __init__(
        self,
        step: InstantStep,
        desktop: Desktop,
        *,
        worker: Worker | None = None,
        mode: str = "act",
        scope_kind: str = "every_app",
        recheck_target: Callable[[], Awaitable[str | None] | str | None] | None = None,
        focus: PageFocus | None = None,
        started_at: float | None = None,
        target_lookup_ms: float = 0.0,
        build_step_ms: float = 0.0,
        run_log: RunLog | None = None,
        on_timing: Callable[[InstantTiming], None] | None = None,
        on_binding: Callable[[int, int], None] | None = None,
        on_invalidate_binding: Callable[[], None] | None = None,
        holds_epoch: Callable[[], int] | None = None,
        hand_over: Callable[[str, OnEvent, Authorize], Awaitable[str]] | None = None,
        steer: Callable[[str], bool] | None = None,
        hold_changed: Callable[[str, str], None] | None = None,
    ):
        self._step = step
        self._desktop = desktop
        self._mode = mode
        self._scope_kind = scope_kind
        self._recheck_target = recheck_target
        self._focus = focus
        self._worker = worker if worker is not None else Worker()
        self._started_at = started_at
        self._target_lookup_ms = round(target_lookup_ms, 1)
        self._build_step_ms = round(build_step_ms, 1)
        self._run_log = run_log if run_log is not None else RunLog.off()
        self._on_timing = on_timing
        self._on_binding = on_binding
        self._on_invalidate_binding = on_invalidate_binding
        self._holds_epoch = holds_epoch
        self._hand_over = hand_over
        self._steer_agent = steer
        self._tell_agent_hold = hold_changed
        self._scroll = Scrolling() if mode == "act" and any(step.action == item.action for item in CONTINUOUS) else None
        self._handed_over = False
        self._seen = ""  # the summary of a shortcut that was sent: the person sees what it did

    def aloud(self, answer: str, failure: str) -> str:
        """Nothing after a shortcut that was sent. Once the agent has the request, its answer, as after any task."""
        if self._handed_over:
            return answer
        return failure or ("" if answer == self._seen else answer)

    @property
    def scrolling(self) -> bool:
        return self._scroll is not None and not self._handed_over

    def scroll_current(self) -> bool:
        if not self.scrolling:
            return True
        assert self._scroll is not None
        return self._scroll.active()

    def steer(self, text: str) -> bool:
        if self.scrolling:
            assert self._scroll is not None
            return self._scroll.steer((whole_command(text) or "").casefold())
        return self._handed_over and self._steer_agent is not None and self._steer_agent(text)

    def hold_changed(self, event: str, by: str) -> None:
        """A pause or a resume, for the agent's run log once it has the request."""
        if self._scroll and (event == "resumed" or by == VOICE_SOFT):
            self._scroll.speaking(event == "paused")
        elif event == "paused":
            self.stop_scrolling()
        if self._handed_over and self._tell_agent_hold is not None:
            self._tell_agent_hold(event, by)

    def stop_scrolling(self) -> None:
        if self._scroll:
            self._scroll.stop()

    async def _still_scrolling(self) -> str | None:
        assert self._scroll is not None
        while await self._scroll.ready_to_scroll():
            epoch = self._scroll.voice_epoch
            refused = await self._target_refused()
            if not self._scroll.active():
                break
            if epoch is self._scroll.voice_epoch:
                return refused
        return Message("done.interrupted")

    def _finish_timing(
        self,
        *,
        started_at: float,
        outcome: str,
        step_timings: Mapping[str, float],
        script_timings: Mapping[str, float] | None = None,
        abort_code: str | None = None,
        failed_with: str | None = None,
    ) -> None:
        total_ms = round((time.perf_counter() - started_at) * 1000.0, 1)
        driver_call_ms = step_timings.get("driver_call_ms")
        script = script_timings or {}
        cua_lookup = script.get("lookup")
        cua_input = script.get("input")
        cua_verify = script.get("verify")
        has_script_parts = any(v is not None for v in (cua_lookup, cua_input, cua_verify))
        driver_overhead_ms: float | None = None
        if driver_call_ms is not None and has_script_parts:
            parts_sum = (cua_lookup or 0.0) + (cua_input or 0.0) + (cua_verify or 0.0)
            driver_overhead_ms = round(max(0.0, driver_call_ms - parts_sum), 1)
        timing = InstantTiming(
            action=self._step.action,
            mode=self._mode,
            scope=self._scope_kind,
            outcome=outcome,
            total_ms=total_ms,
            target_lookup_ms=self._target_lookup_ms,
            build_step_ms=self._build_step_ms,
            authorize_ms=step_timings.get("authorize_ms"),
            recheck_ms=step_timings.get("recheck_ms"),
            driver_call_ms=driver_call_ms,
            cua_window_lookup_ms=cua_lookup,
            cua_input_ms=cua_input,
            cua_verify_ms=cua_verify,
            driver_overhead_ms=driver_overhead_ms,
            abort_code=abort_code,
            error_kind=failed_with,
            driver_timing_combined=(driver_call_ms is not None and not has_script_parts),
            input_includes_postwrite_observation=(
                cua_input is not None and not self._step.skip_postwrite_observe
            ),
            window_cache_hit=self._step.used_window_cache,
        )
        self._run_log.mark("instant_finished", **timing.as_log_fields())
        if self._on_timing is not None:
            self._on_timing(timing)

    @property
    def current_step(self) -> InstantStep:
        return self._step

    def _desktop_for_the_step(self) -> Desktop | _WithRealKeys:
        return self._desktop if self._step.real_keys is None else _WithRealKeys(self._desktop, self._step.real_keys)

    def _wheel_check(self) -> Callable[[], Awaitable[str | None]] | None:
        if self._scroll:
            return self._still_scrolling
        return self._target_refused if _sideways(self._step) else None

    def _recheck(self, authorize: Authorize) -> Callable[[], Awaitable[str | None] | str | None] | WhenReady | None:
        """The last look at the target before the step is sent; for real keys, once the bar gave the keyboard back."""
        if check := self._wheel_check():
            return WhenReady(check, getattr(authorize, "before_dispatch", None))
        if _turned_once(self._step) and self._focus is not None:
            return self._before_middle
        if self._step.real_keys is None:
            return self._recheck_target

        async def look() -> str | None:
            await authorize.real_keys_next()
            refused = await self._target_refused()
            if refused is not None or self._step.real_keys not in ("home", "end"):
                return refused
            if self._focus is None or not await self._focus.keys_scroll():
                return LeftToTheAgent("done.unsure")
            return await self._target_refused()  # what has the keyboard can take a while to be known

        return look

    async def _before_middle(self) -> str | None:
        if await self._focus.on_a_number():
            return self._step.sent_summary
        return await self._target_refused()

    async def _target_refused(self) -> str | None:
        found = self._recheck_target() if self._recheck_target is not None else None
        return await found if inspect.isawaitable(found) else found

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if self._mode != "act":
            self._step = shown_step(self._step)
        try:
            return await self._run_steps(on_event, authorize)
        except WindowNotFound as error:
            if self._hand_over is None:
                return self._worker.told(abort_message(str(error), cjk=self._step.cjk))
        self._handed_over = True
        return await self._hand_over(conversation_id, on_event, authorize)

    async def _run_steps(self, on_event: OnEvent, authorize: Authorize) -> str:
        looked_again = False
        while True:
            try:
                ended = await self._run_step(on_event, authorize)
                if isinstance(ended, Reobserve):
                    ended = await self._observe_again(ended, on_event, authorize, looked_again)
                    looked_again = True
                if isinstance(ended, LeftToTheAgent):
                    raise WindowNotFound("not_foreground")
            except WindowNotFound:
                if summary := self._after_window_loss():
                    return self._worker.told(summary)
                if self._step.look is None or looked_again:
                    raise
                self._step, looked_again = self._step.look, True
                continue
            if isinstance(ended, str):
                return ended
            self._step = ended

    def _after_window_loss(self) -> str:
        if _turned_once(self._step):
            return self._seen or self._step.sent_summary
        if self._scroll and (self._seen or not self._scroll.active()):
            return self._seen or Message("done.interrupted")
        return ""

    async def _observe_again(self, note: Reobserve, on_event: OnEvent, authorize: Authorize, looked_again: bool) -> str | InstantStep:
        if looked_again:
            return note
        before = self._step.seen
        assert before is not None
        self._step = note.look
        try:
            fresh = await self._run_step(on_event, authorize)
        except WindowNotFound:
            return note
        if isinstance(fresh, str):
            return fresh
        after = fresh.seen
        if after is None or (after.app_id, after.window_ref) != (before.app_id, before.window_ref):
            return note
        return fresh

    async def _ended(self, kind: str, content: tuple[Mapping[str, Any], ...],
                     binding: tuple[int, int] | None) -> tuple[str, str | InstantStep]:
        step = self._step
        if step.turn is not None:
            picture = picture_in(content)
            if binding is None or picture is None:
                raise WindowNotFound("unseen")
            if step.seen is not None:
                if binding != (step.seen.app_id, step.seen.window_ref):
                    raise WindowNotFound("changed")
                return await self._turned(step, step.seen, content)
            return "looked", turn_step(step, Seen(*binding, picture, 0), False)
        if step.seen is not None:
            return await self._turned(step, step.seen, content)
        outcome, self._seen = ("verified", step.verified_summary) if kind == "verified" else ("sent", step.sent_summary)
        return outcome, self._worker.told(self._seen)

    async def _turned(self, step: InstantStep, seen: Seen, content: tuple[Mapping[str, Any], ...]) -> tuple[str, str | InstantStep]:
        picture = picture_in(content)
        moved = await asyncio.to_thread(page_moved, seen.picture, picture, self.scrolling) if picture else None
        if moved is None:
            raise AgentFailed(_unsure(step))
        if self._scroll:
            assert picture is not None
            return await self._after_scroll(step, replace(seen, picture=picture), moved)
        if moved:
            self._seen = step.verified_summary
            return "verified", self._worker.told(step.verified_summary)
        if not _sideways(step) and seen.place + 1 < len(PLACES) and step.look is not None:
            return "sent", turn_step(step.look, replace(seen, picture=picture, place=seen.place + 1), self._focus is None)
        return "sent", self._worker.told(step.sent_summary)

    async def _after_scroll(self, step: InstantStep, seen: Seen, moved: bool) -> tuple[str, str | InstantStep]:
        assert self._scroll is not None
        if not moved and step.look is not None:
            # The wheel reply can precede the browser's first painted frame.
            return "sent", replace(step.look, seen=step.seen)
        if moved:
            self._seen = step.verified_summary
            if await self._scroll.again():
                return "verified", turn_step(step.look or replace(step, seen=None), seen, False)
        if self._seen:
            return "verified", self._worker.told(self._seen)
        return "sent", self._worker.told(step.sent_summary)

    async def _proved(self) -> bool:
        return False

    async def _ready(self, step: InstantStep, authorize: Authorize) -> InstantStep | str:
        return step

    def _refused(self, step: InstantStep, why: str) -> str:
        if self._mode != "act":
            return step.shown_summary(self._mode)
        if self._on_invalidate_binding is not None:
            self._on_invalidate_binding()
        if self._scroll and self._seen:
            return self._seen
        return _not_sent(step, why)

    async def _dispatch(self, step: InstantStep, on_event: OnEvent, authorize: Authorize,
                        step_timings: dict[str, float]) -> tuple[StepExecution, str, str]:
        ready = await self._ready(step, authorize)
        if isinstance(ready, str):
            return StepExecution("not_run", note=ready), "not_run", ""
        self._step = step = ready
        execution = await run_step(
            self._desktop_for_the_step(),
            self._worker,
            step.title,
            step.code,
            on_event,
            authorize,
            known=None,
            risky=step.risky,
            recheck_target=self._recheck(authorize),
            timings=step_timings,
            bridge_owned=step.skip_postwrite_observe,
            as_said=step.aim is None,  # what a button named does is told by the app, not by the command
            failed=step.failed_summary,
        )
        # A step that needs a picture needs the whole answer.
        if (execution.is_error and step.turn is None and step.seen is None and NOTHING_SENT in step.code
                and _came_to_its_end(execution.content)):
            log_words("The driver refused a press of an instant command that came to its end", _joined_text(execution.content))
            execution = replace(execution, is_error=False)
        kind, code = _parse_outcome(execution.content)
        if execution.outcome == "ran" and not execution.is_error and not execution.uncertain and kind == "sent" and await self._proved():
            kind = "verified"
        return execution, kind, code

    async def _run_step(self, on_event: OnEvent, authorize: Authorize) -> str | InstantStep:
        step = self._step
        started_at = self._started_at if self._started_at is not None else time.perf_counter()
        start_holds = self._holds_epoch() if self._holds_epoch is not None else None
        step_timings: dict[str, float] = {}
        script_timings: dict[str, float] = {}
        outcome = "error"
        abort_code: str | None = None
        failed_with: str | None = None

        self._run_log.mark(
            "instant_started",
            action=step.action,
            mode=self._mode,
            scope=self._scope_kind,
            target_lookup_ms=self._target_lookup_ms,
            build_step_ms=self._build_step_ms,
            window_cache_hit=step.used_window_cache,
        )
        self._worker.set_reset(getattr(self._desktop, "reset", None))
        begin_run(authorize, self._worker)
        _name_app(authorize, step)
        watching = asyncio.ensure_future(reset_when_held(authorize, self._worker))
        try:
            try:
                async with self._desktop.turn():
                    execution, kind, code = await self._dispatch(step, on_event, authorize, step_timings)
                    step = self._step
            except WindowNotFound:
                outcome = "abort"
                raise
            except asyncio.CancelledError:
                outcome = "stopped"
                if self._on_invalidate_binding is not None:
                    self._on_invalidate_binding()
                self._worker.clear_soon()
                raise
            except Exception as error:
                outcome, failed_with = "error", _kind(_chain(error))
                if self._on_invalidate_binding is not None:
                    self._on_invalidate_binding()
                await self._worker.clear()
                raise plain_failure(error, step.failed_summary)
            finally:
                watching.cancel()

            # Instant runs only our static script (no background threads or subprocesses; ``import time``
            # in EveryApp is read-only perf_counter timing), so clean completion keeps the desktop worker warm.
            if execution.outcome == "not_run":
                outcome, failed_with = "not_run", _kind(execution.note)
                return self._refused(step, execution.note)

            if execution.uncertain:
                outcome = "uncertain"
                if self._on_invalidate_binding is not None:
                    self._on_invalidate_binding()
                raise AgentFailed(_unsure(step))  # its note is for a model

            if execution.is_error:
                outcome, failed_with = "error", _kind(_joined_text(execution.content))
                if self._on_invalidate_binding is not None:
                    self._on_invalidate_binding()
                return self._worker.told(_after_driver_error(step, execution.content))

            script_timings = _parse_script_timings(execution.content)
            if kind == "abort":
                outcome = "abort"
                abort_code = code or "unknown"
                if self._on_invalidate_binding is not None:
                    self._on_invalidate_binding()
                if code in NOT_FOUND:
                    raise WindowNotFound(code)
                return self._worker.told(abort_message(code, cjk=step.cjk))
            binding = _parse_binding(execution.content)
            if binding is not None and self._on_binding is not None:
                if self._holds_epoch is None or self._holds_epoch() == start_holds:
                    self._on_binding(binding[0], binding[1])
                elif self._on_invalidate_binding is not None:
                    self._on_invalidate_binding()
            outcome, ended = await self._ended(kind, execution.content, binding)
            return ended
        finally:
            self._finish_timing(
                started_at=started_at,
                outcome=outcome,
                step_timings=step_timings,
                script_timings=script_timings,
                abort_code=abort_code,
                failed_with=failed_with,
            )

    async def close(self) -> None:
        await self._worker.clear()
