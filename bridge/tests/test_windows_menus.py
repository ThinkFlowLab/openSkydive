"""The classic menu bar on Windows: what it has, which command is chosen, and that no menu stays open."""

import ctypes
import re
from types import SimpleNamespace

import pytest
from tests.test_press_by_name import HEAD, Shop, said

import openskydive_bridge.session as session_mod
from openskydive_bridge import code_check, windows_menus
from openskydive_bridge.controls import Control
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.menus import find, harmless, items
from openskydive_bridge.windows_menus import choose_code, read_here

GREY, LINE, OPENS, DRAWN, PICTURE = 0x1, 0x800, 0x10, 0x100, 0x4
BAR = (
    ("&File", OPENS, (("&Open...\tCtrl+O", 0, ()), ("", LINE, ()), ("Fish && Chips", 0, ()), ("More", OPENS | 0x200, (("Inner thing...", 0, ()), ("&Quit all", 0, ()))), ("E&xit", 0, ()), ("S&luiten\tAlt+F4", 0, ()), ("Weg\tStrg+Q", 0, ()))),
    ("编辑(&E)", OPENS, (("导出为 PDF(&P)...", 0, ()), ("&Undo\tCtrl+Z", 0, ()), ("&Copy", GREY, ()), ("Twin", 0, ()), ("Twin", 0, ()), ("Delete", 0, ()))),
    ("Run!", 0, ()),
    ("Empty", OPENS, ()),
    ("Nine", OPENS | 0x900, (("One of nine", 0, ()),)),
)


class Menus:
    """user32 as it answers for one window, with every menu as a number."""

    def __init__(self, bar: tuple) -> None:
        self._menus = [bar]

    def GetMenu(self, window: int) -> int:
        return 1 if window == 7 else 0

    def GetMenuItemCount(self, menu: int) -> int:
        return len(self._menus[menu - 1])

    def GetMenuState(self, menu: int, at: int, how: int) -> int:
        assert how == 0x400
        return self._menus[menu - 1][at][1]

    def GetSubMenu(self, menu: int, at: int) -> int:
        self._menus.append(self._menus[menu - 1][at][2])
        return len(self._menus)

    def GetMenuStringW(self, menu: int, at: int, text: ctypes.Array, most: int, how: int) -> int:
        assert how == 0x400 and most == len(text)
        text.value = self._menus[menu - 1][at][0][:most - 1]
        return len(text.value)


@pytest.fixture
def bar(monkeypatch):
    def set_to(menus: tuple | None) -> None:
        monkeypatch.setattr(windows_menus, "_menu_calls", lambda: None if menus is None else Menus(menus))
    set_to(BAR)
    return set_to


def test_every_command_is_known_by_its_menus_without_its_keys(bar):
    assert {(item.number, item.enabled) for item in items(read_here(7))} == {(-1, True)}
    assert [(item.path, item.opens) for item in items(read_here(7))] == [
        (("File", "Open..."), False), (("File", "Fish & Chips"), False), (("File", "More"), True), (("File", "More", "Inner thing..."), False), (("File", "More", "Quit all"), False), (("File", "Exit"), False), (("File", "Sluiten"), False), (("File", "Weg"), False),
        (("编辑(E)", "导出为 PDF(P)..."), False), (("编辑(E)", "Undo"), False), (("编辑(E)", "Copy"), False), (("编辑(E)", "Twin"), False), (("编辑(E)", "Twin"), False),
        (("编辑(E)", "Delete"), False), (("Nine", "One of nine"), False)]


@pytest.mark.parametrize("name, found", (
    ("导出为 pdf", "编辑(E) > 导出为 PDF(P)..."), ("inner thing", "File > More > Inner thing..."), ("exit", "File > Exit"), ("copy", "编辑(E) > Copy"),
    ("more", None), ("twin", None), ("file", None), ("run", None),
))
def test_the_one_command_with_the_whole_name(bar, name, found):
    control = find(read_here(7), name, None, name)
    assert (control and control.name) == found


