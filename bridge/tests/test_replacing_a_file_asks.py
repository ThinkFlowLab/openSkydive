"""An app's question whether to replace a file, over Windows' own dialog that saves it, is answered only once the person
said yes: whatever its buttons say, however it is answered. Made-up processes and windows."""

from types import SimpleNamespace

import pytest

from openskydive_bridge.plan_runner import PlanRun, Reply
from openskydive_bridge.runs_commands import MAY_ASK
from openskydive_bridge.runs_commands_windows import Process, System, Window, WindowsApps

from .test_harmless_asks import Run
from .test_runs_commands_windows import CONSOLE, DESKTOP, EXPLORER, NOTE, NOTEPAD, Fake

SAVE_AS = Window(301, NOTEPAD.pid, "#32770", "另存为")
OTHER = Process(70, 10, "chrome.exe")
PAGE = Window(700, OTHER.pid, "Chrome_WidgetWin_1", "Shop - Google Chrome")
SHELL = [Process(50, 10, "powershell.exe")], [Window(500, 50, "ConsoleWindowClass", "Build")]
BOXES = {  # the window's title, what it says, the button that replaces the file, the one that does not
    "zh": ("确认另存为", "a.txt 已存在。要替换它吗?", "是(Y)", "否(N)"),
    "en": ("Confirm Save As", "a.txt already exists. Do you want to replace it?", "Yes", "No"),
    "OK": ("保存", "a.txt 已存在，是否继续?", "确定", "取消"),
    "Replace": ("保存", "a.txt 已存在。", "替换(R)", "取消"),
    "Overwrite": ("保存", "a.txt 已存在。", "覆盖(R)", "取消"),
    "Save Anyway": ("Save", "a.txt already exists.", "Save Anyway", "Cancel"),
}
ANSWERS = {  # every way to say yes
    "by number": 'app.element(7).click()',
    "by name": 'app.element("{yes}").click()',
    "at a point": 'app.click(at=app.point((500, 400), window=2), window=2)',
    "Enter": 'app.press_key("enter", window=2)',
    "Enter on the button": 'app.element(7).press_key("enter")',
    "Space": 'app.press_key("space", window=2)',
    "Alt+Y": 'app.press_key("alt+y", window=2)',
    "Y": 'app.press_key("y", window=2)',
    "Y typed": 'app.type_text("y", window=2)',
    "a key the code does not show": 'app.press_key(str(app.read(window=2)), window=2)',
    "to its main window": 'app.press_key("enter", window=0)',
}
APP = 'app = computer.app("notepad")\n'


def tree(box):
    title, says, yes, no = BOXES[box]
    return ('Window 0: "无标题 - 记事本", App: "notepad"; window=0\nTree: full\n\t3 document 文本编辑器\n'
            f'Window 2: "{title}", App: "notepad"; window=2\nTree: full\n\t2 text {says}\n\t7 button {yes}\n\t9 button {no}\n')


def computer(folder, box=None, file="a.txt", saving=True, terminal=False):
    over = [Window(302, NOTEPAD.pid, "#32770", BOXES[box][0])] if box else []
    more = SHELL if terminal else ([], [])
    fake = Fake(folder, [EXPLORER, NOTEPAD, OTHER, *more[0]],
                [DESKTOP, NOTE, PAGE, *([SAVE_AS] if saving else []), *over, *more[1]], (over or [NOTE])[0],
                kinds={"powershell.exe": CONSOLE})
    fake.file_dialogs = [SAVE_AS] if saving else []
    fake.asks_over = dict.fromkeys(over, file) if saving else {}
    return WindowsApps(fake, [])


def showing(folder, box=None, **more):
    run = Run(computer(folder, box, **more))
    if box:
        run.step.saw(tree(box))
    return run


@pytest.mark.parametrize("answer", ANSWERS)
@pytest.mark.parametrize("box, terminal", [*((box, False) for box in BOXES), ("zh", True)])
async def test_every_way_to_replace_the_file_asks_once(tmp_path, box, answer, terminal):
    run = showing(tmp_path, box, terminal=terminal)
    assert await run.step("Go on", APP + ANSWERS[answer].replace("{yes}", BOXES[box][2])) is None
    assert len(run.questions) == 1, run.questions
    assert "a.txt" in run.questions[0] and "notepad" in run.questions[0].casefold()


