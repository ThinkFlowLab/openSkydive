"""The agent of a task that another agent drives: it carries out each step that agent sends."""

import asyncio
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Protocol

from .agent_port import Authorize, OnEvent
from .code_check import KNOWN, check
from .code_loop import Cut, Worker, begin_run, kept_may_send, limited, reset_when_held
from .protocol import Outcome, StepAnswer

TOOL = "computer_use"
STOPPED = "The user stopped the task. Steps already taken are not undone."
FAILED = "The desktop helper failed. Something may have changed; look before going on."
NO_TASK = "No task is being driven. Call begin first."


class Desktop(Protocol):
    """Runs computer-use code on the user's desktop."""

    def turn(self) -> AbstractAsyncContextManager[Any]:
        """The span in which one task uses the desktop's apps; its steps run inside it."""
        ...

    async def call(self, title: str, code: str) -> Mapping[str, Any]:
        """The computer_use tool's result as MCP sends it: ``content`` blocks and ``isError``."""
        ...

    async def close(self) -> None: ...


@dataclass(frozen=True)
class Driving:
    """What a session needs to let another agent drive: the desktop, and where step answers go."""

    desktop: Desktop
    answer: Callable[[StepAnswer], None]
    # The worker of the desktop's helper process, which outlives a task: reset on a pause or a stop between steps.
    worker: Worker = field(default_factory=Worker)


@dataclass(frozen=True)
class _Step:
    id: str
    title: str
    code: str
    holds: int


@dataclass(frozen=True)
class _Finish:
    summary: str


def _ran(step_id: str, result: Mapping[str, Any]) -> StepAnswer:
    blocks = result.get("content")
    content = tuple(block for block in blocks if isinstance(block, Mapping)) if isinstance(blocks, list) else ()
    return StepAnswer(step_id, "ran", content, is_error=result.get("isError") is True)


@dataclass
class Driver:
    """An AgentPort whose decisions come from outside, one step at a time, until it is told to finish."""

    driving: Driving
    _queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    _current: _Step | None = None

    def step(self, step_id: str, title: str, code: str, *, holds: int = 0) -> None:
        self._queue.put_nowait(_Step(step_id, title, code, holds))

    def finish(self, summary: str) -> None:
        self._queue.put_nowait(_Finish(summary))

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        self.driving.worker.set_reset(getattr(self.driving.desktop, "reset", None))
        begin_run(authorize, self.driving.worker)
        # Code a step left running (a thread, another program) ends at a pause or a stop between steps too.
        watching = asyncio.ensure_future(reset_when_held(authorize, self.driving.worker))
        try:
            async with self.driving.desktop.turn():
                summary = await self._follow(on_event, authorize)
        except asyncio.CancelledError:
            self._answer_rest("stopped", STOPPED)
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

    async def _carry_out(self, step: _Step, on_event: OnEvent, authorize: Authorize) -> StepAnswer:
        # A queued click may target the old screen. Only a fresh step can send input
        # after an interruption. Observations still wait for the usual admission.
        if step.holds != getattr(authorize, "holds", 0) and kept_may_send(step.code, self.driving.worker.kept):
            return StepAnswer(step.id, "not_run", note="Not run: interrupted while queued. Observe again before acting.")
        note = check(step.code, known=KNOWN)
        if note is None:
            note = await authorize(step.title, step.code)
        if note is not None:
            return StepAnswer(step.id, "not_run", note=note)

        async def send():
            on_event("tool_call", {"name": TOOL, "arguments": {"code": step.code, "title": step.title}})
            return await self.driving.desktop.call(step.title, step.code)

        try:
            # Cut at code_loop's limit, or when the run is paused or stopped; the desktop's worker is then reset.
            check_step = getattr(authorize, "before_dispatch", None)
            result = await limited(send, step.code, getattr(authorize, "held", None),
                                   worker=self.driving.worker, before_dispatch=check_step)
        except asyncio.CancelledError:
            on_event("tool_cancelled", {"name": TOOL, "effect": "possible"})
            raise
        except Exception as error:
            # Answered here: the failure event cancels this task, which may land in the turn's cleanup.
            self._current = None
            self.driving.answer(StepAnswer(step.id, "failed", note=FAILED))
            on_event("tool_error", {"name": TOOL, "error": str(error) or type(error).__name__})
            raise
        if isinstance(result, Cut):
            if not result.started:
                return StepAnswer(step.id, "not_run", note=result.note)
            on_event("tool_cancelled", {"name": TOOL, "effect": "possible"})
            return StepAnswer(step.id, "ran", ({"type": "text", "text": result.note},), is_error=True)
        ran = getattr(authorize, "code_ran", None)
        if ran is not None:
            ran(step.code, dict(result).get("isError") is False)
        on_event("tool_result", {"name": TOOL, "result": dict(result)})
        answer = _ran(step.id, result)
        note = self.driving.worker.cleared_note()
        if note is not None:
            answer = replace(answer, content=({"type": "text", "text": note}, *answer.content))
        return answer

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
