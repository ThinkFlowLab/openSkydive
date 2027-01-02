"""Safe mode does not choose at a point, by a key, or by an element that was not read, in a menu that Windows draws: the item is clicked
by its number, and the question is asked there.

The text that the driver gave of the menu is as on Windows 11 (01-01), cut to the menu. Nothing here goes by its words."""

import asyncio

import pytest

from openskydive_bridge import authorizer as module
from openskydive_bridge.chords import may_open_menu, windows_key
from openskydive_bridge.classic_menu import MENU_MAY_OPEN, MENU_NOT_READ, MENU_OPEN, MENU_WINDOW
from openskydive_bridge.driver import Worker, run_step
from openskydive_bridge.runs_commands_windows import Process, System, Window, WindowsApps

from .test_always_ask import agreement, authorizer_for
from .test_runs_commands_windows import DESKTOP, EXPLORER, NOTE, NOTEPAD, Fake

PAINT = Process(77, 10, "mspaint.exe")
PICTURE = Window(770, 77, "MSPaintApp", "a.png - Paint")
FOLDER = Window(120, EXPLORER.pid, "CabinetWClass", "Documents - File Explorer")
MENU = Window(130, EXPLORER.pid, "#32768")
NOTE_MENU = Window(230, NOTE.pid, "#32768")
# What Windows 11 draws in place of it: a window of the app's own, as any other.
NEW_MENU = Window(140, EXPLORER.pid, "Microsoft.UI.Content.PopupWindowSiteBridge", "PopupHost")

SEEN = ('App: "explorer".\nWindow 0: "Documents - File Explorer"; window=0\nTree: diff\n\t39 list item (selected) report.txt\n'
        'Menu source 1: "" (modal unknown); window=1\nAX: collected; Image: collected.\nFull tree for this scope:\n'
        '156 menu (focusable) Context\n\t168 menu item Cut, Shortcut: t\n\t{delete}\n\t175 menu item Properties, Shortcut: r\n')
IN_ENGLISH, IN_CHINESE = SEEN.format(delete="172 menu item Delete, Shortcut: d"), SEEN.format(delete="172 menu item 删除(D), Shortcut: d")
APP = 'app = computer.app("explorer")\n'
DELETE = APP + "app.element(172).click()"
POINT = APP + "app.click(at=(100, 330), window=1)"


class Reader(WindowsApps):
    """Stands for Windows: ``shown`` is what it has open at each look."""

    def __init__(self, folder, shown, fails=False):
        self.shown, self.fails, self.looks = shown, fails, 0
        self.fake = Fake(folder, [EXPLORER, NOTEPAD, PAINT], shown, FOLDER, about={
            "explorer.exe": ("Windows Explorer",), "Notepad.exe": ("记事本",), "mspaint.exe": ("Paint",)})
        super().__init__(self.fake, [])

    def open_menus(self):
        self.looks += 1
        if self.fails:
            raise OSError("access denied")
        return super().open_menus()


@pytest.fixture
def safe(tmp_path):
    def made(*menus, confirm=True, **more):
        reader = Reader(tmp_path, [DESKTOP, FOLDER, NOTE, PICTURE, *menus], **more)
        authorize, arbiter, questions = authorizer_for(confirm=confirm, runs_commands=reader)
        authorize.saw(IN_ENGLISH)
        authorize.reader, authorize.arbiter = reader, arbiter
        return authorize, questions
    return made


AT_A_POINT = {
    "a click": POINT,
    "a click at a retained point": APP + "app.click(at=app.point((100, 330), window=1))",
    "a double click": APP + "app.click(ClickOption(count=2), at=(100, 330), window=1)",
    "a right click, which chooses too": APP + 'app.click(ClickOption(button="right"), at=(100, 330), window=1)',
    "the window's real mouse messages": APP + "app.click(at=(100, 330), window=1, force_pointer=True)",
    "the shared mouse at the app's point": APP + "computer.click(target=app.point((100, 330), window=1))",
    "the shared mouse at a place on the screen": "computer.click(at=(352, 484))",
    "a drag that ends on it": APP + "app.drag((20, 20), (100, 330), window=1)",
    "a drag from an element": APP + "app.drag(app.element(39), (100, 330))",
    "a held drag": APP + "app.begin_drag((100, 330), window=1).release()",
    "the shared mouse, held": "computer.begin_drag((352, 484))",
    "a function": APP + "def press(x, y):\n    app.click(at=(x, y), window=1)\npress(100, 330)",
    "a loop": APP + "for y in (330, 340):\n    app.click(at=(100, y), window=1)",
    "the place of an element": APP + "app.click(at=app.element(172).target)",
    "an element or the app": APP + "one = app.element(172) if app else app\none.click()",
    "after an item by number": APP + "app.element(168).click()\napp.click(at=(100, 330), window=1)",
    "by the app's file": 'computer.app("explorer.exe").click(at=(100, 330), window=1)',
    "by its window's title": 'computer.app("Documents - File Explorer").click(at=(100, 330), window=0)',
    "an app that is not known": 'computer.app("Something").click(at=(100, 330))',
}


