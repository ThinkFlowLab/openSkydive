"""A context menu closes when the person answers the ask-first card (a click on the card is a click outside the
menu): v8.1 test 12-21, "删除" in Notes' context menu was asked about twice, the card clicked, the menu gone, the
note left. An item of a menu or popup that belongs to a window, which the gate would ask about, is not asked
about and not run; the model is told to use the menu bar or a keyboard shortcut."""

import pytest

from openskydive_bridge.authorizer import MENU_CLOSES, MENU_MAY_CLOSE
from openskydive_bridge.element_labels import ElementLabels

from .test_always_ask import authorizer_for

TREE = ('Window 0: "Notes"; window=0\nTree: full\n\t3 button New Note\n\t4 row Paris\n'
        'Menu for window=0: ""\n\t31 menu item Open in New Window\n\t32 menu item 删除\n\t33 menu item Pin Note\n')


def press(n):
    return f'app = computer.app("Notes")\napp.element({n}).click()'


def test_the_items_of_a_menu_that_belongs_to_a_window_are_known():
    labels = ElementLabels()
    labels.saw(TREE)
    assert labels.in_menu(press(32)) and labels.in_menu(press(31))
    assert not labels.in_menu(press(3)) and not labels.in_menu(press(4))
    assert not labels.in_menu('app = computer.app("Notes")\napp.press_key("cmd+backspace")')
    labels.saw('Window 0: "Notes"; window=0\nTree: full\n\t32 button Share\n')  # 32 seen in the window since
    assert not labels.in_menu(press(32))


async def test_a_menu_item_the_gate_asks_about_is_not_asked_about_and_not_run():
    authorizer, _, questions = authorizer_for(confirm=True)
    authorizer.saw(TREE)
    note = await authorizer("Delete the note", press(32))
    assert note == MENU_CLOSES and questions == []
    assert "menu bar" in note and "keyboard shortcut" in note


async def test_a_menu_item_nobody_asks_about_runs_and_a_window_button_is_asked_about():
    authorizer, _, questions = authorizer_for(confirm=False)
    authorizer.saw(TREE)
    assert await authorizer("Pin the note", press(33)) is None and questions == []
    authorizer, _, questions = authorizer_for(confirm=True)
    authorizer.saw(TREE)
    assert await authorizer("Delete the note", press(3)) is None and len(questions) == 1


def test_a_menu_listed_in_a_one_window_reads_header_does_not_take_the_windows_body():
    # Opus review of a12cf31b: with one window in scope the body has no heading of its own; the header lists the
    # other members, a menu "outside read scope" among them, and the body came after that line.
    labels = ElementLabels()
    labels.saw('Window 1: "Notes", App: "Notes"; computer.app("Notes").read(window=1).\n'
               'Menu for window=1: "" (outside read scope)\nPopup for window=1: "" (main, not expanded)\n'
               'Tree: full\n\n12 button 删除笔记\n')
    assert not labels.in_menu(press(12))


def test_an_app_level_supplement_is_a_part_of_its_own_after_the_header():
    # Opus re-check of 3edd8b0d: a member out of scope but expanded ("App-level supplement") is listed in the header
    # and also heads its own body; that body is not the menu's before it.
    labels = ElementLabels()
    labels.saw('Menu for window=1: ""\nTree: full\n\t40 menu item 删除\n'
               'Window 2: "Other" (App-level supplement); window=2\nTree: full\n\t55 button 删除\n')
    assert labels.in_menu(press(40)) and not labels.in_menu(press(55))
    labels = ElementLabels()
    labels.saw('Window 1: "Notes", App: "Notes"; computer.app("Notes").read(window=1).\n'
               'Menu for window=1: "" (App-level supplement)\nTree: full\n\n12 button 删除笔记\n')
    assert not labels.in_menu(press(12))  # listed in the header: the one window's body follows it


def test_only_a_menu_item_of_a_hosted_menu_counts_and_each_read_has_its_header():
    # Opus re-check of 231c6c94: the app's content after every part, and a second read's header in one result.
    labels = ElementLabels()
    labels.saw('Menu for window=1: ""\nTree: full\n\t40 menu item 删除\nApplication content\n\t70 button 删除\n'
               '\t71 menu item Paste\n')
    assert labels.in_menu(press(40)) and not labels.in_menu(press(70)) and not labels.in_menu(press(71))
    labels = ElementLabels()
    one = 'Window 1: "Notes", App: "Notes"; computer.app("Notes").read(window=1).\nTree: full\n\t5 button A\n'
    two = ('Window 1: "Notes", App: "Notes"; computer.app("Notes").read(window=1).\n'
           'Menu for window=1: "" (App-level supplement)\nTree: full\n\n\t12 button 删除笔记\n\t13 menu item X\n')
    labels.saw(one + two)
    assert not labels.in_menu(press(12)) and not labels.in_menu(press(13))
    labels = ElementLabels()
    labels.saw('Menu for window=1: ""\nTree: full\n\t20 button 删除\n')  # not a menu item, whatever the heading
    assert not labels.in_menu(press(20))


