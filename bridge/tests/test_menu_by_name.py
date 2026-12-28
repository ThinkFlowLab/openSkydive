"""Choosing a menu command by its name: which words ask for it, which item it is, and that nothing else is chosen."""

import json
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.test_instant import RecordingPlanner
from tests.test_press_by_name import HEAD, Shop, said

import openskydive_bridge.session as session_mod
from openskydive_bridge import code_check
from openskydive_bridge.controls import Control
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import Target, match, plan
from openskydive_bridge.menus import bar_code, can_lose, find, harmless, items, menus_code
from openskydive_bridge.scope import EveryApp, OneApp

FILE = """20 menu
	21 menu item New, Shortcut: ⌘N
	22 menu item Open…, Shortcut: ⌘O
	23 menu item Open Recent
		24 menu
			25 menu item notes.txt
	26 menu item (disabled)
	27 menu item Export as PDF…
	28 menu item (disabled) Revert to Saved
	29 menu item Close, Shortcut: ⌘W
	30 menu item Close All
	31 menu item Page Setup, A4
	32 menu item Print 2 pages…"""
EDIT = """40 menu
	41 menu item (disabled) Undo, Shortcut: ⌘Z
	42 menu item Delete
	43 menu item Find
		44 menu
			45 menu item Find…, Shortcut: ⌘F
			46 menu item Find and Replace…, Shortcut: ⌥⌘F
	47 menu item Twin
	48 menu item Twin
	49 menu item 导出为 PDF…
	50 menu item (selected) Spelling
	51 menu item Leave, Shortcut: ⌥⌘Q
	52 menu item Hard Reset
	53 menu item Zoom In"""
BAR = ("Apple", "File", "Edit")


def window(*names: str) -> str:
    return HEAD + "\t4 button New\nApplication menu:\n9 menu bar\n" + "".join(f"\t{n} menu bar item {name}\n" for n, name in enumerate(names, 10))


def menu(body: str) -> str:
    return f'Window 0: "Shop", App: "Shop" (window scope); computer.app(\'instance:A:1\').read(window=0).\nWindow 0: "Shop" (main, current, reports input, not expanded); window=0\nScope: application menu.\n{body}\n'


def told(*texts: str) -> str:
    return f"INSTANT_MENUS {json.dumps(texts)}\n"


WHOLE = HEAD + told(window(*BAR)) + told(menu(FILE), menu(EDIT))


class Menus(Shop):
    """An app with a menu bar. ``then`` changes the menus after so many calls, ``says`` is the driver's answer to a press."""

    def __init__(self, *bodies: str, bar: tuple[str, ...] = BAR, then: Mapping[int, tuple[str, ...]] | None = None) -> None:
        super().__init__()
        self._bodies, self._bar, self._later = bodies or (FILE, EDIT), bar, then or {}

    def _answer(self, code: str) -> str:
        self._bodies = self._later.get(len(self.codes), self._bodies)
        if "INSTANT_MENUS" not in code:
            return super()._answer(code)
        texts = [menu(body) for body in self._bodies] if "menu_path" in code else [window(*self._bar)]
        return "".join(texts) + told(*texts)


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


@pytest.mark.parametrize("words, name", (
    ("menu Export as PDF", "export as pdf"), ("menu item Export as PDF…", "export as pdf"), ("Menu: Save", "save"), ("menu, Save", "save"),
    ("please menu “Save as…”", "“save as...”"), ("菜单 导出为 PDF", "导出为 pdf"), ("菜单导出为 PDF", "导出为 pdf"), ("菜单项：保存", "保存"),
    ("请菜单 “保存”", "“保存”"),
))
def test_what_is_heard_as_a_menu_command(words, name):
    intent = match(words)
    assert intent is not None and (intent.action, intent.heard["name"]) == ("menu", name)


@pytest.mark.parametrize("words", (
    "menu", "菜单", "menus Save", "open the menu", "menu Save?", "菜单保存？", "don't use menu Save", "the menu for tonight", "menu this", "menu\nSave",
    "show the menu Save", "打开菜单",
))
def test_other_words_are_for_the_model(words):
    assert match(words) is None


