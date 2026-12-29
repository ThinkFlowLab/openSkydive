"""Eight harmless tasks a person gave on Windows (12-25), step by step: none may open a question,
but the one before a window closes in Safe mode.

They opened eight then. Each runs three ways: in the model's own code, through ``run_plan``, and with a real terminal
open elsewhere. The apps are read by the reader the product uses, from made-up processes and windows.
"""

import ast
import re

import pytest

from openskydive_bridge import keys
from openskydive_bridge.plan_runner import PlanRun, Reply
from openskydive_bridge.runs_commands import MAY_HAVE_MOVED, NAME_LEFT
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


# What a model writes after its input to see what came of it: some lines of the window, which only handles text it has read.
SHOWS = {
    "": "",
    "chosen lines": '\nobs = app.read(window={window}, view="tree", full=True)\n'
                    'print("\\n".join(l.strip() for l in obs.text.splitlines() if "123" in l or "编辑" in l))',
    "a loop": '\nfor l in app.read(window={window}, view="tree").text.splitlines():\n    if "123" in l:\n        print(l)',
    "a helper": '\ndef shown(text):\n    return [l for l in text.splitlines() if "123" in l]\nprint(shown(app.read(window={window}).text))',
}


def showing(code, how):
    """The code with some lines of the window it acted in shown after it."""
    app, window = re.search(r"computer\.app\([^)]*\)", code), re.search(r"window=(\d)", code)
    return f"{code}\napp = {app[0]}{SHOWS[how].format(window=window[1])}" if how and window else code


def step(kind, title, **more):
    return {"kind": kind, "title": title, "expect": {"kind": "none"}, **more}


CLOSE = "close Calculator"  # Safe mode, which these run in, asks before each window closes; Normal mode does not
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
    CLOSE: (['computer.app(11).close_window(window=0)'], None),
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

    async def read_apps(code: str) -> Reply:
        """The list, and the whole window of an app before the first typing there: has it a field for a password?"""
        if code == LIST:
            return Reply(True, EVERY)
        app = re.fullmatch(r"computer\.app\((.+)\)\.read\(view=\"tree\", full=True\)", code)
        name = ast.literal_eval(app[1])
        return Reply(True, TREES.get(name, f'Window 0: "x", App: "{name}"; window=0\nTree: full\n\t3 text Hello\n'))

    run.step.reads_with(read_apps)
    if listed:
        await run.step("List the apps", LIST)
        run.step.step_ended("tool_result", {"result": EVERY})
    return run


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", TASKS)
@pytest.mark.parametrize("shows", SHOWS)
async def test_in_the_models_own_code(tmp_path, name, terminal, shows):
    run = await task(tmp_path, terminal)
    run.step.app_request = name
    for code in TASKS[name][0]:
        assert await go(run, showing(code, shows), name) is None
    assert len(run.questions) == (name == CLOSE)


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", TASKS)
@pytest.mark.parametrize("told", [False, True], ids=["a number the model was never told", "a number of the task before"])
async def test_with_numbers_this_task_has_not_listed_every_step_runs_too(tmp_path, name, terminal, told):
    run = await task(tmp_path, terminal, listed=False)

    for number, called in ({1: "explorer", 3: "notepad", 11: "计算器"} if told else {}).items():
        run.step._apps.tell(number, called)  # noqa: SLF001
    run.step.app_request = name
    for code in TASKS[name][0]:
        assert await go(run, code, name) is None
    assert len(run.questions) == (name == CLOSE)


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


@pytest.mark.usefixtures("no_front_keys")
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


CLICKS = {"right": ("options=ClickOption(button='right'), ", False), "middle": ("options=ClickOption(button='middle'), ", False),
          "right by a word": ("button='right', ", False), "with a key": ("modifiers=['shift'], ", False), "plain": ("", True)}


