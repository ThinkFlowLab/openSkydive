"""Choosing a command in the menu bar of the app in front by its name, and saying where one is."""

import re
from dataclasses import replace

from ..menus import bar_code, can_lose, find, find_place, harmless, linux_code, menus_code, press_on_linux
from ..windows_menus import choose_code, read_here
from .aimed import NAME, Aimed

_ON_A_MAC = (
    Aimed(
        "menu",
        re.compile(rf"(?:menu(?: item)?[,:]? |菜单项?[,: ]*){NAME}"),
        find,
        step="choose", step_zh="在菜单中选择“{name}”", done="chosen", done_zh="已在菜单中选择“{name}”。",
        looks=(bar_code, menus_code), systems=frozenset({"darwin"}), can_lose=can_lose, harmless=harmless,
    ),
    Aimed(
        "menu_path",
        re.compile(rf"(?:(?=.*(?P<suffix> in the menus?\?*$|在哪个菜单))|)(?P<where>where(?:'s| is) (?:the )?)?{NAME}(?(where)(?: in the menus?)?|在(?:哪里|哪儿|哪个菜单里?))\?*"),
        find_place,
        step="findInMenus", step_zh="在菜单中查找“{name}”", done="menuPath", done_zh="菜单：{name}",
        looks=(bar_code, menus_code), systems=frozenset({"darwin"}), answers=True,
    ),
)

def _elsewhere(command: Aimed) -> dict[str, Aimed]:
    """The same command on Windows and Linux."""
    return {
        "win32": replace(command, looks=(), read_here=read_here, press=None if command.answers else choose_code),
        "linux": replace(command, looks=(linux_code,), press=None if command.answers else press_on_linux),
    }


COMMANDS = tuple(replace(command, systems=command.systems | {"win32", "linux"}, on=_elsewhere(command)) for command in _ON_A_MAC)
