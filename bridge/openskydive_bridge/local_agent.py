"""An ``AgentPort`` for a request that this computer does by itself, so that it begins and ends as every task does."""

import asyncio
import re
from collections.abc import Callable
from typing import ParamSpec, TypeVar

from .agent_port import Authorize, OnEvent
from .commands.sound import Change, NoSound, Sound, stayed
from .driver import plain_failure
from .messages import Message
from .openjiuwen_shapes import AgentFailed

ANSWERS_WITHIN_S = 3.0  # Core Audio has no limit of its own
_Given, _Got = ParamSpec("_Given"), TypeVar("_Got")


async def _in_time(does: Callable[_Given, _Got], *given: _Given.args) -> _Got:
    return await asyncio.wait_for(asyncio.to_thread(does, *given), ANSWERS_WITHIN_S)


class LocalAgent:
    """Gives an answer that is known already."""

    def __init__(self, answer: Message) -> None:
        self._answer = answer

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        return self._answer

    async def close(self) -> None:
        return


class SoundAgent(LocalAgent):
    """Changes the sound in Act mode. In Dry run it says what it would do, and in Guide what the person can do.

    A stop ends it between two steps, and the level is read after a pause: the person may have changed it meanwhile."""

    def __init__(self, change: Change, heard: re.Match[str], sound: Sound, *, mode: str, chinese: bool) -> None:
        self._change, self._heard, self._sound = change, heard, sound
        self._mode, self._chinese = mode, chinese
        self._heard_anyway = ""  # the answer that cloud voice does not say

    def aloud(self, answer: str, failure: str) -> str:
        return failure or ("" if answer == self._heard_anyway else answer)

    def _said(self, code: str, chinese: str) -> Message:
        """The sentence with this code about the change, or its words for a request in Chinese."""
        title, keys = self._change.title.spoken(self._chinese), self._change.key.spoken(self._chinese)
        said = Message(code, title=title, keys=keys) if code == "done.guide" else Message(code, title=title)
        return said.worded(chinese.format(title=title, keys=keys)) if self._chinese else said

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        match self._mode:
            case "dry":
                return self._said("done.dryRun", "预览完成：{title}（未执行）。")
            case "guide":
                return self._said("done.guide", "按 {keys} 可{title}。")
        try:
            return await self._changed(on_event, authorize)
        except TimeoutError as error:  # the call goes on in its thread
            raise AgentFailed(self._said("failed.instantUnsure", "此命令可能已执行，也可能没有：{title}。")) from error
        except Exception as error:
            raise plain_failure(error, self._said("failed.instantFailed", "openSkydive 未能完成此命令：{title}。")) from error

    async def _changed(self, on_event: OnEvent, authorize: Authorize) -> str:
        title = str(self._change.title.message)
        if (note := await authorize(title, "")) is not None:  # waits while the task is paused
            return note
        before = await _in_time(self._sound.level)
        if (wanted := self._change.wants(self._heard, before)) is None:
            raise NoSound("no such level")
        on_event("acted", {})
        if wanted.percent != before.percent:
            await _in_time(self._sound.set_percent, wanted.percent, before.percent)
            if (note := await authorize(title, "")) is not None:
                return note
        if wanted.muted != before.muted:
            await _in_time(self._sound.set_muted, wanted.muted)
        now = await _in_time(self._sound.level)
        if stayed(before, wanted, now):
            raise NoSound(f"the sound is {now}, not {wanted}")
        done = self._change.done(now).spoken(self._chinese)
        self._heard_anyway = done if self._change.quiet else ""
        return done
