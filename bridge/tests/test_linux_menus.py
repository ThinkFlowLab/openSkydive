"""The menu bar of a Linux window, as the driver wrote that of Mousepad on a hosted machine."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.test_press_by_name import Shop, said

import openskydive_bridge.session as session_mod
from openskydive_bridge import code_check
from openskydive_bridge.controls import Control
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import Target
from openskydive_bridge.menus import FURTHER, can_lose, find, find_place, items, linux_code

RECORDED = Path(__file__).parent / "fixtures" / "driver-menus"
# Its Document menu lists every programming language, and is left out here.
WINDOW = re.sub(r"\t+8 menu .*\n.*\n.*\n", "", (RECORDED / "mousepad-window.txt").read_text(encoding="utf-8"))
MENUS = {number: (RECORDED / f"mousepad-{name}.txt").read_text(encoding="utf-8")
         for number, name in ((4, "file"), (5, "edit"), (6, "search"), (7, "view"), (9, "help"))}


def told(*menus: str) -> str:
    return f"INSTANT_MENUS {json.dumps(menus)}\n"


SEEN = WINDOW + FURTHER + told(*MENUS.values())


def test_the_menus_are_read_one_by_one_without_input(capsys):
    code = linux_code(WINDOW, "org.xfce.mousepad", 0)
    assert not takes_over_input(code) and not keys_to_front(code) and code_check.check(code) is None
    app = SimpleNamespace(element=lambda number: SimpleNamespace(read=lambda: SimpleNamespace(text=MENUS[number])))
    exec(code, {"computer": SimpleNamespace(app={"org.xfce.mousepad": app}.__getitem__)})
    assert capsys.readouterr().out == told(*MENUS.values())


@pytest.mark.parametrize("name, control", (
    ("select all", Control(85, "menu", "Edit > Select All", True, None, False, False)), ("open", Control(57, "menu", "File > Open...", True, None, False, False)),
    ("clear history", Control(59, "menu", "File > Open Recent > Clear History", True, None, False, False)),
    ("undo", Control(73, "menu", "Edit > Undo", False, None, False, False)), ("open recent", None), ("file", None), ("nothing", None),
))
def test_the_one_command_with_the_whole_name(name, control):
    assert find(SEEN, name, None, "") == control


def test_the_place_of_a_menu_that_the_window_does_not_show():
    assert find_place(SEEN, "open recent", None, "").name == "File > Open Recent"
    assert find_place(SEEN, "fullscreen", None, "") is None  # the toolbar has it too


FILE, EDIT, *REST = MENUS.values()


@pytest.mark.parametrize("seen", (
    WINDOW, told(*MENUS.values()), WINDOW + told(FILE, EDIT), WINDOW + told(FILE.replace("\t72 menu item", "\t\t72 menu item"), EDIT, *REST),
    WINDOW + told(FILE + "\t99 menu item (selectable) \"More      \"\n", EDIT, *REST), WINDOW + told(FILE + "Tree: diff\n", EDIT, *REST),
    WINDOW + told(FILE.replace("\t\t59 menu item", '\t\tChildren: 0/9 read; partial: "x"\n\t\t59 menu item'), EDIT, *REST),
    WINDOW.replace("3 menu bar", "3 menu bar\n\t\t\t2 menu bar") + told(*MENUS.values()), WINDOW.replace("3 menu bar", "3 container") + told(*MENUS.values()),
    WINDOW.replace("0/19 read", "19/19 read") + told(*MENUS.values()), WINDOW.replace("\t9 menu (selectable) Help", "\t9 button Help") + told(*MENUS.values()),
))
def test_menus_that_were_read_in_part_have_no_command(seen):
    assert items(seen) == ()


@pytest.mark.parametrize("window", (WINDOW.replace("3 menu bar", "3 container"), WINDOW.replace("0/2 read", "2/2 read"), "", "\t3 menu bar\n"))
def test_a_window_without_a_closed_menu_bar_is_not_read_further(window):
    assert linux_code(window, "a", 0) is None


def test_a_check_box_in_a_menu_is_a_command_and_a_description_is_only_text():
    menus = [FILE.replace("menu item (selectable) \"Reload", "check menu item (on) \"Reload").replace("Quit Mousepad", "Quit, partial"), EDIT, *REST]
    assert find(WINDOW + told(*menus), "reload", None, "").name == "File > Reload"


def test_a_check_box_that_deletes_asks_first():
    assert can_lose('check menu item (selectable) "Delete mail after download      ", Selected children: 0, Description: x')
    assert not can_lose('radio menu item (on) "Reload      ", Description: Delete, close and quit')


TITLE = "/tmp/trial/menu-note.txt - Mousepad"


class Mousepad(Shop):
    def _answer(self, code: str) -> str:
        if "INSTANT_MENUS" in code:
            return "".join(MENUS.values()) + told(*MENUS.values())
        if "INSTANT_APP" in code:
            return f"INSTANT_APP org.xfce.mousepad window=0\n{WINDOW}"
        return super()._answer(code)


@pytest.mark.asyncio
@pytest.mark.parametrize("words, allow, end", (
    ("menu select all", None, ("Chose “Edit > Select All” in the menu.", [], [85])), ("菜单 word", None, ("Planner handled it.", [], [])),
    ("menu undo", None, ("“Edit > Undo” is greyed out in the menu now. Nothing was chosen.", [], [])),
    ("menu quit", False, ("Skipped: Choose “File > Quit”.", ["Choose “File > Quit”?"], [])),
    ("where is Contents?", None, ("Menu: Help > Contents", [], [])),
))
async def test_a_command_is_chosen_by_its_own_action(monkeypatch, words, allow, end):
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    desktop = Mousepad()
    said_at_the_end, asked, _ = await said(words, desktop, allow=allow, front=lambda: Target("mousepad", 7, TITLE, program="Mousepad", x11_pid=3))
    assert (said_at_the_end, asked, desktop.pressed) == end
    if desktop.pressed:
        assert 'computer.app("org.xfce.mousepad").element(85).perform_action("click")' in desktop.codes[-1]