@pytest.mark.parametrize("through", ["app", "computer"])
@pytest.mark.parametrize("click", CLICKS)
async def test_a_letter_after_a_click_that_may_open_a_menu_is_not_typed_in_the_same_step(tmp_path, click, through):
    """D is Delete in a file's menu. In a step of its own the open menu is seen, and it is asked about."""
    options, runs = CLICKS[click]
    run = await explorer(tmp_path)
    note = await run.step("Go on", f'app = computer.app("explorer")\n{through}.click(at=app.point((800, 300), window=1), {options}'
                                   'window=1)\napp.type_text("d", window=1)')
    assert (note is None) == runs and (runs or note == MAY_HAVE_MOVED)
    assert len(run.questions) == (runs and through == "computer")  # that one takes the mouse over
    run.questions.clear()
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
@pytest.mark.parametrize("app, runs", [("notepad", True), ("Code", False), ("explorer", False)])
async def test_text_after_a_click_runs_and_a_line_does_where_no_command_line_can_open(tmp_path, app, runs, terminal):
    for text, sent in (("hello", True), ("hello\\nthere", runs)):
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

    def __init__(self, run, app, shows=""):
        self.run, self.tree, self.acted, self.shows = run, TREES[app], 0, shows

    async def act(self, title, code, *, risky=False, ready=None):
        note = await go(self.run, showing(code, self.shows), title, risky=risky)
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


@pytest.mark.usefixtures("no_front_keys")
@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", [name for name, (_, plan) in TASKS.items() if plan])
@pytest.mark.parametrize("shows", SHOWS)
async def test_through_run_plan(tmp_path, name, terminal, shows):
    run = await task(tmp_path, terminal)
    app, steps = TASKS[name][1]
    desktop = Desktop(run, app, shows)
    outcome = await PlanRun(desktop)({"app": app, "steps": steps, "done": False, "summary": ""})
    assert run.questions == []
    assert desktop.acted == len(steps), outcome.text


# --- naming a file, and what the code does beside it ------------------------------------------------------------------

NAMES = 'app = computer.app("explorer")\n'
SHOW = ('obs = app.read(window=1, view="tree", full=True)\n'
        'print("\\n".join(l.strip() for l in obs.text.splitlines() if "123" in l))')
ENTER = 'app.press_key("enter", window=1)'


async def in_a_folder(folder, code, *, naming, terminal=False):
    """How many questions a step in the folder opens. ``naming``: a file's name is open for typing there."""
    run = await task(folder, terminal)
    if naming:
        run.computer._system.naming.append(FOLDER)  # noqa: SLF001
    asked = await run.asked(NAMES + code)
    return asked, run.questions


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("code", [
    f'app.type_text("123", window=1)\n{ENTER}\n{SHOW}',
    f'app.element(212).type_text("123")\n{ENTER}\n{SHOW}',
    f"{ENTER}\n{SHOW}",
    f'r = app.type_text("123", window=1)\ntry:\n    {ENTER}\nexcept Exception as e:\n    print(e)\n{SHOW}',
    f'try:\n    app.type_text("123", window=1)\n    {ENTER}\nexcept Exception as e:\n    print(e)',
    f'r = app.type_text("123", window=1)\nif r.status == "ok":\n    {ENTER}\nelse:\n    print(r.status)',
    f'r = app.type_text("123", window=1)\nprint({ENTER} if r.status == "ok" else r.status)',
    f'for l in app.read(window=1).text.splitlines():\n    print(l)\napp.type_text("123", window=1)\n{ENTER}'])
async def test_the_enter_that_ends_a_name_asks_nothing_whatever_the_code_does_with_what_it_read(tmp_path, code, terminal):
    assert await in_a_folder(tmp_path, code, naming=True, terminal=terminal) == (0, [])


@pytest.mark.parametrize("code", [
    f'app.press_key("ctrl+shift+n", window=1)\napp.type_text("123", window=1)\n{ENTER}\n{SHOW}',
    f'app.element(212).press_key("f2", window=1)\napp.type_text("123", window=1)\n{ENTER}\n{SHOW}',
    f'app.press_key("f2", window=1)\nr = app.type_text("123", window=1)\nif r.status == "ok":\n    {ENTER}',
    f'try:\n    app.press_key("f2", window=1)\n    app.type_text("123", window=1)\n    {ENTER}\nexcept Exception as e:\n    print(e)'])
async def test_a_name_opened_and_ended_in_one_step_asks_nothing(tmp_path, code):
    assert await in_a_folder(tmp_path, code, naming=False) == (0, [])


