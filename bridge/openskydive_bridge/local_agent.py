"""Return a local answer through the agent interface."""

from collections.abc import Awaitable, Callable

from .agent_port import Authorize, OnEvent
from .messages import Message


class LocalAgent:
    def __init__(self, answer: Callable[[], Awaitable[Message]]) -> None:
        self._answer = answer

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        return await self._answer()

    def aloud(self, answer: str, failure: str) -> str:
        return failure

    async def close(self) -> None:
        return
