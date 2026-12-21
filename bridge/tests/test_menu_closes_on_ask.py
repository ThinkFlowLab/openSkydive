"""A context menu closes when the person answers the ask-first card (a click on the card is a click outside the
menu): v8.1 test 12-21, "删除" in Notes' context menu was asked about twice, the card clicked, the menu gone, the
note left. An item of a menu or popup that belongs to a window, which the gate would ask about, is not asked
about and not run; the model is told to use the menu bar or a keyboard shortcut."""

from openskydive_bridge.authorizer import MENU_CLOSES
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