# What a person asks for, as input, by the ways a model writes it. ``now``: what the folder's window has open before it.
CHROME, TAB = Process(70, 10, "chrome.exe"), Window(700, 70, "Chrome_WidgetWin_1", "New Tab - Google Chrome")
SAVE_AS = Window(301, 20, "#32770", "Save As")
WAYS = {  # the app, its input, now, how many questions
    "make a folder": ("explorer", ['press_key("ctrl+shift+n", window=1)', 'type_text("ABC", window=1)', 'press_key("enter", window=1)'], "", 0),
    "rename a file": ("explorer", ["element(212).click()", 'press_key("f2", window=1)', 'type_text("ABC", window=1)',
                                   'press_key("enter", window=1)'], "", 0),
    "end a name": ("explorer", ['type_text("ABC", window=1)', 'press_key("enter", window=1)'], "name", 0),
    "open a folder": ("explorer", ["element(212).click(options=ClickOption(count=2))"], "", 0),
    "write a line": ("notepad", ['type_text("123", window=0)', 'press_key("enter", window=0)'], "", 0),
    "save under a name": ("notepad", ['press_key("ctrl+s", window=0)', 'type_text("a.txt", window=1)', 'press_key("enter", window=1)'], "", 0),
    "go to a page": ("chrome", ['press_key("ctrl+l", window=0)', 'type_text("example.com", window=0)', 'press_key("enter", window=0)'], "", 0),
    "delete": ("explorer", ['press_key("delete", window=1)'], "", 1),
    "delete for good": ("explorer", ['press_key("shift+delete", window=1)'], "", 1),
    "a path in the address bar": ("explorer", ['type_text("D:/x", window=1)', 'press_key("enter", window=1)'], "address bar", 1),
    "replace files": ("explorer", ['press_key("enter", window=2)'], "question", 1),
    "a command": ("WindowsTerminal", ['type_text("ls", window=0)', 'press_key("enter", window=0)'], "", 1)}


def written(app, sends, form):
    sends, window = [f"app.{one}" for one in sends], 0 if app != "explorer" else 1
    read = f'obs = app.read(window={window}, view="tree", full=True)\n'
    code = {"plain": "\n".join(sends),
            "chosen lines shown": "\n".join(sends) + f'\n{read}print("\\n".join(l for l in obs.text.splitlines() if "123" in l))',
            "an error caught": "try:\n    " + "\n    ".join(sends) + "\nexcept Exception as e:\n    print(e)",
            "each if the last one worked": f"{read}ok = obs.text\n" + "".join(
                f"{'    ' * at}if ok:\n{'    ' * at}    ok = {one}\n" for at, one in enumerate(sends)),
            "results looped over": "\n".join(f"r{at} = {one}" for at, one in enumerate(sends))
                                   + f"\n{read}lines = obs.text.splitlines()\nfor l in lines:\n    if l:\n        print(l)"}[form]
    return f'app = computer.app("{app}")\n{code}'


@pytest.mark.parametrize("form", ["plain", "chosen lines shown", "an error caught", "each if the last one worked", "results looped over"])
@pytest.mark.parametrize("name", WAYS)
async def test_the_way_the_code_is_written_changes_no_question(tmp_path, name, form):
    app, sends, now, asks = WAYS[name]
    run = Run(computer(tmp_path, app == "WindowsTerminal", open_lines=[FOLDER] if now == "address bar" else [],
                       answers=[QUESTION] if now == "question" else []))
    system = run.step._commands._read._system  # noqa: SLF001
    system._processes.append(CHROME)  # noqa: SLF001
    system._windows += [TAB, SAVE_AS]  # noqa: SLF001
    system.naming += [FOLDER] if now == "name" else []
    run.step.saw(TREES["explorer"] + "\t212 list item Report\n")
    assert await run.step(name, written(app, sends, form)) is None
    assert len(run.questions) == asks, run.questions


TWICE = {
    "in a comprehension": f'[{ENTER} for _ in range(2)]', "in a generator": f'list({ENTER} for _ in range(2))',
    "in a loop": f'for _ in range(2):\n    {ENTER}', "while it goes": f'while app.read(window=1).text:\n    {ENTER}',
    "once more when it failed": f'try:\n    {ENTER}\nexcept Exception:\n    {ENTER}',
    "in a function": f'def go():\n    {ENTER}\ngo()\ngo()', "in a lambda": f'go = lambda: {ENTER}\ngo()\ngo()',
    "in a comprehension's test": f'print([l for l in "ab" if {ENTER}])', "twice": f"{ENTER}\n{ENTER}",
    "by a function given the method": 'def twice(go):\n    go("enter", window=1)\n    go("enter", window=1)\ntwice(app.press_key)',
    "in a function of a class": f'class A:\n    def go(self):\n        {ENTER}\nA().go()\nA().go()'}


@pytest.mark.parametrize("name", TWICE)
async def test_an_enter_that_may_run_twice_is_asked_about(tmp_path, name):
    """The first ends the name, the next opens the file."""
    assert (await in_a_folder(tmp_path, TWICE[name], naming=True))[0] == 1