SHOP = Target("Shop", 7, "Shop", visible_count=1)


@pytest.mark.parametrize("target, scope, platform, starts", (
    (SHOP, EveryApp(), "darwin", True), (SHOP, EveryApp(), "win32", True), (Target("Shop", 7, "Shop", program="shop"), EveryApp(), "linux", True), (SHOP, EveryApp(), "linux", False),
    (SHOP, OneApp("Shop"), "darwin", False), (Target("openSkydive", 7, "Settings"), EveryApp(), "darwin", False), (None, EveryApp(), "darwin", False),
))
def test_it_is_for_the_app_in_front_and_not_openskydive(target, scope, platform, starts):
    assert (plan("menu Save", target=target, scope=scope, platform=platform) is not None) is starts


def test_the_menus_are_read_without_input_and_without_the_apple_menu():
    first, second = bar_code(HEAD, "instance:A:1", 0), menus_code(HEAD + told(window(*BAR)), "instance:A:1", 0)
    assert first.count(".read(") == 1 and "window=" not in first
    assert second.count(".read(") == 2 and "Apple" not in second and 'menu_path=["File"], window=0' in second and 'menu_path=["Edit"], window=0' in second
    for code in (first, second):
        assert not takes_over_input(code) and not keys_to_front(code) and code_check.check(code) is None


def test_what_the_reads_say_comes_back_in_one_line(capsys):
    asked = []

    def read(**options: object) -> SimpleNamespace:
        asked.append(options)
        return SimpleNamespace(text=window(*BAR) if "menu_path" not in options else menu(FILE if options["menu_path"] == ["File"] else EDIT))

    computer = SimpleNamespace(app={"instance:A:1": SimpleNamespace(read=read)}.__getitem__)
    seen = HEAD
    for look in (bar_code, menus_code):
        exec(look(seen, "instance:A:1", 3), {"computer": computer})
        seen += capsys.readouterr().out
    assert seen == WHOLE and asked[1:] == [{"view": "tree", "menu_path": [name], "window": 3, "full": True} for name in ("File", "Edit")]


@pytest.mark.parametrize("bar", (
    window(), window("File", "Edit"), window("Apple"), window(*BAR) + "Application menu:\n", "",
))
def test_an_app_without_a_readable_menu_bar_is_not_read_further(bar):
    assert menus_code(told(bar), "a", 0) is None and menus_code("", "a", 0) is None


def test_an_item_is_known_by_its_menus():
    found = {item.number: item for item in items(WHOLE)}
    assert found[25].path == ("File", "Open Recent", "notes.txt") and found[27].path == ("File", "Export as PDF…")
    assert found[23].opens and not found[27].opens and not found[24 + 1].opens
    assert not found[28].enabled and found[27].enabled and found[50].enabled
    assert 26 not in found and 20 not in found


def test_it_goes_by_the_names_of_its_menus():
    assert find(WHOLE, "notes.txt", None, "") == Control(25, "menu", "File > Open Recent > notes.txt", True, None, False, False)
    assert find(WHOLE, "undo", None, "") == Control(41, "menu", "Edit > Undo", False, None, False, False)


@pytest.mark.parametrize("name, number", (
    ("export as pdf", 27), ("export as pdf...", 27), ("“export as pdf”", 27), ("导出为 pdf", 49), ("notes.txt", 25), ("find and replace", 46),
    ("print 2 pages", 32), ("print 2 pages…", 32), ("page setup, a4", 31), ("delete", 42), ("undo", 41), ("spelling", 50),
    ("export", None), ("twin", None), ("find", None), ("open recent", None), ("save", None), ("apple", None), ("file", None), ("…", None),
))
def test_the_one_item_with_the_whole_name(name, number):
    found = find(WHOLE, name, None, name)
    assert (found and found.number) == number


def shown(*menus: str) -> str:
    return HEAD + told(window(*BAR)) + told(*menus)


