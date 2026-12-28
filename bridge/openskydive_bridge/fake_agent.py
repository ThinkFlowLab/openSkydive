"""An agent that plays a fixed script, for tests and for running without a model."""

import asyncio
from contextlib import AbstractAsyncContextManager, nullcontext
from typing import Any, Mapping, Sequence

from .agent_port import Authorize, OnEvent
from .messages import Message

STEP_ASKED = "The assistant's next step:"  # in a question about one step, not about the whole task
TOOL = "computer_use"

DEMO_SCRIPT: tuple[tuple[str, str], ...] = (
    (Message("step.demoRead"), "app.read()"),
    (Message("step.demoMenu"), "app.element(2).click()"),
    (Message("step.demoExport"), "app.element(7).click()"),
    (Message("step.demoCheck"), "app.read()"),
)


class FakeAgent:
    """Makes each scripted (title, code) call that is authorized, in order."""

    def __init__(self, script: Sequence[tuple[str, str]], step_delay: float = 0.0):
        self._script = tuple(script)
        self._step_delay = step_delay

    async def judge(self, question: str) -> str:
        """No model, and a script that acts on nothing (ask_first.py): no step deletes or pays, nor would any."""
        return '{"step": "no"}' if STEP_ASKED in question else "never"

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        made = 0
        for title, code in self._script:
            if await authorize(title, code) is not None:
                continue
            on_event("tool_call", {"name": TOOL, "arguments": {"code": code, "title": title}})
            await asyncio.sleep(self._step_delay)
            on_event("tool_result", {"name": TOOL, "result": {}})
            made += 1
        total = len(self._script)
        return Message("done.allSteps", total=total) if made == total else Message("done.someSteps", made=made, total=total)

    async def close(self) -> None:
        """Nothing to let go of."""


class DemoDesktop:
    """A desktop that clicks nothing: each step takes a moment and says what it would have run."""

    def __init__(self, step_delay: float = 0.0):
        self._step_delay = step_delay

    def turn(self) -> AbstractAsyncContextManager[Any]:
        return nullcontext()

    async def call(self, title: str, code: str, **_options: object) -> Mapping[str, Any]:
        await asyncio.sleep(self._step_delay)
        return {"content": [{"type": "text", "text": f"Demo: nothing was clicked. Would have run:\n{code}"}], "isError": False}

    async def close(self) -> None:
        """Nothing to let go of."""
