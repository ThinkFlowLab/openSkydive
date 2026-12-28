"""Asking where a command is: the answer is its place in the menus, and nothing is chosen."""

import json

import pytest
from tests.test_menu_by_name import BAR, EDIT, FILE, Menus, menu, told, window
from tests.test_press_by_name import HEAD, said

import openskydive_bridge.session as session_mod
from openskydive_bridge.instant import match
from openskydive_bridge.menus import FURTHER, find_place


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


@pytest.mark.parametrize("words, name", (
    ("where is Export?", "export"), ("Where's Export as PDF", "export as pdf"), ("where is the Export command", "export command"),
    ("where is Export in the menu?", "export"), ("where is “Export” in the menus?", "“export”"), ("导出在哪里？", "导出"), ("导出在哪儿", "导出"),
    ("“导出为 PDF”在哪个菜单里？", "“导出为 pdf”"),
))
def test_what_is_heard_as_a_question_for_the_menus(words, name):
    intent = match(words)
    assert intent is not None and (intent.action, intent.heard["name"]) == ("menu_path", name)
    assert bool(intent.command.kind(intent.heard)) == ("menu" in words or "菜单" in words)


@pytest.mark.parametrize("words", (
    "where is it?", "where is this", "它在哪里？", "where are my files?", "where is", "在哪里？", "export", "导出", "where is Export? and Save?", "where was Export?",
    "is Export in the menu?", "导出 in the menu",
))
def test_other_questions_are_for_the_model(words):
    assert (intent := match(words)) is None or intent.action != "menu_path"


# A further read shows elements again, under other words.
SEEN = f"{HEAD}\t4 button Delete\n\t5 text Spelling{FURTHER}\t4 menu item Undo\n{told(window(*BAR))}{FURTHER}{told(menu(FILE), menu(EDIT))}"


@pytest.mark.parametrize("name, place", (
    ("export as pdf", "File > Export as PDF…"), ("notes.txt", None), ("open recent", "File > Open Recent"), ("undo", "Edit > Undo"),
    ("twin", None), ("find", None), ("export", None), ("delete", None), ("spelling", None),
))
def test_the_place_of_the_only_thing_with_that_name(name, place):
    found = find_place(SEEN, name, None, name)
    assert (found and found.name) == place


@pytest.mark.parametrize("name, place", (("notes.txt", "File > Open Recent > notes.txt"), ("delete", "Edit > Delete"), ("twin", None)))
def test_a_question_that_says_the_menu_is_about_the_menu(name, place):
    found = find_place(SEEN, name, " in the menu", name)
    assert (found and found.name) == place


@pytest.mark.parametrize("menu_name", ("Share", "Open Recent", "History", "Bookmarks", "共享", "历史记录", "書籤"))
def test_what_a_menu_lists_is_not_a_place_for_a_plain_question(menu_name):
    seen = SEEN.replace(json.dumps("Open Recent")[1:-1], json.dumps(menu_name)[1:-1])
    assert find_place(seen, "notes.txt", None, "") is None and find_place(seen, menu_name, None, "").name == f"File > {menu_name}"


def test_a_command_in_a_submenu_that_the_window_shows_too_is_not_a_place():
    assert find_place(SEEN, "find and replace", None, "").name == "Edit > Find > Find and Replace…"
    assert find_place(SEEN.replace("5 text Spelling", "5 text Find and Replace"), "find and replace", None, "") is None


def test_the_name_of_another_window_is_not_a_place():
    assert find_place(SEEN + 'Window 2: "Undo" (outside read scope); window=2\n', "undo", None, "") is None


def test_a_window_that_cannot_be_read_may_have_the_name_too():
    assert find_place(SEEN.removeprefix(SEEN.partition(FURTHER)[0]), "undo", None, "") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ("act", "dry", "guide"))
@pytest.mark.parametrize("words, answer", (("where is Export as PDF?", "Menu: File > Export as PDF…"), ("undo在哪里？", "菜单：Edit > Undo"), ("where is notes.txt in the menu?", "Menu: File > Open Recent > notes.txt")))
async def test_the_answer_is_the_place_in_every_mode(mode, words, answer):
    desktop = Menus()
    assert await said(words, desktop, mode=mode, confirm_all=True) == (answer, [], [])
    assert desktop.pressed == [] and not any("perform_action" in code or ".click(" in code for code in desktop.codes)


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("where is Paris?", "where is Twin?", "where is notes.txt?", "火车站在哪里？"))
async def test_what_is_not_one_command_goes_to_the_agent_once(words):
    desktop = Menus()
    summary, asked, model = await said(words, desktop)
    assert (summary, asked, desktop.pressed) == ("Planner handled it.", [], []) and len(model) == 1 and words in model[0]


def test_right_after_the_models_turn_only_the_question_can_mean_its_answer():
    assert match("where is Export?").command.may_mean_the_answer and not match("menu Export").command.may_mean_the_answer