@pytest.mark.parametrize("code", [
    'go = app.press_key\n[go("enter", window=1) for _ in range(2)]',
    'go = app.press_key\ndef once():\n    go("enter", window=1)\nonce()\nonce()',
    'held = {"go": app.press_key}\nfor one in held.values():\n    one("enter", window=1)'])
async def test_a_kept_method_that_a_loop_or_a_function_may_call_does_not_run(tmp_path, code):
    run = await task(tmp_path, False)
    run.computer._system.naming.append(FOLDER)  # noqa: SLF001
    assert (await run.step("Go on", NAMES + code)).startswith("Not run: a click or a shortcut")


@pytest.mark.parametrize("opens", [
    'if app.read(window=1).text:\n    app.press_key("f2", window=1)',
    'try:\n    app.press_key("f2", window=1)\nexcept Exception:\n    pass',
    'for _ in app.read(window=1).text:\n    app.press_key("f2", window=1)',
    'opens = (app.press_key("f2", window=1) for _ in range(1))', 'opens = lambda: app.press_key("f2", window=1)',
    'app.read(window=1).text and app.press_key("f2", window=1)', 'app.press_key("f2", window=1) if app.read(window=1).text else None'])
async def test_a_name_that_may_not_be_open_does_not_excuse_the_enter(tmp_path, opens):
    assert (await in_a_folder(tmp_path, f"{opens}\n{ENTER}\n{SHOW}", naming=False))[0] == 1


F2, ESCAPE = 'app.press_key("f2", window=1)', 'app.press_key("escape", window=1)'
TEXT = "app.read(window=1).text"


@pytest.mark.parametrize("code", [
    f"assert {TEXT}, {F2}\n{ENTER}", f'assert {TEXT}, {F2}\napp.type_text("123", window=1)\n{ENTER}',
    f"try:\n    assert {TEXT}, {F2}\n    {ENTER}\nexcept Exception as e:\n    print(e)",
    f"try:\n    1 / 0\nexcept ({F2}, Exception)[1]:\n    {ENTER}", f"x: {F2} = {ENTER}", f"x: {F2} = 1\n{ENTER}",
    f"print(sep={F2}, *[{ENTER}])",  # what follows * runs first
    f"w = 1\napp.press_key('f2', window=w)\nw = 2\napp.press_key('enter', window=w)",
    f"n = computer.app('notepad')\nn.press_key('f2', window=1)\n{ENTER}",
    f"n = app\nif {TEXT}:\n    n = computer.app('notepad')\nn.press_key('f2', window=1)\n{ENTER}",
    f"{F2}\ncomputer.app('notepad').type_text('123', window=0)\n{ENTER}"])
@pytest.mark.parametrize("shown", ["", f"\nfor l in {TEXT}.splitlines():\n    print(l)"], ids=["", "and a loop"])
async def test_a_name_opened_somewhere_else_or_perhaps_never_does_not_excuse_the_enter(tmp_path, code, shown):
    assert (await in_a_folder(tmp_path, code + shown, naming=False))[0] == 1


@pytest.mark.parametrize("before", [
    f"try:\n    1 / 0\nexcept ({ESCAPE}, Exception)[1]:\n    pass", f"x: {ESCAPE} = 1", f"assert {TEXT}, {ESCAPE}",
    f"try:\n    1 / 0\nexcept ({ENTER}, Exception)[1]:\n    pass", f"def f(a: {ESCAPE}): pass", f"def f(a={ESCAPE}): pass",
    f"class A({ESCAPE}): pass", "computer.app('notepad').type_text('123', window=0)"])
async def test_input_in_a_place_no_one_looks_at_is_seen_before_the_enter(tmp_path, before):
    assert (await in_a_folder(tmp_path, f"{before}\n{ENTER}", naming=True))[0] == 1


@pytest.mark.parametrize("hides", [
    "x: {} = 1", "try:\n    1 / 0\nexcept ({}, Exception)[1]:\n    pass", "class A({}): pass", "def f() -> {}: pass"])
async def test_a_delete_in_a_place_no_one_looks_at_is_asked_about(tmp_path, hides):
    assert (await in_a_folder(tmp_path, hides.format('app.press_key("delete", window=1)'), naming=False))[0] == 1


