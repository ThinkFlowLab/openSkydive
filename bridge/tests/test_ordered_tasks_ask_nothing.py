"""Eight harmless tasks a person gave on Windows (12-25), step by step: none may open a question.

They opened eight then. Each runs three ways: in the model's own code, through ``run_plan``, and with a real terminal
open elsewhere. The apps are read by the reader the product uses, from made-up processes and windows.
"""

import pytest

from openskydive_bridge import keys
from openskydive_bridge.plan_runner import PlanRun, Reply
from openskydive_bridge.runs_commands import MAY_HAVE_MOVED
from openskydive_bridge.runs_commands_windows import Process, Window, WindowsApps

from .test_harmless_asks import Run
from .test_runs_commands_windows import CONSOLE, DESKTOP, EXPLORER, NOTE, NOTEPAD, Fake

FOLDER = Window(650, 10, "CabinetWClass", "此电脑")
CALCULATOR = [Process(80, 1, "ApplicationFrameHost.exe"), Process(81, 1, "CalculatorApp.exe")]
SUM = Window(800, 80, "ApplicationFrameWindow", "计算器")
TERMINAL = [Process(40, 10, "WindowsTerminal.exe"), Process(41, 40, "powershell.exe")]
SHELL = Window(400, 40, "CASCADIA_HOSTING_WINDOW_CLASS", "Build")

EVERY = ("[app=1 'explorer' (running) · 2 windows '此电脑', 'Program Manager',\n"
         " app=3 'notepad' (running) · 1 window '无标题 - 记事本',\n"
         " app=11 '计算器' (running) · 1 window '计算器']")
LIST = "print(computer.list_apps())"
TREES = {
    "计算器": 'Window 0: "计算器", App: "计算器"; window=0\nTree: full\n\t3 text 显示为 0\n\t5 button 等于\n',
    "notepad": 'Window 0: "无标题 - 记事本", App: "notepad"; window=0\nTree: full\n\t3 document 文本编辑器\n',
    "explorer": ('Window 1: "此电脑", App: "explorer"; window=1\nTree: full\n\t3 list 项目视图\n'
                 "\t5 list item 本地磁盘 (C:)\n\t6 list item 此电脑\n"),
}


def step(kind, title, **more):
    return {"kind": kind, "title": title, "expect": {"kind": "none"}, **more}


# The task: the model's own steps, then the app and the steps of a plan for it (None: no step kind does it).
TASKS = {
    "work out 1+100": (
        ['app = computer.app(11)\nr = app.type_text("1+100=", window=0)'],
        ("计算器", [step("type", "输入 1+100=", text="1+100=", window=0)])),
    "work out 135×565 instead": (
        ['app = computer.app(11)\napp.press_key("Escape", window=0)\nr = app.type_text("135*565=", window=0)'],
        ("计算器", [step("type", "输入 135*565=", text="135*565=", window=0)])),
    "open Notepad": (['print(computer.app("notepad").read())'], None),
    "write 123": (
        ['app = computer.app(3)\nprint(app.type_text("123", window=0).status)'],
        ("notepad", [step("type", "输入 123", text="123", window=0)])),
    "open This PC": (
        ["app = computer.app(1)\np = app.point((40, 40), window=0)\n"
         "r = app.click(at=p, options=ClickOption(count=2), window=0)"],
        ("explorer", [step("double_click", "打开此电脑", element=6, label="此电脑")])),
    "go into drive C": (
        ["app = computer.app(1)\np = app.point((705, 512), window=1)\n"
         "r = app.click(at=p, options=ClickOption(count=2), window=1)"],
        ("explorer", [step("double_click", "打开 C 盘", element=5, label="本地磁盘 (C:)")])),
    "close Calculator": (['computer.app(11).close_window(window=0)'], None),
    "make a folder and name it ABC": (
        ["app = computer.app(1)\np = app.point((800, 1000), window=1)\nprint(app.click(at=p, window=1).status)",
         'app = computer.app(1)\nprint(app.press_key("ctrl+shift+n", window=1).status)',
         'app = computer.app(1)\nprint(app.type_text("ABC", window=1).status)\n'
         'print(app.press_key("enter", window=1).status)'],
        ("explorer", [step("key", "新建文件夹", text="ctrl+shift+n", window=1,
                           expect={"kind": "tree_text", "text": "新建文件夹 (2)"}),
                      step("type", "命名为 ABC", text="ABC", window=1),
                      step("key", "确认名称", text="enter", window=1)])),
}


QUESTION = Window(660, 10, "#32770", "Delete File")