@pytest.mark.parametrize("title", ["Go on", "Delete the file"])
@pytest.mark.parametrize("code", AT_A_POINT.values(), ids=AT_A_POINT)
async def test_safe_mode_does_not_press_at_a_point_while_a_menu_is_open(safe, code, title):
    authorize, questions = safe(MENU)
    assert (await authorize(title, code)).startswith(MENU_OPEN)
    assert questions == []


@pytest.mark.parametrize("code", AT_A_POINT.values(), ids=AT_A_POINT)
async def test_normal_mode_is_as_before(safe, monkeypatch, code):
    authorize, questions = safe(MENU, confirm=False)
    assert await as_without_this(safe, monkeypatch, code, MENU, confirm=False) == (await authorize("Go on", code), questions)
    assert authorize.reader.looks == 0


async def as_without_this(safe, monkeypatch, code, *menus, **more):
    """What the same step gives where no menu is looked for."""
    with monkeypatch.context() as patch:
        patch.setattr(module.Authorizer, "_on_a_menu", lambda *_: asyncio.sleep(0))
        authorize, questions = safe(*menus, **more)
        return await authorize("Go on", code), questions


@pytest.mark.parametrize("menus", [(), (NEW_MENU,)], ids=["no menu", "the new kind of menu"])
@pytest.mark.parametrize("code", AT_A_POINT.values(), ids=AT_A_POINT)
async def test_a_point_is_as_before_with_no_such_menu(safe, monkeypatch, menus, code):
    authorize, questions = safe(*menus)
    assert await as_without_this(safe, monkeypatch, code, *menus) == (await authorize("Go on", code), questions)


@pytest.mark.parametrize("code", ['computer.app("记事本").click(at=(10, 10))', 'computer.app("Paint").drag((1, 1), (9, 9))',
                                  'computer.app("mspaint.exe").click(ClickOption(count=2), at=(1, 1))'])
async def test_a_menu_of_another_app_holds_nothing_back(safe, code):
    authorize, questions = safe(MENU)
    assert await authorize("Go on", code) is None and questions == []


@pytest.mark.parametrize("code", [APP + "app.read(window=1)", APP + 'app.press_key("Escape")', APP + 'app.scroll("down", at=(5, 5))',
                                  APP + "app.element(175).click()", APP + "computer.click(target=app.element(175))"])
async def test_what_presses_at_no_point_goes_on(safe, code):
    authorize, _ = safe(MENU)
    assert await authorize("Go on", code) is None


async def test_the_step_after_the_menu_is_gone_runs(safe):
    authorize, questions = safe(MENU)
    assert (await authorize("Go on", POINT)).startswith(MENU_OPEN)
    authorize.reader.shown.remove(MENU)
    assert await authorize("Go on", POINT) is None and questions == []


async def test_a_menu_that_opens_while_a_question_waits_is_seen(safe):
    authorize, questions = safe()
    ask = authorize._ask  # noqa: SLF001

    async def slowly(*args):
        authorize.reader.shown.append(MENU)
        return await ask(*args)

    authorize._ask = slowly  # noqa: SLF001
    assert (await authorize("Delete the file", POINT)).startswith(MENU_OPEN)
    assert len(questions) == 1


# --- whether one is open cannot be told ---

async def test_where_windows_does_not_tell_a_point_is_not_pressed_and_an_element_is(safe):
    authorize, questions = safe(fails=True)
    assert (await authorize("Go on", POINT)).startswith(MENU_NOT_READ) and questions == []
    assert await authorize("Go on", APP + "app.element(39).click()") is None
    authorize, questions = safe(fails=True, confirm=False)
    assert await authorize("Go on", POINT) is None and questions == []


async def test_a_system_without_such_menus_is_as_before():
    authorize, _, questions = authorizer_for(confirm=True)
    assert await authorize("Go on", POINT) is None and questions == []


# --- the same call opens the menu ---

OPENS = {
    "a right click": 'app.element(39).click(ClickOption(button="right"))',
    "one at a point": 'app.click(ClickOption(button="right"), at=(20, 20))',
    "an option kept from an earlier call": "app.element(39).click(option)",
    "an option with a name": 'right = ClickOption(button="right")\napp.element(39).click(right)',
    "open_menu": "app.element(39).open_menu()",
    "a key": 'app.press_key("shift+F10")',
    "the menu bar": 'app.press_key("alt+f")',
}


@pytest.mark.parametrize("opens", OPENS.values(), ids=OPENS)
async def test_a_call_that_opens_a_menu_and_then_presses_at_a_point_is_not_run(safe, opens):
    code = f"{APP}{opens}\napp.click(at=(100, 330))"
    authorize, questions = safe()
    assert (await authorize("Go on", code)).startswith(MENU_MAY_OPEN) and questions == []
    authorize, _ = safe()
    assert await authorize("Go on", APP + opens) is None  # alone it runs
    if "press_key" not in opens:
        authorize, questions = safe(confirm=False)
        assert await authorize("Go on", code) is None and questions == []


@pytest.mark.parametrize("code", [
    APP + "app.click(at=(1, 1))\napp.click(at=(2, 2))", APP + "app.click(ClickOption(count=2), at=(1, 1))\napp.click(at=(2, 2))",
    APP + 'app.click(at=(2, 2))\napp.element(39).click(ClickOption(button="right"))',
    APP + 'app.press_key("ctrl+a")\napp.click(at=(2, 2))'])
