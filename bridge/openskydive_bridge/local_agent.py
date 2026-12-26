"""An ``AgentPort`` for a request that this computer answers by itself, so that it begins and ends as every task does."""

from .agent_port import Authorize, OnEvent
from .messages import Message


class LocalAgent:
    def __init__(self, answer: Message) -> None:
        self._answer = answer

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        return self._answer

    async def close(self) -> None:
        return
