"""Words that show the numbers on controls, take them away, and press a control by its number."""

import re

from .shortcut import sentence

SHOW = sentence(r"show (?:me )?(?:the )?numbers", r"显示(?:数字|编号)")
HIDE = sentence(r"hide (?:the )?numbers", r"隐藏(?:数字|编号)")
CLICK = sentence(r"click (?:on )?(?:number )?(?P<name>[1-9][0-9]?)", r"(?:点击|单击|点一下) ?(?P<name_zh>[1-9][0-9]?)(?: ?号)?")


def clicked(text: str) -> int | None:
    """The number that is asked to be clicked, when that is the whole request."""
    heard = CLICK.fullmatch(text)
    return None if heard is None else int(heard["name"] or heard["name_zh"])
