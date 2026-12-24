"""An ``AgentPort`` that runs a single target-bound ``InstantStep`` via ``driver.run_step``."""

from __future__ import annotations

import asyncio
from typing import Any, Callable, Mapping

from .agent_port import Authorize, OnEvent
from .authorizer import NOT_RUN
from .code_loop import Worker, begin_run, reset_when_held
from .driver import Desktop, run_step
from .instant import InstantStep
from .openjiuwen_shapes import AgentFailed


def _error_text(content: tuple[Mapping[str, Any], ...]) -> str:
    parts = [b.get("text", "").strip() for b in content if isinstance(b.get("text"), str)]
    joined = " ".join(p for p in parts if p)
    return joined or "The instant desktop action failed."


class InstantAgent:
    """Runs one verified ``InstantStep`` sharing ``driver.run_step`` (turn, gate, recheck, reset, events).

    Once committed to ``InstantAgent``, a refusal, stale target, cancellation or timeout after dispatch
    never falls back to the planner for a second attempt.
    """

    def __init__(
        self,
        step: InstantStep,
        desktop: Desktop,
        *,
        worker: Worker | None = None,
        mode: str = "act",
        recheck_target: Callable[[], str | None] | None = None,
    ):
        self._step = step
        self._desktop = desktop
        self._mode = mode
        self._recheck_target = recheck_target
        self._worker = worker if worker is not None else Worker()

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        step = self._step
        self._worker.set_reset(getattr(self._desktop, "reset", None))
        begin_run(authorize, self._worker)
        watching = asyncio.ensure_future(reset_when_held(authorize, self._worker))
        try:
            async with self._desktop.turn():
                execution = await run_step(
                    self._desktop,
                    self._worker,
                    step.title,
                    step.code,
                    on_event,
                    authorize,
                    known=None,
                    risky=step.risky,
                    recheck_target=self._recheck_target,
                )
        except asyncio.CancelledError:
            self._worker.clear_soon()
            raise
        except Exception:
            await self._worker.clear()
            raise
        finally:
            watching.cancel()

        await self._worker.clear()

        if execution.outcome == "not_run":
            if self._mode in ("dry", "guide"):
                return step.dry_summary
            if execution.note == NOT_RUN["act"]:
                return step.skipped_summary
            return execution.note or step.skipped_summary

        if execution.uncertain:
            raise AgentFailed(execution.note or "Timed out after sending input; the action may or may not have run.")

        if execution.is_error:
            raise AgentFailed(_error_text(execution.content))

        return self._worker.told(step.summary)

    async def close(self) -> None:
        await self._worker.clear()
