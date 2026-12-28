"""The commands in the classic menu bar of a Windows window. Reading them opens nothing; choosing one opens its menus, as a click does."""

import ctypes
import json
import re
from collections.abc import Iterator

from .controls import Control
from .foreground import _user32
from .menus import BETWEEN, Listed, listed

_BY_POSITION, _LINE, _DRAWN, _PICTURE, _OPENS = 0x400, 0x800, 0x100, 0x4, 0x10  # MF_BYPOSITION, MF_SEPARATOR, MF_OWNERDRAW, MF_BITMAP, MF_POPUP
_MOST, _DEEPEST, _LONGEST = 1000, 6, 512
_MNEMONIC = re.compile("&(.)")


class _Unread(Exception):
    """A menu that is not there, or that draws its commands itself."""


def _menu_calls():
    user32 = _user32()
    if user32 is None:
        return None
    from ctypes import wintypes

    menu, number = wintypes.HMENU, wintypes.UINT
    for name, result, *arguments in (
        ("GetMenu", menu, wintypes.HWND), ("GetMenuItemCount", ctypes.c_int, menu), ("GetSubMenu", menu, menu, ctypes.c_int),
        ("GetMenuState", number, menu, number, number),
        ("GetMenuStringW", ctypes.c_int, menu, number, wintypes.LPWSTR, ctypes.c_int, number),
    ):
        call = getattr(user32, name)
        call.restype, call.argtypes = result, arguments
    return user32


def _flags(state: int) -> int:
    """For a menu, the higher bits are the number of its commands."""
    return state & 0xFF if state & _OPENS else state


def _written(user32, menu: int, at: int, flags: int) -> tuple[str, str]:
    """The name and the shortcut."""
    text = ctypes.create_unicode_buffer(_LONGEST)
    if flags & (_DRAWN | _PICTURE) or not user32.GetMenuStringW(menu, at, text, _LONGEST, _BY_POSITION):
        raise _Unread
    name, _, shortcut = text.value.partition("\t")
    return _MNEMONIC.sub(r"\1", name), shortcut


def _items(user32, menu: int, path: tuple[str, ...]) -> Iterator[Listed]:
    count = user32.GetMenuItemCount(menu) if menu and len(path) < _DEEPEST else -1
    if not 0 <= count <= _MOST:
        raise _Unread
    for at in range(count):
        flags = _flags(user32.GetMenuState(menu, at, _BY_POSITION))
        if flags & _LINE:
            continue
        name, shortcut = _written(user32, menu, at, flags)
        yield (*path, name), bool(flags & _OPENS), shortcut
        if flags & _OPENS:
            yield from _items(user32, user32.GetSubMenu(menu, at), (*path, name))


def read_here(window: int) -> str:
    """The commands of this window for ``menus.items``, or nothing when a part of them cannot be read."""
    if (user32 := _menu_calls()) is None:
        return ""
    try:
        return listed(row for row in _items(user32, user32.GetMenu(window), ()) if len(row[0]) > 1)
    except _Unread:
        return ""


def _element(name: str) -> str:
    return f'app.element([{{"role": "menu item", "name": {json.dumps(name)}}}])'


def choose_code(control: Control, app: str, window: int, markers: tuple[str, str, str]) -> str:
    """Opens the menus on the way, chooses the command if it is there once and not greyed out, and closes what it opened if not."""
    pressed, sent, abort = map(json.dumps, markers)
    *menus, name = control.name.split(BETWEEN)
    row = rf"(?m)^\t*\d+ menu item(?: \(([^)]*)\))? (?:{re.escape(name)}|{re.escape(json.dumps(name, ensure_ascii=False))})(?=,|$)"
    return "\n".join([
        "import re",
        f"app = computer.app({json.dumps(app)})",
        "opened, clicked = 0, False",
        "try:",
        *(line for menu in menus for line in (f"    {_element(menu)}.open_menu()", "    opened += 1")),
        f"    rows = re.findall({json.dumps(row)}, app.read(view='tree', window={window}, full=True).text)",
        "    if len(rows) == 1 and 'disabled' not in rows[0]:",
        "        clicked = True",
        f"        {_element(name)}.click()",
        "        opened = 0",
        f"        print({pressed})",
        f"        print({sent})",
        "    else:",
        f"        print({abort} + ('greyed' if len(rows) == 1 else 'missing'))",
        "except ComputerUseError as error:",
        "    opened = opened if error.effect == 'none' else 0",
        "    if not clicked or error.effect == 'none' or error.window_lifecycle != 'closed':",
        "        raise",
        f"    print({pressed})",  # the command closed its own window
        f"    print({sent})",
        "finally:",
        "    if opened:",
        # Each Esc closes one menu, and the last one gives the keyboard back to the window.
        "        for _ in range(opened + 1):",
        f"            app.press_key('escape', window={window})",
    ])