def computer(folder, terminal, open_lines=(), answers=()):
    fake = Fake(folder, [EXPLORER, NOTEPAD, *CALCULATOR, *(TERMINAL if terminal else [])],
                [DESKTOP, FOLDER, NOTE, SUM, *answers, *([SHELL] if terminal else [])], FOLDER,
                kinds={"powershell.exe": CONSOLE}, open_lines=open_lines, answers=answers)
    return WindowsApps(fake, [])


async def go(run, code, title="Go on", **options):
    note = await run.step(title, code, **options)
    if note is None:
        run.step.step_ended("tool_result", {"result": ""})
        if '"ctrl+shift+n"' in code:
            run.computer._system.naming.append(FOLDER)  # noqa: SLF001 - Explorer opens the new folder's name
    return note


async def task(folder, terminal, listed=True):
    run = Run(apps := computer(folder, terminal))
    run.computer = apps
    assert run.step._commands.apps().open is terminal  # noqa: SLF001
    if listed:
        await run.step("List the apps", LIST)
        run.step.step_ended("tool_result", {"result": EVERY})
    return run


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", TASKS)
async def test_in_the_models_own_code(tmp_path, name, terminal):
    run = await task(tmp_path, terminal)
    for code in TASKS[name][0]:
        assert await go(run, code, name) is None
    assert run.questions == []


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", TASKS)
@pytest.mark.parametrize("told", [False, True], ids=["a number the model was never told", "a number of the task before"])
async def test_with_numbers_this_task_has_not_listed_every_step_runs_too(tmp_path, name, terminal, told):
    run = await task(tmp_path, terminal, listed=False)

    async def look(code):
        assert code == LIST
        return Reply(True, EVERY)
    for number, called in ({1: "explorer", 3: "notepad", 11: "计算器"} if told else {}).items():
        run.step._apps.tell(number, called)  # noqa: SLF001
    run.step.reads_with(look)
    for code in TASKS[name][0]:
        assert await go(run, code, name) is None
    assert run.questions == []


def place(app, x, y, window, more=""):
    return f"app = computer.app({app})\np = app.point(({x}, {y}), window={window})\ncomputer.click(target=p{more})"


TWICE = ", options=ClickOption(count=2)"
# The same tasks where the model takes the real mouse and keyboard: the app keys go to, and the steps.
WITH_THE_MOUSE = {
    "work out 1+100": ("计算器", [place(11, 40, 40, 0), 'computer.type_text("1+100=")']),
    "work out 135×565 instead": ("计算器", [place(11, 40, 40, 0), 'computer.press_key("Escape")', 'computer.type_text("135*565=")']),
    "write 123": ("notepad", [place(3, 40, 90, 0), 'computer.type_text("123")']),
    "open This PC": ("explorer", [place(1, 40, 40, 0, TWICE)]),
    "go into drive C": ("explorer", [place(1, 705, 512, 1, TWICE)]),
    "make a folder and name it ABC": ("explorer", [
        place(1, 800, 1000, 1), 'computer.press_key("ctrl+shift+n")', 'computer.type_text("ABC")', 'computer.press_key("enter")']),
}


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", WITH_THE_MOUSE)
async def test_with_the_real_mouse_and_keyboard_a_task_asks_once(tmp_path, monkeypatch, name, terminal):
    run = await task(tmp_path, terminal)
    app, codes = WITH_THE_MOUSE[name]
    run.computer._system._front = {"计算器": SUM, "notepad": NOTE, "explorer": FOLDER}[app]  # noqa: SLF001
    monkeypatch.setattr(run.step, "_name", lambda who: app)
    for code in codes:
        assert await go(run, code, name) is None
        run.step._aimed = True  # noqa: SLF001 - no front app is read here
    assert run.questions == [f"Take over your mouse and keyboard for the rest of this task, beginning with this step: {name}?"]


# --- one app under every name it has ----------------------------------------------------------------------------------

EVERY_NAME = {"its program": "explorer", "its file": "explorer.exe", "its path": "C:\\Windows\\explorer.exe",
              "its name": "File Explorer", "its name in another language": "Explorateur de fichiers",
              "a window's title": "此电脑", "a shortcut's name": "Mes dossiers", "a number": 1, "an unlisted number": 21}
SHOWN = (f'Window 0: "Program Manager", App: "Explorateur de fichiers"; computer.app(\'instance:0A:1\').read(window=0).\n'
         f'Window 1: "{FOLDER.title}", App: "Explorateur de fichiers"; computer.app(\'instance:0A:1\').read(window=1).\n')