async def test_other_calls_with_points_run(safe, code):
    authorize, questions = safe()
    assert await authorize("Go on", code) is None and questions == []


# --- an item chosen by a key ---

NOTE_APP = 'app = computer.app("记事本")\n'
CHOOSES = {
    "its letter": 'app.press_key("d")', "its letter with Shift": 'app.press_key("shift+d")',
    "its letter with Alt": 'app.press_key("alt+d")',
    "a digit": 'app.press_key("1")', "a digit of the number pad": 'app.press_key("numpad1")', "a sign": 'app.press_key("+")',
    "Enter": 'app.press_key("Enter")', "Return": 'app.press_key("Return")', 
    "Space": 'app.press_key("space")', "another name of it": 'app.press_key("spacebar")', "a letter as AltGr": 'app.press_key("ctrl+alt+d")',
    "a letter typed": 'app.type_text("d")', "a text typed": 'app.type_text("Lunch")',
    "on an element": 'app.element(39).press_key("Enter")', "typed into an element": 'app.element(39).type_text("d")',
    "after the arrows": 'app.press_key("Down")\napp.press_key("Enter")',
    "a loop": 'for turn in (1, 2):\n    app.press_key("Enter")',
    "a text that is not written": 'app.type_text(chr(100))',
}
# Safe mode asks about these whatever is open.
ASKED = {"a key that is not written": 'app.press_key(chr(100))', "keys of a loop": 'for key in ("Down", "Enter"):\n    app.press_key(key)',
         "a shortcut that sends": 'app.press_key("ctrl+Enter")', "Delete": 'app.press_key("Delete")'}
CHOOSES_NOT = {key: f'app.press_key("{key}")' for key in (
    "Escape", "esc", "Up", "Down", "Left", "ArrowRight", "Tab", "shift+Tab", "Home", "Page_Down", "F5", "ctrl+c", "shift")} | {
    "a text pasted": 'app.paste("d")', "nothing typed": 'app.type_text("")', "scrolling": 'app.scroll("down")'}


@pytest.mark.parametrize("code", CHOOSES.values(), ids=CHOOSES)
async def test_safe_mode_does_not_choose_by_a_key_while_a_menu_is_open(safe, code):
    authorize, questions = safe(NOTE_MENU)
    assert (await authorize("Go on", NOTE_APP + code)).startswith(MENU_OPEN) and questions == []


@pytest.mark.parametrize("menu", [NOTE_MENU, None], ids=["menu", "no menu"])
@pytest.mark.parametrize("code", (CHOOSES | CHOOSES_NOT).values(), ids=CHOOSES | CHOOSES_NOT)
async def test_normal_mode_is_as_before_with_keys(safe, monkeypatch, code, menu):
    menus = [menu] if menu else []
    authorize, questions = safe(*menus, confirm=False)
    before = await as_without_this(safe, monkeypatch, NOTE_APP + code, *menus, confirm=False)
    assert before == (await authorize("Go on", NOTE_APP + code), questions)
    assert authorize.reader.looks == 0


@pytest.mark.parametrize("menus", [(), (MENU,), (NEW_MENU,)], ids=["no menu", "a menu of another app", "the new kind of menu"])
@pytest.mark.parametrize("code", CHOOSES.values(), ids=CHOOSES)
async def test_a_key_is_as_before_with_no_such_menu(safe, monkeypatch, menus, code):
    authorize, questions = safe(*menus)
    assert await as_without_this(safe, monkeypatch, NOTE_APP + code, *menus) == (await authorize("Go on", NOTE_APP + code), questions)


@pytest.mark.parametrize("code", CHOOSES_NOT.values(), ids=CHOOSES_NOT)
async def test_a_key_that_chooses_nothing_is_as_before(safe, monkeypatch, code):
    authorize, questions = safe(NOTE_MENU)
    assert await as_without_this(safe, monkeypatch, NOTE_APP + code, NOTE_MENU) == (await authorize("Go on", NOTE_APP + code), questions)
    if "paste" not in code:
        assert await authorize("Go on", NOTE_APP + code) is None


@pytest.mark.parametrize("title, code", [("Delete the file", CHOOSES["its letter"]), ("Delete the file", CHOOSES["Enter"]),
                                         *(("Go on", code) for code in ASKED.values())])
async def test_a_key_that_is_asked_about_is_still_asked_about(safe, title, code):
    authorize, questions = safe(NOTE_MENU)
    assert await authorize(title, NOTE_APP + code) is None and len(questions) == 1


async def test_a_key_through_the_computer_is_still_asked_about(safe):
    authorize, questions = safe(NOTE_MENU)
    authorize._aimed = True  # noqa: SLF001 - a global click of an earlier step
    assert await authorize("Go on", NOTE_APP + 'computer.press_key("d")') is None and len(questions) == 1


@pytest.mark.parametrize("key", ["d", "Enter", "space", "Down", "Delete"])
async def test_the_keys_that_explorer_is_asked_about_with_its_menu_open_are_still_asked_about(safe, key):
    authorize, questions = safe(MENU)
    authorize.reader.fake._open_lines = (FOLDER,)  # noqa: SLF001 - what Windows tells of a folder window in its menu mode
    assert await authorize("Go on", f'{APP}app.press_key("{key}")') is None and len(questions) == 1


