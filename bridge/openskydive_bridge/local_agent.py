"""Runs one local command as a task, so that it has a mode, a pause, a stop and an ending like any other."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable

from .agent_port import OnEvent
from .authorizer import NOT_RUN, Authorizer
from .commands.local import CannotDo, Computer, Consent, Local, Permission, Reply
from .messages import Message

_LOG = logging.getLogger(__name__)


class LocalAgent:
    def __init__(self, command: Local, heard: re.Match[str], computer: Computer, *, mode: str, zh: bool,
                 hand_over: Callable[[str, OnEvent, Authorizer], Awaitable[str]]) -> None:
        self._command, self._heard, self._computer = command, heard, computer
        self._mode, self._zh, self._hand_over = mode, zh, hand_over
        self._title = command.title.spoken(zh)

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorizer) -> str:
        if self._command.acts and self._mode != "act":
            return self._told(Message("done.dryRun", title=self._title), f"预览完成：{self._title}（未执行）。")
        try:
            permission, consent = await asyncio.to_thread(self._permission)
            if (note := await self._may_run(authorize, permission, consent)) is not None:
                return note
            if permission is not None and not await _given(permission, consent):
                return self._refused(await self._hand_over(conversation_id, on_event, authorize), permission)
            reply = await asyncio.to_thread(self._command.do, self._heard, self._computer)
        except (CannotDo, OSError) as error:
            _LOG.info("Local command %s: %s", self._command.action, type(error).__name__)
            return self._told(Message("done.cannot", title=self._title), f"这台电脑无法完成：{self._title}。")
        if reply is None:
            return await self._hand_over(conversation_id, on_event, authorize)
        return reply.spoken(self._zh)

    async def close(self) -> None:
        return

    def _told(self, message: Message, chinese: str) -> Message:
        return Reply(message, chinese).spoken(self._zh)

    def _permission(self) -> tuple[Permission | None, Consent]:
        permission = self._command.needs(self._computer)
        return permission, Consent.YES if permission is None else permission.state()

    async def _may_run(self, authorize: Authorizer, permission: Permission | None, consent: Consent) -> str | None:
        """Why it does not run. It waits here while paused. What the system is about to ask is said first."""
        if permission is not None and consent is Consent.NOT_ASKED:
            question = self._told(Message("step.mayControl", app=permission.app, step=self._title),
                                  f"允许 openSkydive 控制“{permission.app}”，用于{self._title}（接下来 macOS 会询问）")
            note = await authorize(question, "", always_ask=True)
        else:
            note = await authorize(self._title, "")
        return self._told(Message("done.skipped", title=self._title), f"已跳过：{self._title}。") if note == NOT_RUN["act"] else note

    def _refused(self, summary: str, permission: Permission) -> Message:
        """What the agent did, and why it was the agent."""
        note = self._told(Message("done.mayNotControl", app=permission.app),
                          f"macOS 不允许 openSkydive 控制“{permission.app}”，所以这次由智能体完成。可在“系统设置 → 隐私与安全性 → 自动化”中更改。")
        return Message("done.and", summary=summary, note=note)


async def _given(permission: Permission, consent: Consent) -> bool:
    """Whether the person lets openSkydive control the app; asked by the system when they have not been."""
    return consent is Consent.YES or (consent is Consent.NOT_ASKED and await asyncio.to_thread(permission.ask))