@pytest.mark.parametrize("naming, code", [
    (False, f"{F2}\napp.type_text('123', window=1)\ncomputer.app('notepad').element(3).focus()\n{ENTER}"),
    (False, f"{F2}\nif {TEXT}:\n    app.element(5).focus()\n{ENTER}"),
    (True, f"app.element(5).focus()\n{ENTER}"), (True, f"computer.app('notepad').close_window(window=0)\n{ENTER}\n{SHOW}")])
async def test_an_enter_after_the_focus_moved_waits_for_a_step_of_its_own(tmp_path, naming, code):
    """There it is seen whether the name is still open. Nobody is asked."""
    run = await task(tmp_path, False)
    if naming:
        run.computer._system.naming.append(FOLDER)  # noqa: SLF001
    assert await run.step("Go on", NAMES + code) == NAME_LEFT and run.questions == []


TYPED, ELEMENT = "app.type_text('123', window=1)", "app.element(5)"
MOVED = {  # before the name is opened, between that and its Enter
    "getattr": ("", f'getattr({ELEMENT}, "focus")()'), "getattr with a default": ("", f'getattr({ELEMENT}, "focus", None)()'),
    "a window closed so": ("", "getattr(app, 'close_window')(window=1)"), "a kept method": (f"go = {ELEMENT}.focus", "go()"),
    "a method kept by its name": (f'go = getattr({ELEMENT}, "focus")', "go()"),
    "a method kept in a list": (f"held = [{ELEMENT}.focus]", "held[0]()"),
    "a method kept in an object": (f"import types\na = types.SimpleNamespace(read={ELEMENT}.focus)", "a.read()"),
    "under the name of a function": (f'print = getattr({ELEMENT}, "focus")', "print()"),
    "by attrgetter": ("import operator", f'operator.attrgetter("focus")({ELEMENT})()'),
    "by methodcaller": ("import operator", f'operator.methodcaller("focus")({ELEMENT})'),
    "through the class": ("", f'type({ELEMENT}).focus({ELEMENT})'), "by __call__": (f"go = {ELEMENT}.focus", "go.__call__()"),
    "by map": ("", f'list(map(lambda e: getattr(e, "focus")(), [{ELEMENT}]))'),
    "in a function": (f'def go():\n    getattr({ELEMENT}, "focus")()', "go()"), "in a lambda": (f'go = lambda: getattr({ELEMENT}, "focus")()', "go()"),
    "in a generator": (f'go = (getattr({ELEMENT}, "focus")() for _ in "a")', "for _ in go:\n    pass"),
    "in a comprehension": ("", f'[getattr({ELEMENT}, "focus")() for _ in "a"]'),
    "in a loop": ("", f'for _ in "a":\n    getattr({ELEMENT}, "focus")()'),
    "in a branch": ("", f'if {TEXT}:\n    getattr({ELEMENT}, "focus")()'),
    "when something failed": ("", f'try:\n    1 / 0\nexcept (getattr({ELEMENT}, "focus")(), Exception)[1]:\n    pass'),
    "as what a function sorts by": (f'go = getattr({ELEMENT}, "focus")', "sorted([1], key=go)"),
    "a with": ("go = app.gesture()", "with go:\n    pass"), "an import under the name of a function": ("from somewhere import go as print", "print()"),
    "something not known": ("import somewhere", "somewhere.go()"),
    "another app opened": ("", "computer.app('notepad')")}


@pytest.mark.parametrize("way", MOVED)
@pytest.mark.parametrize("naming", [False, True], ids=["opened here", "a name open"])
async def test_the_focus_moved_in_any_way_of_writing_it_is_seen(tmp_path, way, naming):
    before, between = MOVED[way]
    run = await task(tmp_path, False)
    if naming:
        run.computer._system.naming.append(FOLDER)  # noqa: SLF001
    code = "\n".join(part for part in (before, "" if naming else F2, TYPED, between, ENTER) if part)
    assert await run.step("Go on", NAMES + code) == NAME_LEFT and run.questions == []


@pytest.mark.parametrize("before, between", [
    ("", f'x: getattr({ELEMENT}, "focus")() = 1'), (f"class A: pass\na = A()\na.read = {ELEMENT}.focus", "a.read()")])
async def test_a_move_in_code_in_no_known_order_leaves_the_enter_asked_about(tmp_path, before, between):
    code = "\n".join(part for part in (before, F2, TYPED, between, ENTER) if part)
    assert (await in_a_folder(tmp_path, code, naming=False))[0] == 1