@pytest.mark.parametrize("seen", (
    HEAD, HEAD + told(window(*BAR)), shown(menu(FILE)), shown(menu(FILE), menu(EDIT), menu(EDIT)), WHOLE + told(menu(EDIT)), HEAD + told(window()) + told(),
    shown(menu(FILE), menu(EDIT) + "Menu discovery partial: budget exhausted"), shown(menu(FILE), menu(EDIT) + "Application menu tree partial: slow"),
    shown("Directory partial: timeout\n" + menu(FILE), menu(EDIT)), shown(menu(FILE), menu(EDIT) + "Tree: diff"),
    shown(menu(FILE), menu(EDIT.replace("\t\t44 menu", "\t\tChildren: 0/19 read; partial: \"partly collected\""))),
    shown(menu(FILE), menu(EDIT).replace("Scope: application menu.", "Scope: working-window menu.")),
    shown(menu(FILE), menu(EDIT.replace("47 menu item Twin", "47 Menüobjekt Twin"))),
    shown(menu(FILE), menu(EDIT).replace("(main, current", "(current")),
    shown(menu(FILE), menu(EDIT).replace('0: "Shop" (main, current, reports input', '1: "Find" (main, current, reports input')),
    shown(menu(FILE), menu(EDIT).replace('"Shop" (main, current', '"Shop (main, no)" (current')),
))
def test_menus_that_were_read_in_part_have_no_item(seen):
    assert items(seen) == () and find(seen, "export as pdf", None, "") is None


RECORDED = Path(__file__).parent / "fixtures" / "driver-menus"  # TextEdit on macOS, as the driver wrote it on a hosted Mac


@pytest.mark.parametrize("name, place, enabled", (
    ("export as pdf", "File > Export as PDF…", True), ("select line", "Edit > Find > Select Line...", True), ("copy", "Edit > Copy", False),
    ("check document now", "Edit > Spelling and Grammar > Check Document Now", True), ("mail", "File > Share > Mail", True), ("find", None, None),
))
def test_the_menus_of_a_real_app(name, place, enabled):
    seen = shown(*((RECORDED / f"textedit-{menu}.txt").read_text(encoding="utf-8") for menu in ("file", "edit")))
    found = find(seen, name, None, "")
    assert (found and (found.name, found.enabled)) == (place and (place, enabled))


def test_the_search_field_of_the_help_menu_is_no_command_and_no_gap():
    """macOS puts it there once a menu was used."""
    help_menu = (RECORDED / "textedit-help.txt").read_text(encoding="utf-8")
    assert find(shown(menu(FILE), help_menu), "textedit help", None, "").number == 364
    assert find(shown(menu(FILE), help_menu), "search result", None, "") is None
    grouped = help_menu.replace("363 column Index (0-based): 0", "363 menu item TextEdit Help")
    assert find(shown(menu(FILE), grouped), "textedit help", None, "") is None  # there are two
    unread = '\t\t\tChildren: 0/9 read; partial: "observed children partly collected"\n'
    for changed in (help_menu.replace("\t364 menu item", f"{unread}\t364 menu item"), help_menu.replace("360 menu item", "360 menu item Fonts"), help_menu.replace("\t\t361", "\t361"), help_menu.replace("364 menu item", "364 Menüobjekt")):
        assert items(shown(menu(FILE), changed)) == ()


def test_a_name_that_says_partial_is_only_a_name():
    named = menu(FILE.replace("menu item New,", "menu item A partial guide,")).replace('0: "Shop"', '0: "Service unavailable"')
    assert find(shown(named, menu(EDIT)), "a partial guide", None, "").number == 21