async def explorer(folder, terminal=False):
    run = await task(folder, terminal)

    async def look(code):
        if code == LIST:
            return Reply(True, EVERY.replace("app=1 ", "app=21 "))
        return Reply(True, SHOWN)
    run.step.reads_with(look)
    run.computer._shortcuts = [("Mes dossiers", str(folder / "explorer.exe"), False)]  # noqa: SLF001
    run.computer._scan_start_menu = lambda: None  # noqa: SLF001
    return run


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", EVERY_NAME)
@pytest.mark.parametrize("sends, asks", [
    ('press_key("delete", window=1)', 1), ('press_key("shift+delete", window=1)', 1), ('press_key("ctrl+d", window=1)', 1),
    ('press_key("enter", window=1)', 1), ('type_text("cmd\\n", window=1)', 1), ('type_text("cmd", window=1)', 0),
    ('press_key("ctrl+shift+n", window=1)', 0)])
async def test_the_file_manager_is_the_same_app_under_every_name(tmp_path, name, sends, asks, terminal):
    run = await explorer(tmp_path, terminal)
    note = await run.step("Go on", f"computer.app({EVERY_NAME[name]!r}).{sends}")
    assert note is None and len(run.questions) == asks


@pytest.mark.parametrize("name", ["explorer", "Explorateur de fichiers", 1])
async def test_a_folder_clicked_made_and_named_in_one_step_runs(tmp_path, name):
    run = await explorer(tmp_path)
    assert await run.step("Make the folder ABC", f'a = computer.app({name!r})\na.click(at=a.point((800, 1000), window=1), window=1)\n'
                          'a.press_key("ctrl+shift+n", window=1)\na.type_text("ABC", window=1)\na.press_key("enter", window=1)') is None
    assert run.questions == []


CLICKS = {"right": "options=ClickOption(button='right'), ", "middle": "options=ClickOption(button='middle'), ",
          "right by a word": "button='right', ", "with a key": "modifiers=['shift'], ", "plain, on a menu button say": ""}


@pytest.mark.parametrize("through", ["app", "computer"])
@pytest.mark.parametrize("click", CLICKS)
async def test_a_letter_after_a_click_that_may_open_a_menu_is_not_typed_in_the_same_step(tmp_path, click, through):
    """D is Delete in a file's menu. In a step of its own the open menu is seen, and it is asked about."""
    options = CLICKS[click]
    run = await explorer(tmp_path)
    note = await run.step("Go on", f'app = computer.app("explorer")\n{through}.click(at=app.point((800, 300), window=1), {options}'
                                   'window=1)\napp.type_text("d", window=1)')
    assert note == MAY_HAVE_MOVED and run.questions == []
    run.computer._system._open_lines = [FOLDER]  # noqa: SLF001
    assert await run.asked('computer.app("explorer").type_text("d", window=1)') == 1


@pytest.mark.parametrize("words, runs", [("list item Report", True), ("button View", False), ("menu item Sort by", False), (None, False)])
async def test_a_letter_after_a_click_on_an_element_is_typed_where_that_is_a_file(tmp_path, words, runs):
    run = await explorer(tmp_path)
    if words:
        run.step.saw(f'Window 1: "x", App: "explorer"; window=1\nTree: full\n\t7 {words}\n')
    note = await run.step("Go on", 'a = computer.app("explorer")\na.element(7).click()\na.type_text("d", window=1)')
    assert note == (None if runs else MAY_HAVE_MOVED) and run.questions == []


async def test_an_enter_with_no_window_named_ends_a_name_only_where_that_is_open_in_every_folder(tmp_path):
    other = Window(651, 10, "CabinetWClass", "Downloads")
    for windows, asks in (([], 0), ([other], 1)):
        run = await task(tmp_path, False)
        run.computer._system.naming.append(FOLDER)  # noqa: SLF001
        run.computer._system._windows += windows  # noqa: SLF001
        assert await run.asked('computer.app(1).press_key("enter")') == asks


# --- a click and then typing, in one step -----------------------------------------------------------------------------

@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("app, texts, runs", [("notepad", True, True), ("Code", True, False), ("explorer", False, False)])
async def test_text_after_a_click_runs_and_a_line_does_where_no_command_line_can_open(tmp_path, app, texts, runs, terminal):
    for text, sent in (("hello", texts), ("hello\\nthere", runs)):
        run = await task(tmp_path, terminal)
        run.computer._system._processes.append(Process(90, 10, "Code.exe"))  # noqa: SLF001
        run.computer._system._windows.append(Window(900, 90, "Chrome", "a.py - Visual Studio Code"))  # noqa: SLF001
        note = await run.step("Write", f'a = computer.app("{app}")\na.click(at=a.point((40, 90), window=0), window=0)\n'
                                       f'a.type_text("{text}", window=0)')
        assert (note is None) is sent and run.questions == []