@pytest.mark.parametrize("name", ("导出(E)...", "打开...(O)", "新建(N)"))
def test_the_key_beside_a_name_is_no_part_of_it(name):
    assert harmless(f"menu item {name}, Shortcut: ", f"文件(F) > {name}")
    assert not harmless(f"menu item {name}, Shortcut: ", f"文件(F) > 最近使用(R) > {name}")


def nested(depth: int) -> tuple:
    return (("Leaf", 0, ()),) if depth == 0 else (("Down", OPENS, nested(depth - 1)),)


@pytest.mark.parametrize("menus", (
    None, (), (("File", OPENS, (("Drawn", DRAWN, ()),)),), (("File", OPENS, (("Picture", PICTURE, ()),)),), (("File", OPENS, (("", 0, ()),)),),
    (("File", OPENS, tuple((f"n{n}", 0, ()) for n in range(1001))),), nested(6),
))
def test_menus_that_cannot_be_read_whole_have_no_command(bar, menus):
    bar(menus)
    assert items(read_here(7)) == ()


def test_the_most_and_the_deepest_that_is_read(bar):
    bar((("File", OPENS, tuple((f"n{n}", 0, ()) for n in range(1000))),))
    assert len(items(read_here(7))) == 1000
    bar(nested(5))
    assert items(read_here(7))[-1].path == ("Down",) * 5 + ("Leaf",)


def test_a_window_without_a_menu_bar_has_no_command(bar):
    assert read_here(8) == ""


class Failed(Exception):
    def __init__(self, effect: str) -> None:
        super().__init__(effect)
        self.effect, _, self.window_lifecycle = effect.partition(", ")


def row(name: str, states: str) -> str:
    return f"\t12 menu item{states} {name}, Shortcut: o\n"


def ran(name: str, tree: str, *, fails: dict[str, str]) -> tuple[list[str], list[str]]:
    """What the script does in the app and what it prints. ``fails``: the effect that the driver reports for a failed act."""
    done, printed = [], []

    def act(what: str) -> None:
        done.append(what)
        if what in fails:
            raise Failed(fails[what])

    def element(path: list[dict[str, str]]) -> SimpleNamespace:
        (wanted,) = path
        assert wanted["role"] == "menu item"
        return SimpleNamespace(open_menu=lambda: act(f"open {wanted['name']}"), click=lambda: act(f"click {wanted['name']}"))

    def read(*, view: str, window: int, full: bool) -> SimpleNamespace:
        assert (view, window, full) == ("tree", 3, True)
        return SimpleNamespace(text=tree)

    app = SimpleNamespace(element=element, read=read, press_key=lambda key, window: act(f"{key} {window}"))
    code = choose_code(Control(-1, "menu", name, True, None, False, False), "a:1", 3, ("PRESSED", "SENT", "ABORT:"))
    assert not takes_over_input(code) and not keys_to_front(code) and code_check.check(code) is None
    try:
        exec(code, {"computer": SimpleNamespace(app={"a:1": app}.__getitem__), "ComputerUseError": Failed, "print": printed.append})
    except Failed as error:
        printed.append(f"error {error}")
    return done, printed


@pytest.mark.parametrize("states", ("", " (reports focus)"))
def test_the_menus_on_the_way_are_opened_and_the_command_is_clicked_once(states):
    assert ran("File > More > Go (now), 1.5...", row('"Go (now), 1.5..."', states), fails={}) == (
        ["open File", "open More", "click Go (now), 1.5..."], ["PRESSED", "SENT"])
    assert ran("文件 > 导出, 全部", row('"导出, 全部"', states), fails={})[0] == ["open 文件", "click 导出, 全部"]
    assert ran("File > Exit", row("Exit", states), fails={}) == (["open File", "click Exit"], ["PRESSED", "SENT"])


@pytest.mark.parametrize("tree, says", (
    (row("Exit", " (reported disabled, reports focus)"), "ABORT:greyed"), (row("Exit now", ""), "ABORT:missing"), ("", "ABORT:missing"),
    (row("Exit", "") + row("Exit", ""), "ABORT:missing"), ("\t12 button Exit\n", "ABORT:missing"),
))
def test_what_was_opened_is_closed_when_nothing_is_chosen(tree, says):
    assert ran("File > More > Exit", tree, fails={}) == (["open File", "open More", "escape 3", "escape 3", "escape 3"], [says])


