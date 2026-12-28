"""No other command takes the words of a menu command, and a menu command takes none of theirs."""

import pytest
from tests.numbered_window import Bar
from tests.numbered_window import Window as Page
from tests.test_full_screen import BROWSER, EITHER, FRONT, IN_FULL, Window, said
from tests.test_instant import RecordingPlanner
from tests.test_menu_by_name import BAR, EDIT, FILE, Menus, _on_a_mac  # noqa: F401
from tests.test_press_by_name import Shop
from tests.test_press_by_name import said as said_in_normal_mode

from openskydive_bridge import commands
from openskydive_bridge.commands.numbers import clicked
from openskydive_bridge.instant import hides_numbers, match, media_request, video_request
from openskydive_bridge.numbers_agent import asked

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


NUMBER_WORDS = ("show numbers", "显示数字", "hide numbers", "隐藏数字", "click 14", "点击14", "double-click 14", "右击14")
OTHER_WORDS = (
    "menu Show Numbers", "菜单 显示数字", "menu 14", "菜单 14", "menu Click 14", "menu Double-click 14", "where is 14?", "where is Show Numbers?", "14在哪里？",
    "full screen", "全屏", "exit full screen", "退出全屏", "skip the ad", "跳过广告", "skip 14 seconds", "go to 2:30", "快进14秒", "start over",
    "click save", "点击保存", "tick rush", "next tab", "pause the music",
)



class Numbered(Menus, Page):
    """A page of one row, whose app has menus too."""

    def __init__(self, *lines: str) -> None:
        Page.__init__(self, *lines, boxes={number: (100 * number, 120, 80, 24) for number in range(4, 4 + len(lines))}, app="Shop")
        self._bodies, self._bar, self._later = (FILE, VIEW), BAR, {}


@pytest.mark.asyncio
async def test_no_other_command_is_taken_for_a_number():
    bar = Bar(Numbered("4 button Save"))
    await bar.says("show numbers")
    assert [words for words in OTHER_WORDS if asked(words, bar.session._numbers) or hides_numbers(words) or clicked(words)] == []
    await bar.session.close()


@pytest.mark.parametrize("words", NUMBER_WORDS)
def test_the_words_for_numbers_belong_to_no_menu_no_player_and_no_video(words):
    fits = [command.action for command in commands.AIMED.values() if command.heard(words)]
    assert fits == (["press"] if words in ("click 14", "点击14") else [])  # without numbers, a control named 14
    assert video_request(words, None) is None and media_request(words, None) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("words, pressed, says", (
    ("menu Zoom In", 53, "Chose “Edit > Zoom In” in the menu."), ("skip the ad", 4, "Pressed “Skip Ad”."), ("full screen", 5, "Pressed “Full screen (f)”."),
    ("click 3", 6, "Pressed “Pause (k)”."), ("点击1", 4, "已按下“Skip Ad”。"),
))
async def test_while_numbers_show_each_command_does_its_own(words, pressed, says):
    desktop = Numbered("4 button Skip Ad", "5 button Full screen (f)", "6 button Pause (k)")
    bar = Bar(desktop, front=lambda: BROWSER)
    await bar.says("show numbers")
    assert list(bar.shows) == [1, 2, 3]
    assert (await bar.says(words), desktop.pressed, bar.planner.queries, bar.shows) == (says, [pressed], [], {})
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("name, judged", (("New", 1), ("Save", 1), ("Zoom In", 1), ("Open…", 1), ("Skip Ad", 1), ("Full screen (f)", 1), ("", 0)))
async def test_a_press_by_number_is_judged_also_where_a_menu_or_a_player_is_not(name, judged):
    """Without a name the person is asked in any case, and the model only tells whether to ask."""
    questions = []

    async def judge(text: str) -> str:
        questions.append(text)
        return '{"step": "deletes_for_good", "charged": "", "payee": ""}'

    desktop = Numbered(f"4 button {name}".strip(), "5 button Pause (k)")
    bar = Bar(desktop, front=lambda: BROWSER, confirm=False, judge=judge)
    await bar.says("show numbers")
    await bar.says("click 1", allow=False)
    assert ["next step" in question for question in questions] == [True] * judged and desktop.pressed == []
    await bar.session.close()
