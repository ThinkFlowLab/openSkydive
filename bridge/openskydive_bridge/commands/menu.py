"""Choosing a command in the menu bar of the app in front by its name."""

import re

from ..menus import bar_code, can_lose, find, harmless, menus_code
from .aimed import NAME, Aimed

COMMANDS = (
    Aimed(
        "menu",
        re.compile(rf"(?:menu(?: item)?[,:]? |菜单项?[,: ]*){NAME}"),
        find,
        step="choose", step_zh="在菜单中选择“{name}”", done="chosen", done_zh="已在菜单中选择“{name}”。",
        looks=(bar_code, menus_code), systems=frozenset({"darwin"}), can_lose=can_lose, harmless=harmless,
    ),
)
