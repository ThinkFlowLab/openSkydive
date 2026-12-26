"""Runs one local command as a task, so that it has a mode, a pause, a stop and an ending like any other."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable

from .agent_port import Authorize, OnEvent
from .commands.local import CannotDo, Computer, Local
from .messages import Message

_LOG = logging.getLogger(__name__)


class LocalAgent:
    def __init__(self, command: Local, heard: re.Match[str], computer: Computer, *, mode: str, zh: bool,
                 hand_over: Callable[[str, OnEvent, Authorize], Awaitable[str]]) -> None:
        self._command, self._heard, self._computer = command, heard, computer
        self._mode, self._zh, self._hand_over = mode, zh, hand_over

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        title = self._command.title.spoken(self._zh)
        if self._command.acts and self._mode != "act":
            told = Message("done.dryRun", title=title)
            return told.worded(f"预览完成：{title}（未执行）。") if self._zh else told
        if (note := await authorize(title, "")) is not None:  # waits while paused; a new instruction ends it
            return note
        try:
            reply = await asyncio.to_thread(self._command.do, self._heard, self._computer)
        except (CannotDo, OSError) as error:
            _LOG.info("Local command %s: %s", self._command.action, type(error).__name__)
            told = Message("done.cannot", title=title)
            return told.worded(f"这台电脑无法完成：{title}。") if self._zh else told
        if reply is None:
            return await self._hand_over(conversation_id, on_event, authorize)
        return reply.spoken(self._zh)

    async def close(self) -> None:
        return