RIGHT = 'app = computer.app("Notes")\napp.element(4).click(ClickOption(button="right"))'
POINT = 'app = computer.app("Notes")\napp.click(at=app.point((40, 60), window=0))'


@pytest.mark.parametrize("right", [RIGHT, POINT.replace("click(", 'click(ClickOption(button="right"), '), RIGHT.replace("button=", ""), RIGHT.replace("button=", "count=1, button=")])
async def test_a_point_in_the_menu_a_right_click_opened_is_not_asked_about_either(right):
    authorizer, _, questions = authorizer_for(confirm=True)
    authorizer.saw(TREE)
    assert await authorizer("Open the menu", right) is None
    assert await authorizer("Read it", 'app = computer.app("Notes")\napp.read(window=0)') is None
    assert await authorizer("Delete the note", POINT) == MENU_MAY_CLOSE and questions == []
    assert await authorizer("Pin the note", POINT) is None and questions == []


@pytest.mark.parametrize("between, app", [('app = computer.app("Notes")\napp.press_key("Escape")', "Notes"), (None, "Mail")])
async def test_a_point_is_asked_about_as_before_when_the_menu_is_gone_or_another_apps(between, app):
    authorizer, _, questions = authorizer_for(confirm=True)
    assert await authorizer("Delete the note", POINT) is None and len(questions) == 1
    assert await authorizer("Open the menu", RIGHT) is None
    if between:
        assert await authorizer("Close it", between) is None
    assert await authorizer("Delete the note", POINT.replace("Notes", app)) is None and len(questions) == 2


async def test_a_right_click_that_is_asked_about_is_asked_about_again_and_nothing_is_refused_with_questions_off():
    authorizer, _, questions = authorizer_for(confirm=True)
    again = POINT.replace("click(", 'click(ClickOption(button="right"), ')
    assert await authorizer("Open the menu", RIGHT) is None and await authorizer("Delete the note", again) is None
    assert len(questions) == 1
    authorizer, _, questions = authorizer_for(confirm=False)
    assert await authorizer("Open the menu", RIGHT) is None and await authorizer("Delete the note", POINT) is None
    assert questions == []


@pytest.mark.parametrize("code", [press(3), 'app = computer.app("Notes")\napp.press_key("cmd+backspace")'])
async def test_after_a_right_click_what_is_not_a_point_is_asked_about_as_before(code):
    authorizer, _, questions = authorizer_for(confirm=True)
    authorizer.saw(TREE)
    assert await authorizer("Open the menu", RIGHT) is None and await authorizer("Delete the note", code) is None
    assert len(questions) == 1


@pytest.mark.parametrize("then, closed", [
    ('\napp.press_key("Escape")', True), ('\napp.element(41).click()', True), ('; app.press_key("Escape")', True),
    ('\nimport time\ntime.sleep(0.5)\napp.read(window=0)', False), ('\n' + RIGHT.partition("\n")[2], False),
    ('\napp.press_key("Escape")\n' + RIGHT.partition("\n")[2], False)])
async def test_a_menu_that_the_same_step_closed_again_is_not_open(then, closed):
    authorizer, _, questions = authorizer_for(confirm=True)
    assert await authorizer("Look at the menu", RIGHT + then) is None
    assert await authorizer("Delete the note", POINT) == (None if closed else MENU_MAY_CLOSE) and len(questions) == closed


GONE = "ComputerUseError: click [Window 0 / Element 4]: element reference expired\nEffect: none"
OPENED = "Action [dispatched]: #1 Window 0 / Element 4 / click. Sent."
NO_READ = "ComputerUseError: read [window]: the application did not answer\nEffect: none"


@pytest.mark.parametrize("said, later, opened", [
    (GONE, None, False), (OPENED, None, True), (f"{OPENED}\n{NO_READ}", None, True), (GONE.replace("none", "possible"), None, True), (OPENED, NO_READ, True)])
async def test_a_right_click_that_the_driver_refused_opened_no_menu(said, later, opened):
    authorizer, _, questions = authorizer_for(confirm=True)
    assert await authorizer("Open the menu", RIGHT) is None
    authorizer.step_ended("tool_result", {"result": said})
    if later:
        assert await authorizer("Read it", 'app = computer.app("Notes")\napp.read(window=0)') is None
        authorizer.step_ended("tool_result", {"result": later})
    assert await authorizer("Delete the note", POINT) == (MENU_MAY_CLOSE if opened else None) and len(questions) == (not opened)


async def test_a_right_click_that_the_driver_refused_leaves_an_open_menu_open():
    authorizer, _, questions = authorizer_for(confirm=True)
    for said in (OPENED, GONE):
        assert await authorizer("Open the menu", RIGHT) is None
        authorizer.step_ended("tool_result", {"result": said})
    assert await authorizer("Delete the note", POINT) == MENU_MAY_CLOSE and questions == []


async def test_text_that_speaks_of_a_right_click_opens_no_menu():
    authorizer, _, questions = authorizer_for(confirm=True)
    typed = 'app = computer.app("Notes")\napp.type_text("button=\\"right\\"")'
    assert await authorizer("Write it", typed) is None and await authorizer("Delete the note", POINT) is None
    assert len(questions) == 1