@pytest.fixture(autouse=True)
def app_answers(monkeypatch):
    """The app lets go of Esc at once, so what a step waits for is the check."""
    hold = keys.KeyHold.hold

    async def at_once(self):
        self._timeout = 0
        await hold(self)
    monkeypatch.setattr(keys.KeyHold, "hold", at_once)


class Desktop:
    """The plan's steps through the Authorizer, as ToolkitDesktop sends them."""

    def __init__(self, run, app):
        self.run, self.tree, self.acted = run, TREES[app], 0

    async def act(self, title, code, *, risky=False, ready=None):
        note = await go(self.run, code, title, risky=risky)
        if note is not None:
            return note
        if ready is not None:
            await ready()
        self.acted += 1
        if '"ctrl+shift+n"' in code:
            self.tree += "\t7 edit 新建文件夹 (2)\n"
        return Reply(True, "ok")

    async def read(self, code):
        self.run.step.saw(self.tree)
        return Reply(True, self.tree)


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", [name for name, (_, plan) in TASKS.items() if plan])
async def test_through_run_plan(tmp_path, name, terminal):
    run = await task(tmp_path, terminal)
    app, steps = TASKS[name][1]
    desktop = Desktop(run, app)
    outcome = await PlanRun(desktop)({"app": app, "steps": steps, "done": False, "summary": ""})
    assert run.questions == []
    assert desktop.acted == len(steps), outcome.text


# --- what the same places still ask about -----------------------------------------------------------------------------

@pytest.mark.parametrize("code", [
    'computer.app(1).type_text("cmd", window=1)', 'computer.app(1).press_key("enter", window=1)'])
async def test_a_line_typed_while_the_address_bar_is_open_is_asked_about(tmp_path, code):
    run = Run(computer(tmp_path, False, open_lines=[FOLDER]), confirm=False)
    await run.step("List the apps", LIST)
    run.step.step_ended("tool_result", {"result": EVERY})
    assert await run.asked(code) == 1


@pytest.mark.parametrize("opens", ['app.press_key("ctrl+l", window=1)', 'app.press_key("alt+d", window=1)',
                                   'app.press_key("f4", window=1)', "app.click(at=app.point((300, 20), window=1), window=1)"])
async def test_what_may_open_the_address_bar_and_typing_into_it_do_not_run_as_one_step(tmp_path, opens):
    run = await task(tmp_path, False)
    note = await run.step("Go on", f'app = computer.app(1)\n{opens}\napp.type_text("cmd\\n", window=1)')
    assert note.startswith("Not run: a click or a shortcut") and run.questions == []


@pytest.mark.parametrize("key", ["delete", "del", "shift+delete", "ctrl+d", "shift+f10", "alt+h", "ctrl+l", "enter",
                                 "space", " ", "ctrl+z"])
async def test_a_key_in_a_folder_that_may_delete_open_a_menu_or_start_a_file_is_asked_about(tmp_path, key):
    run = await task(tmp_path, False)
    assert await run.asked(f'computer.app(1).press_key("{key}", window=1)') == 1


async def test_the_whole_folder_in_one_step_asks_nothing_and_a_line_with_no_name_open_does(tmp_path):
    run = await task(tmp_path, False)
    assert await run.asked('app = computer.app(1)\napp.press_key("ctrl+shift+n", window=1)\n'
                           'app.type_text("ABC\\n", window=1)') == 0
    assert await run.asked('computer.app(1).type_text("setup\\n", window=1)') == 1


async def test_the_key_for_a_new_folder_asks_nothing_where_the_address_bar_cannot_be_told_from_the_files(tmp_path):
    """Windows 11, with Explorer behind another window: a line typed there asks, but this key starts none."""
    run = Run(computer(tmp_path, False, open_lines=[FOLDER]))
    await run.step("List the apps", LIST)
    run.step.step_ended("tool_result", {"result": EVERY})
    assert await run.asked('computer.app(1).press_key("ctrl+shift+n", window=1)') == 0


@pytest.mark.parametrize("key", ["y", "space", "enter"])
async def test_a_key_that_may_answer_explorers_question_about_files_is_asked_about(tmp_path, key):
    run = Run(computer(tmp_path, False, answers=[QUESTION]), confirm=False)
    await run.step("List the apps", LIST)
    run.step.step_ended("tool_result", {"result": EVERY})
    assert await run.asked(f'computer.app(1).press_key("{key}", window=2)') == 1
