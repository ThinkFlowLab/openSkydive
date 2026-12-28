import re

from ..chords import KEY_ALIASES
from ..controls import named
from .aimed import ARTICLE, KIND, NAME, Aimed

_KEYS = KEY_ALIASES | frozenset((
    "apps contextmenu ins arrowdown arrowleft arrowright arrowup pgup pgdn pgdown "
    "page_down page_up plus minus equal equals "
    "tab space bar spacebar insert page arrow caps lock "
    "print screen fn key 回车 空格 退格 删除 上 下 左 右"
).split())
_CLICKED = ("click", "点", "单击")  # what no key can be


def _means_a_key(heard: re.Match[str]) -> bool:
    keys = re.split(r"[\s+-]+", heard["name"].removesuffix("键"))
    return not heard.string.startswith(_CLICKED) and heard["kind"] in (None, "tab") and all(
        key in _KEYS or len(key) <= 1 or re.fullmatch(r"f\d+", key) for key in keys)


COMMANDS = (
    Aimed(
        "press",
        re.compile(rf"(?:(?:click|press|tap)(?: on)? {ARTICLE}|点击|单击|点一下|按一下|按下|按){NAME}{KIND}"),
        named,
        step="press", step_zh="按下“{name}”", done="pressed", done_zh="已按下“{name}”。",
        unless=_means_a_key,
    ),
)