async def test_a_key_that_the_user_said_chooses_no_item_either(safe):
    enter, down = (f'{NOTE_APP}app.press_key("{key}")' for key in ("Enter", "Down"))
    authorize, questions = safe(NOTE_MENU)
    assert (await authorize("Press Enter", enter, as_said=True)).startswith(MENU_OPEN) and questions == []
    assert await authorize("Press Down", down, as_said=True) is None
    authorize, questions = safe()
    assert await authorize("Press Enter", enter, as_said=True) is None and questions == []
    authorize, questions = safe(NOTE_MENU, confirm=False)
    assert await authorize("Press Enter", enter, as_said=True) is None and questions == []


async def test_where_windows_does_not_tell_no_key_chooses(safe):
    authorize, questions = safe(fails=True)
    assert (await authorize("Go on", NOTE_APP + 'app.press_key("d")')).startswith(MENU_NOT_READ) and questions == []
    assert await authorize("Go on", NOTE_APP + 'app.press_key("Down")') is None


class Sent:
    def __init__(self):
        self.codes = []

    async def call(self, title, code, **_):
        self.codes.append(code)
        return {"content": [], "isError": False}


KEY = NOTE_APP + 'app.press_key("d")'
UNREAD = APP + "app.element(999).click()"


@pytest.mark.parametrize("when", ["as it is admitted", "as its target is checked"])
@pytest.mark.parametrize("code, before", [(POINT, ()), (POINT, (NOTE_MENU,)), (KEY, ()), (KEY, (MENU,)), (UNREAD, ())],
                         ids=["a point", "a point, another app's open", "a key", "a key, another app's open", "an element not read"])
async def test_a_menu_that_opens_in_the_last_wait_is_seen(safe, monkeypatch, when, code, before):
    for confirm, sent in ((True, []), (False, [code])):
        authorize, questions = safe(*before, confirm=confirm)
        admit, times, desktop = authorize.arbiter.admit, [], Sent()

        def opens():
            authorize.reader.shown.append(NOTE_MENU if code == KEY else MENU)

        async def admitted():
            times.append(1)
            if len(times) == 2 and when == "as it is admitted":
                opens()
            return await admit()

        async def checked():
            opens()

        monkeypatch.setattr(authorize.arbiter, "admit", admitted)
        done = await run_step(desktop, Worker(), "Go on", code, lambda *_: None, authorize,
                              recheck_target=None if when == "as it is admitted" else checked)
        assert desktop.codes == sent and questions == []
        assert not confirm or done.outcome == "not_run" and done.note.startswith(MENU_OPEN)


async def test_a_menu_that_windows_does_not_tell_of_in_the_last_wait_holds_a_point_back(safe, monkeypatch):
    authorize, _ = safe()
    monkeypatch.setattr(authorize.reader, "menus_shown", lambda: 1 / 0)
    assert (await authorize("Go on", POINT)).startswith(MENU_NOT_READ)
    assert await authorize("Go on", APP + "app.element(39).click()") is None


async def test_a_key_that_is_asked_about_is_not_sent_to_a_menu_that_opened_since(safe):
    authorize, questions = safe()
    ask = authorize._ask  # noqa: SLF001

    async def slowly(*args):
        authorize.reader.shown.append(NOTE_MENU)
        return await ask(*args)

    authorize._ask = slowly  # noqa: SLF001
    assert (await authorize("Delete the file", KEY)).startswith(MENU_OPEN) and len(questions) == 1


def test_no_note_tells_to_press_escape():
    """It may end the driver's session, and the driver refuses it for a menu that the user opened."""
    assert not any("escape" in note.casefold() for note in (MENU_OPEN, MENU_MAY_OPEN, MENU_NOT_READ))


OPENS_FOR_KEYS = {**OPENS, "the menu key": 'app.press_key("apps")', "its own action": 'app.element(39).perform_action("ShowMenu")',
                  "the menu bar by F10": 'app.press_key("F10")'}


@pytest.mark.parametrize("key", ['press_key("d")', 'press_key("Enter")'])
@pytest.mark.parametrize("opens", OPENS_FOR_KEYS.values(), ids=OPENS_FOR_KEYS)
async def test_a_call_that_opens_a_menu_and_then_chooses_by_a_key_is_not_run(safe, monkeypatch, opens, key):
    code = f"{NOTE_APP}{opens}\napp.{key}"
    authorize, questions = safe()
    assert (await authorize("Go on", code)).startswith(MENU_MAY_OPEN) and questions == []
    authorize, questions = safe(confirm=False)
    assert await as_without_this(safe, monkeypatch, code, confirm=False) == (await authorize("Go on", code), questions)