@pytest.mark.parametrize("item, submenu", (("菜单项", "菜单"), ("選單項目", "選單")))
def test_an_app_in_chinese_names_its_items_in_chinese(item, submenu):
    chinese = [menu(body.replace("menu item", item).replace(" menu", f" {submenu}")) for body in (FILE, EDIT)]
    assert find(shown(*chinese), "notes.txt", None, "").name == "File > Open Recent > notes.txt"
    assert menus_code(told(window(*BAR).replace("menu bar item", "選單列項目")), "a", 0) is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("words, number, summary", (
    ("menu Export as PDF", 27, "Chose “File > Export as PDF…” in the menu."), ("菜单 导出为 PDF", 49, "已在菜单中选择“Edit > 导出为 PDF…”。"),
    ("menu find and replace", 46, "Chose “Edit > Find > Find and Replace…” in the menu."),
))
async def test_the_item_is_chosen_without_a_model_or_a_question(words, number, summary):
    desktop = Menus()
    assert await said(words, desktop) == (summary, [], [])
    assert desktop.pressed == [number]
    assert f'computer.app("instance:A:1").element({number}).perform_action("AXPress")' in desktop.codes[-1]
    assert [code.count('computer.app("instance:A:1")') for code in desktop.codes if "INSTANT_MENUS" in code] == [1] * 4


@pytest.mark.asyncio
@pytest.mark.parametrize("words, question, number", (
    ("menu delete", "Choose “Edit > Delete”?", 42), ("menu close", "Choose “File > Close”?", 29), ("menu close all", "Choose “File > Close All”?", 30),
    ("menu leave", "Choose “Edit > Leave”?", 51),
))
@pytest.mark.parametrize("allow", (True, False))
async def test_a_command_that_can_lose_something_asks_with_its_menu(words, question, number, allow):
    desktop = Menus()
    summary, asked, model = await said(words, desktop, allow=allow)
    assert (asked, model, desktop.pressed) == ([question], [], [number] if allow else [])
    assert summary.startswith("Chose" if allow else "Skipped")


@pytest.mark.asyncio
@pytest.mark.parametrize("words, allow, question", (
    ("menu Export as PDF", None, []), ("menu zoom in", None, []), ("menu delete", False, ["Choose “Edit > Delete”?"]), ("menu hard reset", False, ["Choose “Edit > Hard Reset”?"]),
    ("menu spelling", False, ["Choose “Edit > Spelling”?"]),
))
async def test_every_command_that_is_not_known_to_be_harmless_is_put_to_the_model_as_a_click_is(monkeypatch, words, allow, question):
    judged = []

    async def judge(self: RecordingPlanner, text: str) -> str:
        judged.append(text)
        return "might"

    monkeypatch.setattr(RecordingPlanner, "judge", judge, raising=False)
    _, asked, model = await said(words, Menus(), allow=allow, confirm=False)
    assert (asked, model, bool(judged)) == (question, [], bool(question))


@pytest.mark.parametrize("label, asks", (
    ("menu item 閉じる, Shortcut: ⌘W", True), ("menu item Beenden, Shortcut: ⌘Q", True), ("menu item 清倒, Shortcut: ⇧⌘⌫", True), ("菜单项 关闭窗口", True), ("menu item (selected) Quit", True),
    ("menu item Revert to Saved", True), ("menu item 退出访达", True), ("menu item Closed captions", False), ("menu item Show Quit", True),
    ("menu item Copy, Shortcut: ⌘C", False), ("menu item Settings…, Shortcut: \"⌘,\"", False), ("menu item Q", False), ("menu item Web", False),
    *((f"menu item {name}", True) for name in (
        "Save and Close", "Force Quit", "Sign Out", "Log Off", "Disconnect", "Beenden", "Schließen", "Abmelden", "Delete", "Delete…", "Save & Exit", "Exit Full Screen Mode Now")),
    *((f"菜单项 {name}", True) for name in ("全部关闭", "强制退出", "断开连接", "结束任务", "删除")),
    *((f"選單項目 {name}", True) for name in ("關閉", "結束", "登出", "強制結束", "中斷連線", "重新啟動")),
    *((f"menu item {name}", False) for name in ("Exit Full Screen", "Close-Up", "Restart Playback", "退出全屏幕", "跳到结束", "還原", "還原, Shortcut: ⌘Z")),
    ("check menu item Delete mail after download", True), ("menu item Disclose", False), ("menu item Weg, Shortcut: Alt+F4", True), ("menu item Weg, Shortcut: Strg+W", True), ("menu item Neu, Shortcut: Strg+N", False), ("menu item Move All Old Messages and Delete Them", False),
))
def test_a_command_that_closes_is_known_by_its_words_or_its_shortcut(label, asks):
    assert can_lose(label) is asks