async def test_a_move_kept_in_an_earlier_step_is_seen_too(tmp_path):
    run = await task(tmp_path, False)
    assert await run.step("Look", f'{NAMES}go = getattr({ELEMENT}, "focus")') is None
    run.step.step_ended("tool_result", {"result": ""})
    assert await run.step("Go on", f"{NAMES}{F2}\n{TYPED}\ngo()\n{ENTER}") == NAME_LEFT and run.questions == []


@pytest.mark.parametrize("before, keeps, between", [
    ("", f'go = (getattr({ELEMENT}, "focus")() for _ in "a")', "next(go)"),
    ("", f"go = map(lambda e: e.focus(), [{ELEMENT}])", "list(go)"),
    ("from collections import defaultdict", f"go = defaultdict({ELEMENT}.focus)", "go[0]"),
    ("held = []", f"held.append({ELEMENT}.focus)", "held[0]()"), ("held = []\nsame = held", f"held.append({ELEMENT}.focus)", "same[0]()"),
    ("", f"def go():\n    {ELEMENT}.focus()", "go()"), ("", f"def go():\n    {ELEMENT}.focus()\nrun = [go]", "for one in run:\n    one()")])
@pytest.mark.parametrize("steps", [1, 2, 3])
async def test_what_moves_the_focus_only_when_it_is_used_is_seen_there_in_any_step(tmp_path, before, keeps, between, steps):
    run = await task(tmp_path, False)
    parts = [f"{F2}\n{TYPED}\n{between}\n{ENTER}"]
    parts = {1: [f"{before}\n{keeps}\n{parts[0]}"], 2: [f"{before}\n{keeps}", *parts], 3: [before or "x = 1", keeps, *parts]}[steps]
    for part in parts[:-1]:
        assert await run.step("Look", NAMES + part) is None
        run.step.step_ended("tool_result", {"result": ""})
    note = await run.step("Go on", NAMES + parts[-1])
    # A written out .focus() is input too: in a function it leaves the order unknown, and the Enter is asked about.
    assert note == NAME_LEFT and run.questions == [] or steps == 1 and note is None and "Press enter in explorer" in run.questions[0]


ORDINARY = [  # before the name is opened, between that and its Enter
    ("import time", "time.sleep(0.5)"), ("from time import sleep", "sleep(0.5)"), ("", "print(app.read(window=1).text)"),
    ("", 'print(getattr(app.read(window=1), "text", None))'), ("", "app = computer.app('explorer')"),
    ("", f"print(next((l for l in {TEXT}.splitlines() if '123' in l), None))"),
    ("def shown(t):\n    return t.strip()", f"lines = [l.strip() for l in {TEXT}.splitlines()]\nprint(len(lines))"),
    (f"getattr({ELEMENT}, 'focus')()", ""), (f"go = getattr({ELEMENT}, 'focus')\ngo()", ""),
    (f"r = {ELEMENT}.focus()", "print(r.status)"),
    ("", f'r = {TYPED}\nif r.status != "ok":\n    raise RuntimeError(r.status)'), ("", f'r = {TYPED}\nassert r.status == "ok", str(r)'),
    ("def shown(text):\n    return [l.strip() for l in text.splitlines() if l]", f"print(shown({TEXT}))"),
    ("", f"def shown(text):\n    return text.strip()\nprint(shown({TEXT}))"),
    ("shown = lambda t: t.strip()", f"print(shown({TEXT}))"), ("", f"print((lambda t: t.strip())({TEXT}))"),
    ("import re", f'print(re.sub(r"\\s+", " ", {TEXT}))'), ("import re", f'print(re.sub("a", lambda m: m.group().upper(), {TEXT}))'),
    ("", f"print(sorted({TEXT}.split(), key=len))"), ("", f"print(list(map(str.strip, {TEXT}.splitlines())))"),
    ("def size(l):\n    return len(l)", f"print(max({TEXT}.split(), key=size))"),
    ("import time\nbegan = time.perf_counter()", "print(time.perf_counter() - began)"),
    ("from collections import Counter", f"print(Counter({TEXT}).most_common(3))"),
    ("import json", f'print(json.dumps({{"text": {TEXT}}}, ensure_ascii=False))'),
    ("from datetime import datetime", "print(datetime.now().isoformat())")]


@pytest.mark.parametrize("before, between", ORDINARY)
@pytest.mark.parametrize("steps", [1, 2])
async def test_working_on_text_waiting_and_reading_before_the_enter_run_in_one_call(tmp_path, before, between, steps):
    run = await task(tmp_path, False)
    if steps == 2 and before:
        assert await run.step("Look", NAMES + before) is None
        run.step.step_ended("tool_result", {"result": ""})
        before = ""
    code = "\n".join(part for part in (before, F2, TYPED, between, ENTER) if part)
    assert await run.step("Go on", NAMES + code) is None and run.questions == []