@pytest.mark.parametrize("fails, done", (
    ({"open File": "none"}, ["open File"]),
    ({"open More": "none"}, ["open File", "open More", "escape 3", "escape 3"]),
    ({"click Exit": "none"}, ["open File", "open More", "click Exit", "escape 3", "escape 3", "escape 3"]),
    ({"click Exit": "possible, observed"}, ["open File", "open More", "click Exit"]),
    ({"click Exit": "none, closed"}, ["open File", "open More", "click Exit", "escape 3", "escape 3", "escape 3"]),
    ({"open More": "possible, closed"}, ["open File", "open More"]),
))
def test_a_refused_act_closes_the_menus_and_one_that_may_have_worked_gets_no_key(fails, done):
    assert ran("File > More > Exit", row("Exit", ""), fails=fails) == (done, [f"error {next(iter(fails.values()))}"])


def test_a_command_that_closes_its_window_was_chosen():
    assert ran("File > Exit", row("Exit", ""), fails={"click Exit": "possible, closed"}) == (["open File", "click Exit"], ["PRESSED", "SENT"])


class Desk(Shop):
    def __init__(self, says: str) -> None:
        super().__init__()
        self._says = says

    def _answer(self, code: str) -> str:
        if ".open_menu()" in code:
            self.pressed.append(1)
            return self._says
        return self._before + HEAD if ".read(" in code else super()._answer(code)


@pytest.fixture
def _on_windows(monkeypatch, bar):
    monkeypatch.setattr(session_mod, "PLATFORM", "win32")


CHOSEN = "INSTANT_PRESSED\nINSTANT_SENT"


@pytest.mark.asyncio
@pytest.mark.usefixtures("_on_windows")
@pytest.mark.parametrize("words, says, summary", (
    ("menu Inner thing", CHOSEN, "Chose “File > More > Inner thing...” in the menu."), ("菜单 导出为 PDF", CHOSEN, "已在菜单中选择“编辑(E) > 导出为 PDF(P)...”。"),
    ("menu undo", "INSTANT_ABORT:greyed", "“编辑(E) > Undo” is greyed out in the menu now. Nothing was chosen."),
))
async def test_a_command_is_chosen_with_no_model(words, says, summary):
    desktop = Desk(says)
    assert await said(words, desktop) == (summary, [], []) and desktop.pressed == [1]
    assert re.search(r'app = computer\.app\("instance:A:1"\)', desktop.codes[-1])


@pytest.mark.asyncio
@pytest.mark.usefixtures("_on_windows")
@pytest.mark.parametrize("words, question", (("menu exit", "Choose “File > Exit”?"), ("menu sluiten", "Choose “File > Sluiten”?"), ("menu weg", "Choose “File > Weg”?"), ("menu quit all", "Choose “File > More > Quit all”?"), ("menu delete", "Choose “编辑(E) > Delete”?")))
@pytest.mark.parametrize("allow", (True, False))
async def test_a_command_that_can_lose_something_asks_before_a_menu_opens(words, question, allow):
    desktop = Desk(CHOSEN)
    _, asked, model = await said(words, desktop, allow=allow)
    assert (asked, model, desktop.pressed) == ([question], [], [1] if allow else [])


@pytest.mark.asyncio
@pytest.mark.usefixtures("_on_windows")
@pytest.mark.parametrize("words, says", (("menu twin", CHOSEN), ("menu nothing", CHOSEN), ("menu open", "INSTANT_ABORT:missing")))
async def test_an_uncertain_command_goes_to_the_agent_once(words, says):
    summary, asked, model = await said(words, Desk(says))
    assert (summary, asked) == ("Planner handled it.", []) and len(model) == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("_on_windows")
async def test_the_place_of_a_command_is_answered_and_no_menu_opens():
    desktop = Desk(CHOSEN)
    assert await said("where is Inner thing?", desktop) == ("Menu: File > More > Inner thing...", [], []) and desktop.pressed == []