@pytest.mark.parametrize("code", ['for _ in range(2):\n    app.press_key("enter", window=2)', 'computer.press_key("enter")'],
                         ids=["again and again", "to whatever is in front"])
async def test_an_answer_that_does_not_say_what_it_answers_is_not_run(tmp_path, code):
    run = showing(tmp_path, "zh")
    assert "Not run" in await run.step("Go on", APP + code) and run.questions == []


@pytest.mark.parametrize("step", [{"kind": "key", "text": "enter", "window": 2}, {"kind": "key", "text": "alt+y", "window": 2},
                                  {"kind": "click", "element": 7, "label": "是(Y)"}], ids=lambda step: step["kind"])
async def test_through_run_plan_it_asks_once_too(tmp_path, step):
    run = showing(tmp_path, "zh")

    class Desktop:
        acted = 0

        async def act(self, title, code, *, risky=False, ready=None):
            if (note := await run.step(title, code, risky=risky)) is not None:
                return note
            if ready is not None:
                await ready()
            self.acted += 1
            return Reply(True, "ok")

        async def read(self, code):
            return Reply(True, 'App: "notepad".\nWindow 0: "无标题 - 记事本" (main); window=0\n'
                         'Window 2: "确认另存为" (current, modal, parent=0); window=2\nTree: full\n' + tree("zh").split("Tree: full\n")[2])

    desktop = Desktop()
    outcome = await PlanRun(desktop)({"app": "notepad", "steps": [
        {"title": "Go on", "expect": {"kind": "none"}, **step}], "done": False, "summary": ""})
    assert (len(run.questions), desktop.acted) == (1, 1), (run.questions, outcome.text)


@pytest.mark.parametrize("title", ["点击“是”覆盖已有文件", "Overwrite a.txt", "确认替换 a.txt"])
async def test_a_title_that_says_so_asks_once_and_not_twice(tmp_path, title):
    run = showing(tmp_path, "zh")
    assert await run.step(title, APP + ANSWERS["by number"]) is None and len(run.questions) == 1, run.questions


async def test_it_asks_with_questions_turned_off_too(tmp_path):
    """As a terminal does: see test_harmless_asks.py."""
    run = Run(computer(tmp_path, "zh"), confirm=False)
    run.step.saw(tree("zh"))
    assert await run.asked(APP + ANSWERS["Enter"]) == 1


async def test_the_question_says_so_without_the_name_where_it_cannot_be_read(tmp_path):
    run = showing(tmp_path, "zh", file="")
    await run.step("Go on", APP + ANSWERS["Enter"])
    assert "may replace a file" in run.questions[0]


@pytest.mark.parametrize("code", ['app.press_key("escape", window=2)', 'app.press_key("esc", window=2)',
                                  'print(app.read(window=2))'])
async def test_taking_the_question_back_or_reading_it_does_not_ask(tmp_path, code):
    run = showing(tmp_path, "zh")
    assert await run.step("Go on", APP + code) is None and run.questions == []


@pytest.mark.parametrize("code", ['computer.app("chrome").press_key("ctrl+t", window=0)',
                                  'computer.app("chrome").type_text("a", window=0)'])
async def test_another_app_is_not_asked_about_meanwhile(tmp_path, code):
    run = showing(tmp_path, "zh")
    assert await run.step("Go on", code) is None and run.questions == []


@pytest.mark.parametrize("saving, code", [
    (True, 'app.press_key("ctrl+a", window=1)\napp.type_text("a.txt", window=1)\napp.press_key("enter", window=1)'),
    (True, 'app.type_text("a.txt\\n", window=1)'),
    (False, 'app.press_key("ctrl+s", window=0)\napp.type_text("a.txt", window=1)\napp.press_key("enter", window=1)'),
    (False, 'app.type_text("a", window=0)\napp.press_key("enter", window=0)\napp.type_text("b", window=0)'),
    (False, 'app.type_text("a", window=0)\napp.press_key("enter", window=0)\napp.press_key("ctrl+s", window=0)'),
])
async def test_saving_and_writing_ask_nothing(tmp_path, saving, code):
    run = showing(tmp_path, saving=saving)
    assert await run.step("Save it", APP + code) is None and run.questions == []