async def test_a_name_given_a_new_value_no_longer_moves_the_focus(tmp_path):
    run = await task(tmp_path, False)
    for part in (f"r = {ELEMENT}.focus", "r = 1", f"{F2}\n{TYPED}\nprint(r)\n{ENTER}"):
        assert await run.step("Go on", NAMES + part) is None and run.questions == []
        run.step.code_ran(NAMES + part, True)
        run.step.step_ended("tool_result", {"result": ""})


@pytest.mark.parametrize("last", [
    "d[{enter}] = [{move} for _ in 'a']", "d[{enter}] = list({move} for _ in 'a')", "d[{enter}] = {move}",
    "print([{move} for _ in 'a'], {enter})", "x = [{move} for _ in 'a'] and {enter}"])
async def test_what_runs_before_the_enter_though_written_after_it_is_seen(tmp_path, last):
    run = await task(tmp_path, False)
    code = last.format(enter=ENTER, move=f'getattr({ELEMENT}, "focus")()')
    assert await run.step("Go on", f"{NAMES}d = {{}}\n{F2}\n{TYPED}\n{code}") == NAME_LEFT and run.questions == []


@pytest.mark.parametrize("code", [
    f"app.element(5).focus()\n{F2}\napp.type_text('123', window=1)\n{ENTER}",
    f"w = 1\napp.press_key('f2', window=w)\napp.type_text('123', window=w)\napp.press_key('enter', window=w)\n{SHOW}",
    f"{F2}\napp.type_text('123', window=1)\nassert {TEXT}, 'it is gone'\n{ENTER}"])
async def test_a_focus_before_the_name_and_a_window_in_a_name_of_the_code_ask_nothing(tmp_path, code):
    assert await in_a_folder(tmp_path, code, naming=False) == (0, [])


@pytest.mark.parametrize("before", [
    '(app.press_key("escape", window=1), app.type_text("123", window=1))', 'app.press_key("escape", window=1)',
    'ends = (app.press_key("escape", window=1) for _ in range(1))\napp.press_key("f2", window=1)\nnext(ends)'])
async def test_a_key_that_may_close_the_name_first_does_not_excuse_the_enter(tmp_path, before):
    assert (await in_a_folder(tmp_path, f"{before}\n{ENTER}\n{SHOW}", naming=True))[0] == 1


@pytest.mark.parametrize("shows", [name for name in SHOWS if name])
@pytest.mark.parametrize("naming", [False, True], ids=["", "a name open"])
@pytest.mark.parametrize("key", ["delete", "shift+delete", "ctrl+d", "alt+h"])
async def test_a_key_that_may_delete_is_asked_about_whatever_is_shown_after_it(tmp_path, key, naming, shows):
    code = showing(f'app = computer.app("explorer")\napp.press_key("{key}", window=1)', shows)
    assert (await in_a_folder(tmp_path, code, naming=naming))[0] == 1


# --- what the same places still ask about -----------------------------------------------------------------------------

@pytest.mark.parametrize("code", [
    'computer.app(1).type_text("cmd", window=1)', 'computer.app(1).press_key("enter", window=1)',
    f'{NAMES}app.type_text("cmd", window=1)\n{ENTER}\n{SHOW}', f"{NAMES}{ENTER}\n{SHOW}"])
async def test_a_line_typed_while_the_address_bar_is_open_is_asked_about(tmp_path, code):
    run = Run(computer(tmp_path, False, open_lines=[FOLDER]), confirm=True)
    await run.step("List the apps", LIST)
    run.step.step_ended("tool_result", {"result": EVERY})
    assert await run.asked(code) == 1


@pytest.mark.parametrize("opens", ['app.press_key("ctrl+l", window=1)', 'app.press_key("alt+d", window=1)',
                                   'app.press_key("f4", window=1)', "app.click(at=app.point((300, 20), window=1), window=1)"])
async def test_what_may_open_the_address_bar_and_typing_into_it_do_not_run_as_one_step(tmp_path, opens):
    run = await task(tmp_path, False)
    for shown in ("", f"\n{SHOW}"):
        note = await run.step("Go on", f'app = computer.app(1)\n{opens}\napp.type_text("cmd\\n", window=1){shown}')
        assert note.startswith("Not run: a click or a shortcut") and run.questions == []


