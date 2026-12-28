"""Buttons of the video player in a page: into full screen, out of it, and past an ad."""

import re
from collections.abc import Callable

from ..controls import Control, button, controls, plain
from .aimed import Aimed

# Words that do not say whether the video or the window is meant: the player's button, where the page has one, or the window.
FULL_SCREEN = r"(?:(?:go|enter|make (?:it|this)|show (?:it|this) in) )?full ?screen(?: mode)?|(?:进入|打开)?全屏(?:模式|显示)?"
LEAVE_FULL_SCREEN = r"(?:exit|leave|close|end) (?:the )?full ?screen(?: mode)?|(?:退出|取消|关闭)全屏(?:模式)?"
FULL_SCREEN_ACTIONS = ("full_screen", "exit_full_screen")
_KEY = "(?:(?:keyboardshortcut|键盘快捷键)?[fk])?"  # YouTube puts the key into the name
_FULL = re.compile(rf"(?:enter)?fullscreen(?:mode)?{_KEY}|(?:进入)?全屏(?:模式|播放)?{_KEY}")
_EXIT = re.compile(rf"(?:exit|leave)fullscreen(?:mode)?{_KEY}|退出全屏(?:模式|播放)?{_KEY}")
_PLAYS = re.compile(rf"(?:play|pause|replay)(?:video)?{_KEY}|(?:重新)?播放(?:视频)?{_KEY}|暂停(?:视频|播放)?{_KEY}")
_SKIP_AD = re.compile("skipads?|跳过广告")


def _of_a_player(names: re.Pattern[str]) -> Callable[[str], Control | None]:
    """A map or a game has a full screen button too: only a player has one to play or pause beside it."""
    def find(tree: str) -> Control | None:
        plays = any(control.kind == "button" and control.enabled and _PLAYS.fullmatch(plain(control.name)) for control in controls(tree))
        return button(tree, names) if plays else None

    return find


def _presses(action: str, words: str, find: Callable[[str], Control | None]) -> Aimed:
    return Aimed(action, re.compile(f"(?P<name>{words})"), lambda tree, name, kind, literal: find(tree),
                 step="press", step_zh="按下“{name}”", done="pressed", done_zh="已按下“{name}”。", only_browsers=True, known_names=True)


COMMANDS = (
    _presses("full_screen", rf"{FULL_SCREEN}|(?:make|watch|play|show) the video (?:in )?full ?screen|(?:watch|play) (?:it|this) in full ?screen"
             r"|视频全屏(?:播放|显示)?|全屏播放(?:视频)?", _of_a_player(_FULL)),
    _presses("exit_full_screen", f"{LEAVE_FULL_SCREEN}|退出全屏播放", _of_a_player(_EXIT)),
    _presses("skip_ad", r"skip (?:the |this )?(?:ads?|advert|advertisement)|跳过(?:这个|这条|该)?广告", lambda tree: button(tree, _SKIP_AD)),
)