@pytest.mark.parametrize("code", [
    'app.press_key("ctrl+l")\napp.type_text("example.com")\napp.press_key("Enter")',
    'app.press_key("win+r")\napp.type_text("x")', 'for key in ("Tab", "Enter"):\n    app.press_key(key)',
    'for key in "12+3=":\n    app.press_key(key)', 'app.press_key("alt+Down")\napp.press_key("Enter")',
    'def fill(number, text):\n    app.element(number).click()\n    app.element(number).type_text(text)\nfill(39, "a")\nfill(40, "b")',
    'app.click(ClickOption(count=2), at=(1, 2))\napp.type_text("right")\napp.click(at=(3, 4))',
    'twice = ClickOption(count=2)\napp.click(twice, at=(1, 2))\napp.press_key("Enter")',
    'app.click(app.point((1, 2), window=0))\napp.press_key("Enter")', 'app.click((1, 2))\napp.press_key("Enter")',
    'app.element(39).click()\napp.type_text("Lunch menu, right away")\napp.press_key("Enter")',
    'app.element(39).click(ClickOption(count=2))\napp.type_text("right")', 'app.press_key("ctrl+f")\napp.type_text("menu")',
    'app.press_key("Enter")\napp.element(39).click(ClickOption(button="right"))',
    'app.element(39).click(ClickOption(button="right"))\napp.press_key("Down")'])
async def test_other_calls_with_keys_are_as_before(safe, monkeypatch, code):
    authorize, questions = safe()
    got = await authorize("Go on", NOTE_APP + code)
    assert got is None and await as_without_this(safe, monkeypatch, NOTE_APP + code) == (got, questions)


# However it is written. What the code does not show counts.
WAYS_TO_OPEN = {
    **{f"the menu key as {key}": f'app.press_key("{key}")' for key in ("contextmenu", "ContextMenu", " Apps ", "Shift+F10", "alt+space", "Alt")},
    "a space before the bracket": 'app.element(39).click(ClickOption (button="right"))',
    "a text in two parts": 'app.element(39).click(ClickOption(button="ri" "ght"))',
    "a text put together": 'app.element(39).click(ClickOption(button="ri" + "ght"))',
    "the button by its place": 'app.element(39).click(ClickOption("right"))',
    "either button": 'one = "left"\nif app:\n    one = "right"\napp.element(39).click(ClickOption(button=one))',
    "an option by its name": 'app.click(at=(20, 20), options=ClickOption(button="right"))',
    "options from a dict": 'app.element(39).click(**{"options": ClickOption(button="right")})',
    "another name of the class": 'Option = ClickOption\napp.element(39).click(Option(button="right"))',
    "a key put together": 'app.press_key("Ap" + "ps")', "a key by its name": 'app.press_key(key="Apps")',
    "a method kept in a name": 'press = app.element(39).click\npress(ClickOption(button="right"))',
    "a method by its name": 'getattr(app, "press_key")("Apps")',
    "a function": 'def menu(number):\n    app.element(number).click(ClickOption(button="right"))\nmenu(39)',
    "a function from an earlier call, with another option now": 'option = ClickOption(button="right")\nmenu(39)',
    "an action made as the code runs": 'app.element(39).perform_action("Show" + "Menu")',
}
THEN = {"a key": 'app.press_key("d")', "a text": 'app.type_text("d")', "a point": "app.click(at=(100, 330), window=1)",
        "a number that was read": "app.element(172).click()", "a number": "app.read()\napp.element(999).click()",
        "a role": 'app.element([{"role": "menu item"}]).click()', "a name": 'app.element("Delete").click()',
        "the app by another name": 'computer.app("Notepad.exe").click(at=(100, 330))', "another app": 'computer.app("Paint").click(at=(2, 2))'}


@pytest.mark.parametrize("then", THEN.values(), ids=THEN)
@pytest.mark.parametrize("opens", (OPENS_FOR_KEYS | WAYS_TO_OPEN).values(), ids=OPENS_FOR_KEYS | WAYS_TO_OPEN)
async def test_nothing_is_chosen_in_the_call_that_may_open_the_menu(safe, opens, then):
    authorize, questions = safe()
    if opens.startswith("option = "):
        assert await authorize("Go on", "option = ClickOption()\ndef menu(number):\n    app.element(number).click(option)") is None
    assert (await authorize("Go on", f"{NOTE_APP}{opens}\n{then}")).startswith(MENU_MAY_OPEN) and questions == []


@pytest.mark.parametrize("code", [
    'for key in ("Apps", "d"):\n    app.press_key(key)', 'list(map(app.press_key, ["Apps", "d"]))',
    'for turn in (1, 2):\n    app.press_key("d")\n    app.press_key("Apps")',
    'for number, option in ((39, ClickOption(button="right")), (172, ClickOption())):\n    app.element(number).click(option)'])
async def test_one_place_in_the_code_that_opens_a_menu_and_chooses_in_it_is_not_run(safe, code):
    authorize, questions = safe()
    assert (await authorize("Go on", NOTE_APP + code)).startswith(MENU_MAY_OPEN) and questions == []


@pytest.mark.parametrize("code", [OPENS["a right click"] + "\nprint(app.read())", OPENS["open_menu"] + '\napp.press_key("Down")',
                                  OPENS["a key"], "app.element(39).click()\n" + OPENS["a right click"]])
async def test_the_call_that_opens_a_menu_and_chooses_nothing_runs(safe, code):
    authorize, questions = safe()
    assert await authorize("Go on", NOTE_APP + code) is None and questions == []