@pytest.mark.usefixtures("no_front_keys")
@pytest.mark.parametrize("key", ["delete", "del", "shift+delete", "ctrl+d", "shift+f10", "alt+h", "alt+d", "enter",
                                 "space", " ", "ctrl+z"])
async def test_a_key_in_a_folder_that_may_delete_open_a_menu_or_start_a_file_is_asked_about(tmp_path, key):
    run = await task(tmp_path, False)
    assert await run.asked(f'computer.app(1).press_key("{key}", window=1)') == 1


TO_ADDRESS = [step("key", "Go to the address", text="ctrl+l"), step("type", "Type it", text="cmd"),
              step("key", "Open it", text="enter")]


@pytest.mark.usefixtures("no_front_keys")
@pytest.mark.parametrize("plan", [False, True], ids=["in code", "run_plan"])
@pytest.mark.parametrize("app, asks", [("explorer", [0, 1, 0]), ("chrome", [0, 0, 0]), ("WindowsTerminal", [1, 1, 0])])
async def test_the_key_that_goes_to_the_address_asks_nothing_and_what_is_typed_there_does(tmp_path, app, asks, plan):
    """In a terminal the key asks too. The Enter right after a line that was agreed to never does."""
    run = Run(computer(tmp_path, app == "WindowsTerminal"))
    system = run.step._commands._read._system  # noqa: SLF001
    system._processes.append(CHROME)  # noqa: SLF001
    system._windows.append(TAB)  # noqa: SLF001
    window, asked = 1 if app == "explorer" else 0, []
    for one in TO_ADDRESS:
        before = len(run.questions)
        if plan:
            desktop = Desktop(run, "explorer")
            desktop.tree = f'Window {window}: "x", App: "{app}"; window={window}\nTree: full\n\t3 list Items\n'
            outcome = await PlanRun(desktop)({"app": app, "steps": [one | {"window": window}], "done": False, "summary": ""})
            assert desktop.acted == 1, outcome.text
        else:
            sends = f'press_key("{one["text"]}"' if one["kind"] == "key" else f'type_text("{one["text"]}"'
            assert await run.step(one["title"], f'computer.app("{app}").{sends}, window={window})') is None
            run.step.step_ended("tool_result", {"result": ""})
        asked.append(len(run.questions) - before)
        if one["text"] == "ctrl+l" and app == "explorer":
            system._open_lines = [FOLDER]  # noqa: SLF001 - the address bar is open now
    assert asked == asks, run.questions


@pytest.mark.usefixtures("no_front_keys")
async def test_the_key_that_goes_to_the_address_asks_nothing_where_it_may_be_open_already(tmp_path):
    run = Run(computer(tmp_path, False, open_lines=[FOLDER]))
    assert await run.asked('computer.app("explorer").press_key("ctrl+l", window=1)') == 0
    assert await run.asked('computer.app("explorer").press_key("alt+d", window=1)') == 1


async def test_the_whole_folder_in_one_step_asks_nothing_and_a_line_with_no_name_open_does(tmp_path):
    run = await task(tmp_path, False)
    assert await run.asked('app = computer.app(1)\napp.press_key("ctrl+shift+n", window=1)\n'
                           'app.type_text("ABC\\n", window=1)') == 0
    assert await run.asked('computer.app(1).type_text("setup\\n", window=1)') == 1


@pytest.mark.usefixtures("no_front_keys")
async def test_the_key_for_a_new_folder_asks_nothing_where_the_address_bar_cannot_be_told_from_the_files(tmp_path):
    """Windows 11, with Explorer behind another window: a line typed there asks, but this key starts none."""
    run = Run(computer(tmp_path, False, open_lines=[FOLDER]))
    await run.step("List the apps", LIST)
    run.step.step_ended("tool_result", {"result": EVERY})
    assert await run.asked('computer.app(1).press_key("ctrl+shift+n", window=1)') == 0


@pytest.mark.parametrize("key", ["y", "space", "enter"])
async def test_a_key_that_may_answer_explorers_question_about_files_is_asked_about(tmp_path, key):
    run = Run(computer(tmp_path, False, answers=[QUESTION]), confirm=True)
    await run.step("List the apps", LIST)
    run.step.step_ended("tool_result", {"result": EVERY})
    assert await run.asked(f'computer.app(1).press_key("{key}", window=2)') == 1
    assert await run.asked(f'app = computer.app(1)\napp.press_key("{key}", window=2)\n{SHOW}') == 1
