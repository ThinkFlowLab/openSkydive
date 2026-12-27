"""Commands addressed to the system media player."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from ..messages import Message
from .answers import Reply
from .shortcut import sentence

Wish = Literal["play", "pause", "next", "previous"]
_WHAT = r"(?:music|song|track|playback|video|audio|podcast)"


class MediaError(Exception):
    """The player did not confirm the requested operation."""


class Media(Protocol):
    def ask(self, wish: Wish, allowed: Callable[[], bool]) -> bool: ...


@dataclass(frozen=True)
class Request:
    wish: Wish
    title: Message
    result: Message
    chinese: bool


@dataclass(frozen=True)
class _Command:
    wish: Wish
    words: re.Pattern[str]
    title: Reply
    done: Reply


def _command(wish: Wish, title_zh: str, done_zh: str, words: re.Pattern[str]) -> _Command:
    code = f"music{wish.capitalize()}"
    return _Command(wish, words, Reply(Message(f"step.{code}"), title_zh), Reply(Message(f"done.{code}"), done_zh))


COMMANDS = (
    _command("play", "播放音乐", "正在播放音乐。", sentence(
        rf"(?:play|resume|unpause|continue|start) (?:(?:the|my) {_WHAT}|music)", r"(?:继续)?(?:播放|放)(?:音乐|歌曲)")),
    _command("pause", "暂停音乐", "音乐已暂停。", sentence(
        rf"(?:pause|stop)(?: playing)? (?:(?:the|my) {_WHAT}|music)", r"(?:暂停|停止|停掉|关掉)(?:播放)?(?:音乐|歌曲)|(?:暂停|停止)播放")),
    _command("next", "下一首", "已请求播放下一首。", sentence(
        r"(?:(?:play|go to|skip to) )?(?:the )?next (?:song|track)|skip (?:this|the) (?:song|track)", r"(?:播放|放|切到|切换到|换)?下一[首曲](?:歌曲?|音乐)?|切歌")),
    _command("previous", "上一首", "已请求播放上一首。", sentence(
        r"(?:(?:play|go to|go back to|back to) )?(?:the )?previous (?:song|track)", r"(?:播放|放|切到|切换到|回到|返回)?上一[首曲](?:歌曲?|音乐)?")),
)


def request(words: str, chinese: bool) -> Request | None:
    for command in COMMANDS:
        if command.words.fullmatch(words.casefold()):
            return Request(command.wish, command.title.spoken(chinese), command.done.spoken(chinese), chinese)
    return None