@pytest.mark.parametrize("key, held, name", [
    ("contextmenu", "", "apps"), ("Apps", "", "apps"), ("Enter", "", "return"), ("esc", "", "escape"), ("PgUp", "", "page_up"),
    ("page down", "", "page_down"), ("Spacebar", "", "space"), ("ArrowUp", "", "up"), ("Control + D", "ctrl", "d"), ("win+x", "super", "x"),
    ("Windows+Shift+S", "super shift", "s"), ("ctrl++", "ctrl shift", "="), ("+", "shift", "="), ("plus", "shift", "="), ("?", "shift", "/")])
def test_a_key_has_the_name_that_the_driver_gives_it(key, held, name):
    assert windows_key(key) == (frozenset(held.split()), name)


def test_the_keys_that_open_a_menu():
    assert all(map(may_open_menu, ("apps", "ContextMenu", "shift+F10", "F10", "alt", "Alt+F", "alt+shift+f", "alt+space", "Alt+-")))
    assert not any(map(may_open_menu, ("alt+Tab", "alt+F4", "alt+Left", "ctrl+alt+d", "ctrl+f", "win+r", "Down", "f", "cmd+=", "")))


@pytest.mark.parametrize("then", ['app.press_key("d")', 'app.press_key("enter")', 'app.type_text("d")', "app.click(at=(100, 330))",
                                  'getattr(app, "cl" + "ick")(at=(100, 330))', 'computer.app("记事本").press_key("d")'])
@pytest.mark.parametrize("opens", ['app.press_key("Apps")', 'app.press_key("shift+F10")', 'app.press_key("alt+f")'])
async def test_a_question_about_keys_does_not_let_the_call_choose_in_a_menu_that_it_opens(safe, opens, then):
    """File Explorer's keys are asked about, and that question would not say that a menu opens between them."""
    authorize, questions = safe()
    assert (await authorize("Go on", f"{APP}{opens}\n{then}")).startswith("Not run") and questions == []


async def test_a_key_that_the_code_does_not_show_is_asked_about_as_before(safe):
    authorize, questions = safe()
    assert await authorize("Go on", APP + 'def twice(go):\n    go("enter")\n    go("enter")\ntwice(app.press_key)') is None
    assert len(questions) == 1
    authorize, questions = safe()
    assert (await authorize("Go on", NOTE_APP + 'def twice(go):\n    go("enter")\n    go("enter")\ntwice(app.press_key)')).startswith(MENU_MAY_OPEN)
    assert questions == []


ONE_KEY = {
    "a kept method": 'press = app.press_key\npress("Tab")', "a function": 'def press(k):\n    app.press_key(k)\npress("Tab")',
    "a function, then a look": 'def press(k):\n    app.press_key(k)\npress("Tab")\nprint(app.read())'}


@pytest.mark.parametrize("code", ONE_KEY.values(), ids=ONE_KEY)
async def test_a_key_that_a_name_or_a_function_sends_is_to_be_written_out(safe, code):
    """How often it is pressed is not followed, so one such key is held back as more are. Written out it goes on."""
    authorize, questions = safe()
    assert (await authorize("Go on", NOTE_APP + code)).startswith(MENU_MAY_OPEN) and questions == []
    assert await authorize("Go on", NOTE_APP + 'app.press_key("Tab")') is None and questions == []


MORE_KEYS = {
    "twice": 'press = app.press_key\npress("Apps")\npress("d")', "a function, twice": 'def press(k):\n    app.press_key(k)\npress("Apps")\npress("d")',
    "a loop outside": 'press = app.press_key\nfor k in ("Apps", "d"):\n    press(k)',
    "a loop inside": 'def press(keys):\n    for k in keys:\n        app.press_key(k)\npress(("Apps", "d"))',
    "handed on": 'press = app.press_key\nlist(map(press, ("Apps", "d")))', "another name": 'press = app.press_key\nagain = press\nagain("Apps")\npress("d")',
    "by the table of names": 'press = app.press_key\npress("Apps")\nglobals()["press"]("d")',
    "a decorator": 'def twice(f):\n    return lambda k: (f("Apps"), f(k))\n@twice\ndef press(k):\n    app.press_key(k)\npress("d")',
    "then another": 'def press(k):\n    app.press_key(k)\npress("Apps")\napp.press_key("d")', "then text": 'press = app.press_key\npress("Apps")\napp.type_text("d")',
    "itself again": 'def press(k):\n    app.press_key("Apps")\n    press(k)\npress("d")',
    "itself, for a later call": 'def press(k):\n    app.press_key(k)\n    press("d")'}


@pytest.mark.parametrize("code", MORE_KEYS.values(), ids=MORE_KEYS)
async def test_more_than_one_key_may(safe, code):
    authorize, questions = safe()
    note = await authorize("Go on", NOTE_APP + code)
    assert note.startswith(MENU_MAY_OPEN) and "If there is no menu, write out the button or the key" in note and questions == []


PRESSES_TWICE = 'def {name}(print):\n    print("Apps", window=0)\n    print("d", window=0)\n'


