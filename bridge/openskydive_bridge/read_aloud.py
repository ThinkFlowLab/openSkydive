"""Reads the selected text aloud with a voice of this computer. The text goes from the app to the voice and nowhere else."""

import asyncio
import logging
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .agent_port import Authorize, OnEvent
from .commands.media import MediaError
from .computer_media import asked
from .instant import Target
from .local_agent import CommandPreview, LocalAccess, PermissionAgent
from .messages import Message
from .openjiuwen_shapes import AgentFailed

log = logging.getLogger(__name__)

LONGEST = 20_000  # characters, some twenty minutes
LOOKS_EVERY_S = 0.05
SELECTED_WITHIN_S = 15.0  # a Mac starts a driver for it


@dataclass(frozen=True)
class Voice:
    command: Callable[[str], list[str]]  # for this text, which it reads from its standard input
    hush: tuple[str, ...]  # what ends the sound where the program that asked for it does not; empty where it does
    one_line: bool


@dataclass(frozen=True)
class Speech:
    selected: Callable[[Target], Awaitable[str | None]]  # "" when nothing is; None where it cannot be told
    voice: Voice


class ReadAloudAgent(PermissionAgent):
    """The sound ends with a stop, a pause and the end of the run."""

    def __init__(self, speech: Speech, target: Target, access: LocalAccess, preview: CommandPreview, listening: Callable[[], bool],
                 chinese: bool) -> None:
        super().__init__(access, preview)
        self._speech, self._target, self._listening, self._chinese = speech, target, listening, chinese

    @property
    def sends_nothing(self) -> bool:
        return not self._handed_over

    def _said(self, code: str, chinese: str) -> Message:
        message = Message(code)
        return message.worded(chinese) if self._chinese else message

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        title = self._said("step.readAloud", "朗读选中的文字")
        if (preview := await self._preview.before(title, self._chinese)) is not None:
            return preview
        if self._listening():
            return self._said("done.readVoiceOn", "语音正在收听，会听到电脑的朗读。请先关闭语音，再说一次。")
        if (note := await authorize(str(title), "")) is not None:
            return note
        epoch = self._initial
        text = await self._selected()
        if epoch is None or self._epoch() != epoch:
            return self._said("done.interrupted", "未执行：任务在发送前被中断。")
        if text is None:
            self._handed_over = True
            return await self._hand_over(conversation_id, on_event, authorize)
        if not text.strip():
            return self._said("done.nothingSelected", "没有找到选中的文字。请先选中要朗读的文字。")
        on_event("acted", {})
        return await self._read(text, epoch, title)

    async def _selected(self) -> str | None:
        try:
            return await asyncio.wait_for(self._speech.selected(self._target), SELECTED_WITHIN_S)
        except (TimeoutError, OSError, ValueError, AgentFailed) as error:
            log.warning("Could not read what is selected: %s", type(error).__name__)
            return None

    async def _read(self, text: str, epoch: int, title: Message) -> Message:
        voice = self._speech.voice
        part = text[:LONGEST]
        try:
            command = await asyncio.to_thread(voice.command, part)
            process = await asyncio.create_subprocess_exec(
                *command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, MediaError) as error:
            raise AgentFailed(Message("failed.instantFailed", title=title)) from error
        sent = " ".join(part.split()) if voice.one_line else part
        speaking = asyncio.ensure_future(process.communicate(sent.encode()))
        try:
            while not speaking.done() and self._epoch() == epoch:
                await asyncio.wait({speaking}, timeout=LOOKS_EVERY_S)
            if not speaking.done():
                return self._said("done.readStopped", "已停止朗读。")
        finally:
            await self._silence(process, speaking)
        if process.returncode:
            log.warning("The voice of this computer ended with code %s", process.returncode)
            raise AgentFailed(Message("failed.instantFailed", title=title))
        if len(text) > LONGEST:
            return self._said("done.readPart", "已朗读选中文字的前 20,000 个字符。")
        return self._said("done.readAloud", "已朗读选中的文字。")

    async def _silence(self, process: asyncio.subprocess.Process, speaking: asyncio.Future) -> None:
        if speaking.done():
            return
        process.kill()
        if self._speech.voice.hush:
            try:
                await asyncio.to_thread(asked, *self._speech.voice.hush)
            except MediaError as error:
                log.warning("The speech service was not told to stop: %s", error)
        await speaking
