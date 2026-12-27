"""Going to a browser tab by words of its title."""

import re

from ..controls import titled
from .aimed import NAME, Aimed

# These say where a tab is, which its title does not.
_PLACES = frozenset((
    "next previous prev current active open new right left middle rightmost leftmost 下一个 上一个 当前 其他 另一个 右边 左边 旁边"
).split())


def _says_where(heard: re.Match[str]) -> bool:
    return heard["name"] in _PLACES or heard["name"].isdigit()


COMMANDS = (
    Aimed(
        "tab_by_title",
        re.compile(rf"(?:(?:go|switch|change|jump)(?: back)? to (?:the )?|切换到|切到|转到|回到){NAME}的?(?: tab|标签页|标签|选项卡)"),
        lambda tree, name, kind, literal: titled(tree, name, kind),
        step="showTab", step_zh="切换到标签页“{name}”", done="tabShown", done_zh="已切换到标签页“{name}”。",
        satisfied=lambda tab: tab.selected, already="tabShowing", already_zh="标签页“{name}”已在显示。",
        unless=_says_where, only_browsers=True,
    ),
)
