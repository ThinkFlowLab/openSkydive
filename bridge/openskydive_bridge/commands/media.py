"""Play, pause, next and previous for whatever plays. ``play``, ``pause`` and ``stop`` alone are openSkydive's own words."""

import re
from collections.abc import Callable

from ..messages import Message
from .local import Computer, Local, Reply, Wish
from .shortcut import sentence

_WHAT = r"(?:music|song|track|playback|video|audio|podcast)"


def _asks(wish: Wish, told: Reply) -> Callable[[re.Match[str], Computer], Reply | None]:
    def do(heard: re.Match[str], computer: Computer) -> Reply | None:
        return told if computer.media is not None and computer.media.ask(wish) else None
    return do


def _command(wish: Wish, title_zh: str, done_zh: str, words: re.Pattern[str]) -> Local:
    code = f"music{wish.capitalize()}"
    return Local(wish, words, Reply(Message(f"step.{code}"), title_zh), _asks(wish, Reply(Message(f"done.{code}"), done_zh)), acts=True,
                 offered=lambda computer: computer.media is not None)


COMMANDS = (
    _command("play", "播放音乐", "正在播放音乐。", sentence(
        rf"(?:play|resume|unpause|continue|start) (?:(?:the|my) {_WHAT}|music)", r"(?:继续)?(?:播放|放)(?:音乐|歌曲)")),
    _command("pause", "暂停音乐", "音乐已暂停。", sentence(
        rf"(?:pause|stop)(?: playing)? (?:(?:the|my) {_WHAT}|music)", r"(?:暂停|停止|停掉|关掉)(?:播放)?(?:音乐|歌曲)|(?:暂停|停止)播放")),
    _command("next", "下一首", "已切到下一首。", sentence(
        r"(?:(?:play|go to|skip to) )?(?:the )?next (?:song|track)|skip (?:this|the) (?:song|track)", r"(?:播放|放|切到|切换到|换)?下一[首曲](?:歌曲?|音乐)?|切歌")),
    _command("previous", "上一首", "已切到上一首。", sentence(
        r"(?:(?:play|go to|go back to|back to) )?(?:the )?previous (?:song|track)", r"(?:播放|放|切到|切换到|回到|返回)?上一[首曲](?:歌曲?|音乐)?")),
)