@pytest.mark.parametrize("then", ['app.press_key("enter", window=2)', 'app.type_text("y", window=2)', 'app.element(7).click()',
                                  'app.press_key("alt+y", window=2)', 'computer.press_key("enter")'])
@pytest.mark.parametrize("saving, save", [
    (True, 'app.press_key("enter", window=1)'), (True, 'app.element(6).click()'), (True, 'app.press_key("alt+s", window=1)'),
    (True, 'app.type_text("a.txt\\n", window=1)'),
    (False, 'app.press_key("ctrl+s", window=0)\napp.type_text("a.txt", window=1)\napp.press_key("enter", window=1)'),
])
async def test_an_answer_in_the_call_that_saves_is_not_run(tmp_path, saving, save, then):
    """The question is not there yet when this call is judged, so it could be answered unseen."""
    run = showing(tmp_path, saving=saving)
    note = await run.step("Save it", f"{APP}{save}\n{then}")
    assert note is not None and run.questions == []
    assert MAY_ASK in note or "computer." in then and "Not run" in note


async def test_a_loop_that_saves_and_answers_is_not_run(tmp_path):
    run = showing(tmp_path)
    note = await run.step("Save it", APP + 'for _ in range(2):\n    app.press_key("enter", window=1)')
    assert MAY_ASK in note and run.questions == []


async def test_after_the_dialog_is_gone_nothing_asks(tmp_path):
    run = showing(tmp_path, saving=False)
    assert await run.step("Write", APP + 'app.press_key("enter", window=0)') is None and run.questions == []


# --- which window is such a question -----------------------------------------------------------------------------------

SAVES, APP_WINDOW, BOX = 1, 2, 3
SAVE_PARTS = {10: ("DUIViewWndClassName", 0, ""), 11: ("Edit", 1001, "D:\\work\\a.txt"), 12: ("Edit", 7, "search")}
# As Windows 10 has them: its buttons have no numbers of their own there.
YES_NO = {20: ("DirectUIHWND", 0, ""), 21: ("Button", 0, "是(&Y)"), 22: ("Button", 0, "否(&N)")}


def windows(owner=SAVES, buttons=YES_NO, dialog=SAVE_PARTS, kind="#32770"):
    """Windows' own calls, for the app's window, its dialog that saves and a box over one of them."""
    system = System.__new__(System)
    parts = {SAVES: dialog, APP_WINDOW: {}, BOX: buttons}
    known = {part: about for inside in parts.values() for part, about in inside.items()}
    tops = {SAVES: "#32770", APP_WINDOW: "Notepad", BOX: kind}

    def text(field, message, size, buffer, *_):
        buffer.value = known[field][2]
        return 1

    system._user = SimpleNamespace(
        GetWindow=lambda handle, which: owner if handle == BOX else APP_WINDOW, IsWindowVisible=lambda handle: True,
        GetDlgCtrlID=lambda part: known[part][1], GetParent=lambda part: SAVES, SendMessageTimeoutW=text)
    system._parts_in = lambda handle: list(parts[handle])
    system._kind = lambda handle: tops.get(handle) or known[handle][0]
    system._window = lambda handle: Window(handle, 20, tops[handle], "")
    return system, Window(BOX, 20, kind, "")


@pytest.mark.parametrize("more, file", [
    ({}, "a.txt"),
    ({"buttons": {}}, "a.txt"),  # it draws them itself: they cannot be counted
    ({"dialog": {10: ("SHELLDLL_DefView", 0, "")}}, ""),  # the name cannot be read
    ({"owner": APP_WINDOW}, None),  # whether to save before it closes, say
    ({"owner": 0}, None),
    ({"buttons": {20: ("DirectUIHWND", 0, ""), 21: ("Button", 0, "确定")}}, None),  # it only tells that the name is not valid
    ({"dialog": {11: ("Edit", 1001, "a.txt")}}, None),  # some other dialog of the app
])
def test_a_box_over_the_dialog_that_saves_is_such_a_question(more, file):
    system, box = windows(**more)
    assert system.asks_over_a_file(box) == file


def test_the_dialog_that_saves_is_no_such_question_itself():
    system, _ = windows()
    dialog = Window(SAVES, 20, "#32770", "")
    assert system.chooses_a_file(dialog) and system.asks_over_a_file(dialog) is None