@pytest.mark.parametrize("blocks", [False, True], ids=["", "the driver checks keys"])
@pytest.mark.parametrize("before", [False, True], ids=["in one call", "a function of the call before"])
@pytest.mark.parametrize("name", ["print", "apply"])
async def test_a_method_given_to_a_function_may_press_any_number_of_keys(safe, name, before, blocks):
    authorize, questions = safe()
    authorize._driver_blocks = blocks  # noqa: SLF001
    sent, function, code = Sent(), PRESSES_TWICE.format(name=name), f"press = app.press_key\n{name}(press)"
    if before:
        await run_step(sent, Worker(), "Go on", function, lambda *_: None, authorize)
        sent.codes.clear()
        questions.clear()
    result = await run_step(sent, Worker(), "Go on", NOTE_APP + ("" if before else function) + code, lambda *_: None, authorize)
    assert result.outcome == "not_run" and result.note.startswith(MENU_MAY_OPEN) and sent.codes == [] and questions == []


# --- an item that was not read ---

NOT_READ_ITEM = {
    "a number that no tree showed": "app.element(999).click()", "one that is only read in this call": "app.read()\napp.element(999).click()",
    "a role": 'app.element([{"role": "menu item"}]).click()', "a name": 'app.element("Cut").click()',
    "its own action": 'app.element(999).perform_action("Invoke.Invoke")', "a number made as the code runs": "app.element(100 + 72).click()",
    "one of two": "app.element(168 if app else 999).click()", "the shared mouse": "computer.click(target=app.element(999))",
    "a method kept in a name": "press = app.element(172).click\npress()",
    "an item that was read, or a point": "computer.click(target=app.element(172) if app else (10, 20))",
}


@pytest.mark.parametrize("code", NOT_READ_ITEM.values(), ids=NOT_READ_ITEM)
async def test_an_item_that_was_not_read_is_not_pressed_while_a_menu_is_open(safe, monkeypatch, code):
    authorize, questions = safe(MENU)
    assert (await authorize("Go on", APP + code)).startswith((MENU_OPEN, MENU_MAY_OPEN)) and questions == []
    for menus, more in (((MENU,), {"confirm": False}), ((NEW_MENU,), {}), ((NOTE_MENU,), {})):  # nothing else changes
        if "press = " not in code and not (code.startswith("computer") and NOTE_MENU in menus):
            authorize, questions = safe(*menus, **more)
            assert await as_without_this(safe, monkeypatch, APP + code, *menus, **more) == (await authorize("Go on", APP + code), questions)


async def test_an_item_is_pressed_once_the_menu_is_read(safe):
    authorize, questions = safe(MENU)
    assert (await authorize("Go on", UNREAD)).startswith(MENU_OPEN)
    authorize.saw(IN_ENGLISH.replace("172", "999"))
    assert await authorize("Go on", UNREAD) is None and len(questions) == 1


# --- clicks that are repeated, and the item by its number ---

async def test_repeated_clicking_stops_at_a_menu(safe):
    authorize, questions = safe()
    click = 'computer.click(target=computer.app("记事本").point((200, 200), window=0))'
    token = agreement(app="记事本")
    assert await authorize("Click repeatedly", click, always_ask=True, repeat=token) is None and len(questions) == 1
    authorize.reader.shown.append(NOTE_MENU)
    assert (await authorize("Click", click, repeat=token)).startswith(MENU_OPEN)


@pytest.mark.parametrize("title", ["Go on", "Delete the file", "Delete the file for good"])
@pytest.mark.parametrize("seen", [IN_ENGLISH, IN_CHINESE], ids=["in English", "in Chinese"])
async def test_delete_by_its_number_is_asked_about_once_in_safe_mode_and_never_in_normal_mode(safe, seen, title):
    for confirm, asked in ((True, 1), (False, 0)):
        authorize, questions = safe(MENU, confirm=confirm)
        authorize.saw(seen)
        assert await authorize(title, DELETE) is None
        assert len(questions) == asked


async def test_delete_by_its_number_is_asked_about_in_the_menu_that_the_step_before_opened(safe):
    authorize, questions = safe()
    assert await authorize("Open the menu", APP + 'app.element(39).click(ClickOption(button="right"))') is None
    authorize.step_ended("tool_result", {"result": IN_ENGLISH})
    authorize.reader.shown.append(MENU)
    assert await authorize("Go on", DELETE) is None and len(questions) == 1


# --- what Windows shows ---

def test_the_apps_with_a_menu_and_the_others(tmp_path):
    none = Reader(tmp_path, [DESKTOP, FOLDER, NOTE, NEW_MENU]).open_menus()
    assert not none.apps and not none.others
    menus = Reader(tmp_path, [DESKTOP, FOLDER, NOTE, MENU]).open_menus()
    assert {"explorer", "windows explorer", "documents - file explorer"} <= menus.apps
    assert {"notepad", "记事本"} <= menus.others and not menus.apps & menus.others


# Seen, and its class or its program is not told: what Windows gives for one is no number, no text, or no process.
UNTOLD = {"its class": Window(130, EXPLORER.pid, ""), "its process": Window(130, 0, MENU_WINDOW), "its program": Window(130, 999, MENU_WINDOW)}