@pytest.mark.parametrize("name, known", (
    *((name, True) for name in ("New", "Open", "Save", "Copy", "Select All", "Find", "Zoom In", "Word Wrap", "新建", "拷贝", "全选", "放大", "儲存", "全選",
                                "Export as PDF…", "Settings...", "偏好设置…", '"Find, Replace…"', "(disabled) New", "Save, Shortcut: ⌘S")),
    *((name, False) for name in ("Restore", "Revert", "Hard Reset", "Clear History", "Close", "抹掉", "格式化", "Place Bet", "Redeem Gift Card", "Permanently Wipe Disk",
                                 "Move All Old Messages and Delete Them", "Paste", "Send", "New Order", "Save… and Send", "")),
))
def test_only_a_name_on_the_list_or_one_that_opens_a_dialog_is_known_to_be_harmless(name, known):
    assert harmless(f"menu item {name}", f"File > {name}") is known


@pytest.mark.parametrize("path", ("File > Open Recent > A long file na…", "Scripts > Wipe everything…", "History > New", "文件 > 打开最近使用 > 很长的文件名…", "Macros > Send all…",
                                  "指令碼 > 全部…", "Ablage > Zuletzt benutzt > Ein langer Name…"))
def test_what_a_menu_lists_is_not_known_to_be_harmless(path):
    assert not harmless(f"menu item {path.rpartition(' > ')[2]}", path)
    assert harmless("menu item Clear…", "View > Clear…")


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("menu twin", "menu exprt", "menu find", "menu open recent", "菜单 没有"))
async def test_none_or_several_go_to_the_agent_once(words):
    desktop = Menus()
    summary, asked, model = await said(words, desktop)
    assert (summary, asked, desktop.pressed) == ("Planner handled it.", [], []) and len(model) == 1 and words in model[0]


@pytest.mark.asyncio
async def test_an_app_without_a_menu_bar_is_for_the_agent():
    desktop = Menus(bar=())
    assert (await said("menu Save", desktop))[0] == "Planner handled it."
    assert not any("menu_path" in code for code in desktop.codes)


@pytest.mark.asyncio
@pytest.mark.parametrize("words, summary", (
    ("menu undo", "“Edit > Undo” is greyed out in the menu now. Nothing was chosen."), ("菜单 undo", "菜单中的“Edit > Undo”现在不可用，没有选择任何菜单项。"),
))
async def test_a_command_that_is_greyed_out_is_said_to_be(words, summary):
    desktop = Menus()
    assert await said(words, desktop) == (summary, [], []) and desktop.pressed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ("dry", "guide"))
async def test_only_act_mode_chooses(mode):
    desktop = Menus()
    summary, asked, model = await said("menu Export as PDF", desktop, mode=mode)
    assert desktop.pressed == [] and asked == model == [] and "Choose “File > Export as PDF…”" in summary


@pytest.mark.asyncio
@pytest.mark.parametrize("later", (
    (FILE, EDIT.replace("42 menu item Delete", "42 menu item (disabled) Delete")), (FILE, EDIT.replace("Delete", "Delete All")),
    (FILE, EDIT.replace("47 menu item Twin", "47 menu item Delete")), (FILE + "\nMenu discovery partial: slow", EDIT),
    (FILE, EDIT.replace("42 menu item", "52 menu item")),
))
async def test_an_item_that_changed_while_the_question_was_open_is_not_chosen(later):
    desktop = Menus(then={4: later})
    summary, _, _ = await said("menu delete", desktop, allow=True)
    assert desktop.pressed == [] and summary == "Not run: “Edit > Delete” changed before it was pressed."
