"""Pressing a button, a link, a tab or a checkbox by its name."""

import re

from ..controls import named
from .aimed import KIND, NAME, Aimed

_KEYS = frozenset((
    "enter return escape esc tab space bar spacebar backspace delete del insert home end page up down left right arrow caps lock "
    "print screen shift ctrl control alt option cmd command win windows fn key 回车 空格 退格 删除 上 下 左 右"
).split())
_CLICKED = ("click", "点")  # what no key can be


def _means_a_key(heard: re.Match[str]) -> bool:
    """ "press enter", "press command k" and "按回车键" are about the keyboard. "press the delete button" is not."""
    keys = re.split(r"[\s+]+", heard["name"].removesuffix("键"))
    return not heard.string.startswith(_CLICKED) and heard["kind"] is None and all(
        key in _KEYS or len(key) == 1 or re.fullmatch(r"f\d+", key) for key in keys)


COMMANDS = (
    Aimed(
        "press",
        re.compile(rf"(?:(?:click|press|tap)(?: on)? (?:the )?|点击|单击|点一下|按一下|按下|按){NAME}{KIND}"),
        named,
        step="press", step_zh="按下“{name}”", done="pressed", done_zh="已按下“{name}”。",
        unless=_means_a_key,
    ),
)