@pytest.mark.parametrize("unread", UNTOLD.values(), ids=UNTOLD)
async def test_a_window_that_could_not_be_read_may_be_a_menu(safe, unread):
    for code in (POINT, KEY, UNREAD, NOTE_APP + "app.click(at=(10, 20), window=0)", NOTE_APP + UNREAD.removeprefix(APP)):
        authorize, questions = safe(unread)
        assert (await authorize("Go on", code)).startswith(MENU_NOT_READ)
        assert await authorize("Go on", APP + "app.element(39).click()") is None and questions == []
        authorize, questions = safe(unread, confirm=False)
        assert await authorize("Go on", code) is None and questions == [] and authorize.reader.looks == 0


@pytest.mark.parametrize("unread", UNTOLD.values(), ids=UNTOLD)
async def test_a_key_that_is_asked_about_is_not_sent_where_windows_does_not_tell_either(safe, unread):
    authorize, questions = safe(unread)
    assert (await authorize("Go on", APP + 'app.press_key("d")')).startswith(MENU_NOT_READ) and questions == []


@pytest.mark.parametrize("late", [*UNTOLD.values(), Window(130, NOTE.pid, MENU_WINDOW)], ids=[*UNTOLD, "the same number, another app's"])
@pytest.mark.parametrize("before", [(), (MENU,)], ids=["none open", "another app's open"])
async def test_the_menus_at_the_last_look_are_those_of_the_first(safe, before, late):
    for confirm in (True, False):
        authorize, questions = safe(*before, confirm=confirm)
        desktop = Sent()

        async def checked():
            authorize.reader.shown[:] = [window for window in authorize.reader.shown if window != MENU] + [late]

        done = await run_step(desktop, Worker(), "Go on", KEY, lambda *_: None, authorize, recheck_target=checked)
        assert desktop.codes == ([] if confirm else [KEY]) and questions == []
        assert not confirm or done.note.startswith(MENU_NOT_READ if late in UNTOLD.values() else MENU_OPEN)


class Desktop:
    """The calls of user32 and kernel32 that read windows and processes, with what these give when they fail."""

    def __init__(self, windows, programs, gone=()):
        self.windows, self.programs, self.gone, self.looks = windows, programs, gone, []

    def EnumWindows(self, each, _):  # noqa: N802 - the names that Windows has
        return all(each(handle, 0) for handle in self.windows)

    def IsWindowVisible(self, handle):  # noqa: N802
        self.looks.append(handle)
        return not (handle in self.gone and self.looks.count(handle) > 1)

    def GetWindowThreadProcessId(self, handle, pid):  # noqa: N802 - without one it gives 0 and leaves the number as it is
        if self.windows[handle][0]:
            pid._obj.value = self.windows[handle][0]  # noqa: SLF001
        return 5 if self.windows[handle][0] else 0

    def GetWindowTextW(self, _, title, size):  # noqa: N802
        return 0

    def GetClassNameW(self, handle, kind, size):  # noqa: N802
        kind.value = self.windows[handle][1]
        return len(kind.value)

    def OpenProcess(self, _, inherit, pid):  # noqa: N802
        return pid if pid in self.programs else 0

    def CloseHandle(self, _):  # noqa: N802
        return 1

    def QueryFullProcessImageNameW(self, process, _, text, size):  # noqa: N802
        text.value = self.programs[process] or ""
        return bool(self.programs[process])

    def GetApplicationUserModelId(self, *_):  # noqa: N802 - APPMODEL_ERROR_NO_APPLICATION
        return 15703

    def apps(self):
        system = object.__new__(System)
        system._user = system._kernel = self  # noqa: SLF001
        system._Each, system.about = lambda each: each, lambda path: ()  # noqa: SLF001
        return WindowsApps(system, [])


PROGRAMS = {10: "C:\\Windows\\explorer.exe", 20: "C:\\Windows\\notepad.exe", 30: None}


def test_a_menu_is_known_by_its_window_and_its_process():
    apps = Desktop({1: (10, "Progman"), 2: (20, "Notepad"), 3: (20, MENU_WINDOW)}, PROGRAMS).apps()
    menus = apps.open_menus()
    assert "notepad" in menus.apps and "explorer" in menus.others and menus.shown == {(3, 20)} == apps.menus_shown()


@pytest.mark.parametrize("pid", [0, 30, 40], ids=["no process", "its program is not told", "it may not be opened"])
def test_whose_a_menu_is_must_be_told_at_both_looks(pid):
    apps = Desktop({1: (10, "Progman"), 2: (20, "Notepad"), 3: (pid, MENU_WINDOW)}, PROGRAMS).apps()
    for look in (apps.open_menus, apps.menus_shown):
        with pytest.raises(OSError):
            look()
    other = Desktop({1: (10, "Progman"), 2: (pid, "Notepad")}, PROGRAMS).apps()  # one that is no menu is as before
    assert not other.open_menus().shown and not other.menus_shown()


@pytest.mark.parametrize("read", [(20, ""), (0, MENU_WINDOW)], ids=["its class", "its process"])
def test_a_window_that_is_gone_since_is_no_menu(read):
    windows = {1: (10, "Progman"), 2: read}
    assert not Desktop(windows, PROGRAMS, gone=(2,)).apps().menus_shown()
    with pytest.raises(OSError):
        Desktop(windows, PROGRAMS).apps().menus_shown()
