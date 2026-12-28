"""No other command takes the words of a menu command, and a menu command takes none of theirs."""

import pytest
from tests.test_full_screen import BROWSER, EITHER, FRONT, IN_FULL, Window, said
from tests.test_instant import RecordingPlanner
from tests.test_menu_by_name import EDIT, FILE, Menus, _on_a_mac  # noqa: F401
from tests.test_press_by_name import Shop
from tests.test_press_by_name import said as said_in_normal_mode

from openskydive_bridge import commands
from openskydive_bridge.instant import match

VIEW = f"""{EDIT}
	60 menu item Enter Full Screen
	61 menu item 进入全屏幕
	62 menu item Exit Full Screen
	63 menu item Skip Ad
	64 menu item Minimize
	65 menu item Next Tab"""


@pytest.mark.asyncio
@pytest.mark.parametrize("words, number", (
    ("menu Enter Full Screen", 60), ("菜单 进入全屏幕", 61), ("menu Exit Full Screen", 62), ("menu Minimize", 64), ("menu Zoom In", 53),
))
async def test_a_menu_command_is_left_to_the_menu(words, number):
    desktop, window = Menus(FILE, VIEW), Window(can=("fullScreen", "leaveFullScreen", "minimizeWindow"))
    summary, model = await said(words, desktop, window.resolve)
    assert (desktop.pressed, window.looked, window.done, model) == ([number], [], [], []) and "Edit > " in summary


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("exit full screen", "full screen", "退出全屏", "全屏"))
async def test_full_screen_without_the_word_menu_never_reads_a_menu(words):
    leaves = words in EITHER["leaveFullScreen"]
    for front in (FRONT, BROWSER):
        desktop, window = Menus(FILE, VIEW), Window()
        _, model = await said(words, desktop, window.resolve, front=front)
        to_the_model = leaves and front == BROWSER  # a page without a player's button
        assert window.done == ([] if to_the_model else ["leaveFullScreen" if leaves else "fullScreen"]) and len(model) == to_the_model
        assert desktop.pressed == [] and not any("INSTANT_MENUS" in code for code in desktop.codes)


@pytest.mark.asyncio
@pytest.mark.parametrize("words, judged", (("exit full screen", False), ("click pause (k)", True)))
async def test_a_players_button_that_openskydive_knows_is_not_put_to_the_model(monkeypatch, words, judged):
    questions = []

    async def judge(self: RecordingPlanner, text: str) -> str:
        questions.append(text)
        return "never"

    monkeypatch.setattr(RecordingPlanner, "judge", judge, raising=False)
    desktop = Shop(*IN_FULL)
    _, asked, model = await said_in_normal_mode(words, desktop, front=lambda: BROWSER, confirm=False)
    assert (len(desktop.pressed), asked, model, bool(questions)) == (1, [], [], judged)


@pytest.mark.parametrize("words", (
    *(words for kind in EITHER.values() for words in kind), "skip the ad", "跳过广告", "next tab", "zoom in", "new tab", "click save", "点击保存", "tick rush", "copy that", "scroll down",
))
def test_the_words_of_other_commands_stay_theirs(words):
    intent = match(words)
    assert intent is not None and not intent.action.startswith("menu")


@pytest.mark.parametrize("words", ("menu Next Tab", "menu Skip Ad", "菜单 全屏", "菜单 新建标签页", "menu Click Save"))
def test_words_that_start_with_menu_fit_only_the_menu(words):
    assert [command.action for command in commands.AIMED.values() if command.heard(words.casefold())] == ["menu"]
    assert match(words).action == "menu"


@pytest.mark.asyncio
@pytest.mark.parametrize("words, place", (
    ("where is Enter Full Screen?", "Menu: Edit > Enter Full Screen"), ("进入全屏幕在哪里？", "菜单：Edit > 进入全屏幕"), ("where is Minimize?", "Menu: Edit > Minimize"),
    ("where is Exit Full Screen in the menu?", "Menu: Edit > Exit Full Screen"),
))
async def test_a_question_where_a_command_is_changes_nothing(words, place):
    desktop, window = Menus(FILE, VIEW), Window(can=("fullScreen", "leaveFullScreen", "minimizeWindow"))
    assert await said(words, desktop, window.resolve) == (place, [])
    assert (desktop.pressed, window.looked, window.done) == ([], [], [])
