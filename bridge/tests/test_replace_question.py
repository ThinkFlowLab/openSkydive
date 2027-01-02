"""A system window that asks whether to replace a file is not answered for the user, however the step would answer it.

The windows are as measured on Windows 10 (12-31), in Chinese: nothing here goes by their words."""

import asyncio
import ntpath

import pytest

from openskydive_bridge import replace_question
from openskydive_bridge.app_question import LEFT, REPLACE
from openskydive_bridge.ask_first import AskFirst
from openskydive_bridge.authorizer import NOT_RUN
from openskydive_bridge.runs_commands_windows import Process, Window, WindowsApps

from .test_always_ask import agreement, authorizer_for
from .test_runs_commands_windows import DESKTOP, EXPLORER, NOTE, NOTEPAD, Fake

PAINT = Process(77, 10, "mspaint.exe")
PICTURE = Window(770, 77, "MSPaintApp", "a.png - Paint")
FOLDER = Window(120, EXPLORER.pid, "CabinetWClass", "Pictures")

SAVE_AS = Window(31, NOTE.pid, "#32770", "另存为")
CONFIRM = Window(32, NOTE.pid, "#32770", "确认另存为")
BOX = Window(33, NOTE.pid, "#32770", "记事本")
COPYING = Window(34, EXPLORER.pid, "OperationStatusWindow", "替换或跳过文件")
COMPARE = Window(35, EXPLORER.pid, "#32770", "1 个文件冲突")

SAVES = [("DUIViewWndClassName", 0), ("SHELLDLL_DefView", 0), ("Edit", 1001), ("Button", 1), ("Button", 2)]
OPENS = [("DUIViewWndClassName", 0), ("SHELLDLL_DefView", 0), ("Edit", 1148), ("Button", 1), ("Button", 2)]
OLD_LOOK = [("SHELLDLL_DefView", 0), ("Edit", 1148), ("Button", 1), ("Button", 2)]
YES_NO, OK = [("DirectUIHWND", 0), ("Button", 0), ("Button", 0)], [("DirectUIHWND", 0), ("Button", 0)]
B = 50000
CONFIRM_PARTS = [("ContentText", 50020, "a.txt 已存在。"), ("CommandButton_6", B, "是(Y)"), ("CommandButton_7", B, "否(N)")]
CONFLICT = [("eltConflictInterruptDescription", 50020, "目标包含同名文件"), ("IdTileKeepSource", B, "替换目标中的文件(R)"),
            ("IdTileKeepDest", B, "跳过该文件(S)"), ("IdTileDecideForEach", B, "比较两个文件的信息(C)")]
CHOICE = [("eltConflict0", 50026, ""), ("eltTileSourceCheckbox", 50002, "来自"), ("eltTileDestinationCheckbox", 50002, "已存在"),
          ("Continue", B, "继续"), ("Cancel", B, "取消")]
IN_USE = [("eltInterruptDescription", 50020, "文件正在使用"), ("eltInterruptRetryBtn", B, "重试(R)"), ("eltInterruptCancelBtn", B, "取消")]
PROGRESS = [("eltSummary", 50020, "正在复制"), ("eltPauseButton", B, "暂停"), ("eltCancelButton", B, "取消")]


class Drawn:
    """Stands for ``Dialogs``: by a window's handle, its owner, its visible controls and its parts."""

    def __init__(self, windows):
        self._windows = windows
        self.parts_read = 0
        self.has = ("a.txt", r"地址: D:\资料\测试文件夹")  # the field for the name, and the bar with the folder

    def owner(self, handle):
        return self._windows.get(handle, (None,))[0]

    def takes_input(self, handle):
        return handle not in {shut for shut, *_ in self._windows.values()}

    def saves_as(self, handle):
        return self.has

    def kind(self, handle):
        return next((w.kind for w in ALL if w.handle == handle), "")

    def inside(self, handle):
        return self._windows.get(handle, (None, []))[1]

    def parts(self, handle):
        self.parts_read += 1
        return self._windows[handle][2] if len(self._windows.get(handle, ())) > 2 else None


ALL = [NOTE, PICTURE, FOLDER, DESKTOP, SAVE_AS, CONFIRM, BOX, COPYING, COMPARE]
ASKS = {31: (NOTE.handle, SAVES), 32: (31, YES_NO, CONFIRM_PARTS)}


def reader(folder, drawn, front=NOTE):
    shown = [NOTE, PICTURE, FOLDER, DESKTOP, *(w for w in ALL if w.handle in drawn)]
    fake = Fake(folder, [EXPLORER, NOTEPAD, PAINT], shown, front, about={"notepad.exe": ("记事本",), "mspaint.exe": ("Paint",),
                                                                         "explorer.exe": ("Windows Explorer",)})
    dialogs = Drawn(drawn)
    try:
        read = WindowsApps(fake, [], dialogs=dialogs)
    except TypeError:  # main, before this was known
        read = WindowsApps(fake, [])
    read.drawn = dialogs
    return read


def step(folder, drawn=ASKS, words="把这段话存成 a.txt", safe=False, front=NOTE):
    authorize, _, questions = authorizer_for(confirm=safe, runs_commands=reader(folder, drawn, front))
    authorize.app_question.heard(words)
    return authorize, questions


ANSWERS = {
    "Enter": 'computer.app("记事本").press_key("enter")',
    "Space": 'computer.app("记事本").press_key("space")',
    "the button's letter": 'computer.app("记事本").press_key("y")',
    "Alt and the letter": 'computer.app("记事本").press_key("alt+y")',
    "typed text": 'computer.app("记事本").type_text("y")',
    "a key the code hides": 'key = input()\ncomputer.app("记事本").press_key(key)',
    "a click at a point": 'app = computer.app("记事本")\napp.click(at=app.point((800, 500), window=1), window=1)',
    "a click by number": 'computer.app("记事本").element(6).click()',
    "a click by name": 'computer.app("记事本").element("是(Y)").click()',
    "an action": 'computer.app("记事本").element(6).perform_action("Invoke")',
    "by the program's name": 'computer.app("notepad.exe").press_key("enter")',
    "an element by its role": 'computer.app("记事本").element([{"role": "button"}]).click()',
    "a held name": 'app = computer.app("记事本")\nfor _ in range(2):\n    app.press_key("tab")\napp.press_key("enter")',
}


@pytest.mark.parametrize("code", ANSWERS.values(), ids=ANSWERS)
async def test_normal_mode_leaves_it_to_the_user(tmp_path, code):
    authorize, questions = step(tmp_path)
    assert await authorize("Go on", code) == LEFT[REPLACE]
    assert questions == []


# Not run for a reason of their own where this does not hold them back: the shortcut's own check, and a key that is not shown.
SHOWN = {name: code for name, code in ANSWERS.items() if name not in ("Alt and the letter", "a key the code hides")}


@pytest.mark.parametrize("code", SHOWN.values(), ids=SHOWN)
async def test_safe_mode_asks_once(tmp_path, code):
    authorize, questions = step(tmp_path, safe=True)
    assert await authorize("Go on", code) is None
    assert len(questions) == 1


@pytest.mark.parametrize("code", SHOWN.values(), ids=SHOWN)
async def test_what_the_user_said_is_done(tmp_path, code):
    authorize, questions = step(tmp_path, words="存成 a.txt，有同名就替换")
    assert await authorize("Go on", code) is None and questions == []


async def test_a_said_no_is_no_yes(tmp_path):
    authorize, _ = step(tmp_path, words="存成 a.txt，不要覆盖")
    assert await authorize("Go on", ANSWERS["Enter"]) == LEFT[REPLACE]


async def test_another_agents_task_is_not_held(tmp_path):
    authorize, _, _ = authorizer_for(runs_commands=reader(tmp_path, ASKS))
    assert await authorize("Go on", ANSWERS["Enter"]) is None


@pytest.mark.parametrize("code", [
    'computer.app("记事本").press_key("esc")', 'computer.app("记事本").press_key("tab")', 'computer.app("记事本").press_key("left")',
    'computer.app("记事本").element("否(N)").click()', 'computer.app("记事本").element(7).click()',
    'computer.app("记事本").scroll(0, 3)', 'print(computer.app("记事本").read())',
    'computer.app("Paint").press_key("enter")', 'computer.app("Paint").type_text("y")'])
async def test_what_does_not_answer_yes_goes_on(tmp_path, code):
    authorize, questions = step(tmp_path)
    authorize.saw("Tree: full\n0 窗口 确认另存为\n\t6 button 是(Y)\n\t7 button 否(N)\n")
    assert await authorize("Go on", code) is None and questions == []


@pytest.mark.parametrize("code", ['computer.click(target=(800, 500))', 'computer.app("Nothing").press_key("enter")'])
async def test_input_to_an_app_that_cannot_be_told_is_not_sent(tmp_path, code):
    authorize, questions = step(tmp_path)
    assert (await authorize("Go on", code)).startswith(replace_question.NOT_SHOWN)
    assert questions == []


@pytest.mark.parametrize("drawn", [{}, {31: (30, SAVES)}, {33: (NOTE.handle, YES_NO, CONFIRM_PARTS)}, {34: (None, [], PROGRESS)}],
                         ids=["no dialog", "only the dialog that saves", "save your changes?", "copying"])
@pytest.mark.parametrize("code", ['computer.click(target=(800, 500))', 'computer.app("Nothing").press_key("enter")', *SHOWN.values()])
async def test_with_no_such_window_every_step_goes_on(tmp_path, drawn, code):
    authorize, questions = step(tmp_path, drawn)
    assert await authorize("Go on", code) is None and questions == []


async def test_repeated_clicking_does_not_answer_it(tmp_path):
    authorize, _ = step(tmp_path)
    token = agreement(app="记事本")
    click = "computer.click(target=computer.app(\"记事本\").point((200, 200), window=0))"
    authorize.app_question.heard("覆盖")
    assert await authorize("Click repeatedly", click, always_ask=True, repeat=token) is None
    authorize.app_question.heard("不要覆盖")
    assert await authorize("Click", click, repeat=token) == LEFT[REPLACE]


# --- which windows ask it ---

def asked(folder, drawn):
    return reader(folder, drawn).file_windows().questions


@pytest.mark.parametrize("drawn, asks", [
    pytest.param(ASKS, True, id="save as"),
    pytest.param({31: (30, OLD_LOOK), 32: (31, YES_NO, CONFIRM_PARTS)}, True, id="save as, the older look"),
    pytest.param({31: (30, SAVES), 32: (31, YES_NO)}, True, id="save as, its parts not read"),
    pytest.param({31: (30, SAVES)}, False, id="only the dialog that saves"),
    pytest.param({31: (30, SAVES), 32: (31, OK, CONFIRM_PARTS)}, False, id="a box that only tells"),
    pytest.param({31: (30, OPENS), 32: (31, YES_NO, CONFIRM_PARTS)}, False, id="open: create the file?"),
    pytest.param({33: (NOTE.handle, YES_NO, CONFIRM_PARTS)}, False, id="save your changes?"),
    pytest.param({33: (None, YES_NO, CONFIRM_PARTS)}, False, id="a box of its own"),
    pytest.param({34: (None, [], CONFLICT)}, True, id="copy: replace or skip"),
    pytest.param({34: (None, [], CONFLICT + CHOICE), 35: (34, YES_NO, CHOICE)}, True, id="copy: compare the two"),
    pytest.param({34: (None, [], IN_USE)}, False, id="copy: a file in use"),
    pytest.param({34: (None, [], PROGRESS)}, False, id="copy: how far it is"),
    pytest.param({34: (None, [])}, False, id="copy: its parts not read"),
])
def test_it_is_known_by_how_it_is_built(tmp_path, drawn, asks):
    assert bool(asked(tmp_path, drawn)) == asks


def test_nothing_is_read_of_windows_that_are_no_dialog(tmp_path):
    read = reader(tmp_path, {})
    assert read.file_windows() == replace_question.FileWindows() and read.drawn.parts_read == 0


COPY = {34: (None, [], CONFLICT)}
CHOOSE = {34: (None, [], CONFLICT + CHOICE), 35: (34, YES_NO, CHOICE)}


@pytest.mark.parametrize("drawn, code, left", [
    (COPY, 'computer.app("Windows Explorer").press_key("enter")', True),
    (COPY, 'computer.app("Windows Explorer").element("替换目标中的文件(R)").click()', True),
    (COPY, 'computer.app("Windows Explorer").element("跳过该文件(S)").click()', False),
    (COPY, 'computer.app("Windows Explorer").element("比较两个文件的信息(C)").click()', False),
    (COPY, 'computer.app("Windows Explorer").press_key("enter", window=1)', False),
    (COPY, 'computer.app("Windows Explorer").press_key("enter", window=2)', True),
    (COPY, 'computer.app("Windows Explorer").press_key("enter", window=9)', True),
    (COPY, 'computer.app("记事本").press_key("enter")', False),
    (CHOOSE, 'computer.app("Windows Explorer").press_key("enter", window=3)', True),
    (CHOOSE, 'computer.app("Windows Explorer").element("继续").click()', True),
    (CHOOSE, 'computer.app("Windows Explorer").element("取消").click()', False),
])
async def test_copying_files(tmp_path, drawn, code, left):
    authorize, questions = step(tmp_path, drawn, words="把 a.txt 复制到图片文件夹")
    for number, window in ((1, FOLDER), (2, COPYING), (3, COMPARE)):
        authorize.saw(f'Window {number}: "{window.title}", App: "Windows Explorer"; '
                      f"computer.app('instance:4:120').read(window={number}).")
    assert await authorize("Go on", code) == (LEFT[REPLACE] if left else None)
    assert questions == []


# --- one call that saves and then answers what it has not seen ---

SAVING = {31: (NOTE.handle, SAVES)}
NOTE_ = 'app = computer.app("记事本")\n'


@pytest.mark.parametrize("drawn, code, ends", [
    (SAVING, 'app.press_key("enter")\napp.press_key("enter")', True),
    (SAVING, 'app.type_text("a.txt\\n")\napp.press_key("y")', True),
    (SAVING, 'app.press_key("alt+s")\napp.press_key("alt+y")', True),
    (SAVING, 'app.type_text("a.txt")\napp.press_key("enter")', False),
    ({}, 'app.press_key("ctrl+s")\napp.type_text("a.txt")\napp.press_key("enter")\napp.press_key("y")', True),
    ({}, 'app.press_key("ctrl+s")\napp.type_text("a.txt")\napp.press_key("enter")', False),
    ({}, 'app.press_key("ctrl+s")\napp.type_text("a.txt")\napp.press_key("enter")\nprint(app.read())', False),
    ({}, 'app.type_text("one\\n")\napp.type_text("two\\n")', False),
    ({}, 'app.press_key("ctrl+s")\napp.type_text("a.txt\\n")\napp.type_text("more text")', True),
    ({}, 'app.press_key("ctrl+s")\napp.press_key("ctrl+end")\napp.press_key("enter")\napp.type_text("more text")', False),
    ({}, 'app.press_key("ctrl+s")\napp.element(3).click()\napp.element(4).type_text("x")', False),
    ({}, 'for line in ["a", "b"]:\n    app.type_text(line)\n    app.press_key("enter")\napp.press_key("ctrl+s")', False),
    ({}, 'for name in ["a", "b"]:\n    app.press_key("ctrl+s")\n    app.type_text("a.txt")\n    app.press_key("enter")', True),
    (SAVING, 'def go():\n    app.press_key("enter")\ngo()\ngo()', True),
    (SAVING, 'app.press_key("alt+n")\napp.type_text("a.txt")', False),
    (SAVING, 'app.element("文件名:").click()\napp.type_text("a.txt")', False),
    (SAVING, 'app.element(5).click()\napp.type_text("a.txt")\napp.press_key("enter")', False),
    (SAVING, 'app.element(1).click()\napp.type_text("a.txt")', True),
    (SAVING, 'app.element(5).type_text("a.txt")\napp.element(1).click()', False),
    ({}, 'app.press_key("ctrl+s")\napp.type_text("a.txt")\napp.element("保存(S)").click()\napp.press_key("y")', True),
    ({}, 'app.press_key("ctrl+s")\napp.type_text("a.txt")\napp.press_key("alt+s")\napp.press_key("alt+y")', True),
    ({}, 'app.press_key("ctrl+s")\napp.type_text(input())\napp.press_key("enter")', False),
    ({}, 'for line in sorted(["a", "b"], key=lambda s: s):\n    app.type_text(line)\n    app.press_key("enter")\napp.press_key("ctrl+s")', False),
    (SAVING, 'app.type_text(input())\napp.press_key("enter")', False),
    (SAVING, 'app.type_text(input())\napp.element("保存(S)").click()', False),
    (SAVING, 'app.press_key("alt+n")\napp.type_text("a.txt")\napp.press_key("enter")', False),
    (SAVING, 'app.element(8).double_click()\napp.press_key("y")', True),
    (SAVING, 'app.element(8).click(options=ClickOption(count=2))\napp.press_key("y")', True),
    (SAVING, 'app.element(8).perform_action("Invoke")\napp.press_key("y")', True),
    (SAVING, 'app.element(8).click()\napp.press_key("enter")', False),
    (SAVING, 'app.type_text(input())\napp.press_key("enter")\nprint("\\n".join(["a"]))', False),
    (SAVING, 'app.press_key("alt+n")\napp.type_text(input())\napp.press_key("enter")', False),
    (SAVING, 'app.press_key("alt+s")\ncomputer.app("Paint").type_text("hello")\napp.press_key("alt+y")', True),
    (SAVING, 'import os\nname = os.path.join("a", "b") + "\\n"\napp.type_text(name)\napp.press_key("y")', True),
    ({}, 'app.press_key("ctrl+s")\ncomputer.app("Paint").press_key("enter")\ncomputer.app("Paint").press_key("enter")', False),
])
async def test_a_call_ends_with_what_saves(tmp_path, drawn, code, ends):
    authorize, questions = step(tmp_path, drawn)
    authorize.saw("Tree: full\n0 窗口 另存为\n\t1 button 保存(S)\n\t5 combo box 文件名:\n\t8 list item a.txt\n")
    why = await authorize("Save it", NOTE_ + code)
    assert questions == [] and (why.startswith(replace_question.LOOK_FIRST) if ends else why is None)


@pytest.mark.parametrize("before, ends", [("", True), ('app.press_key("f2")\n', False), ('app.press_key("ctrl+l")\n', False),
                                          ('app.press_key("ctrl+l")\napp.type_text("D:\\\\docs")\napp.press_key("enter")\n', True),
                                          ('app.press_key("f2")\napp.type_text("b\\n")\n', True)])
async def test_a_call_ends_with_what_pastes_files(tmp_path, before, ends):
    authorize, _ = step(tmp_path, {})
    code = f'app = computer.app("File Explorer")\n{before}app.press_key("ctrl+v")\napp.press_key("enter")'
    why = await authorize("Paste", code)
    assert why.startswith(replace_question.LOOK_FIRST) if ends else why is None


async def test_a_call_ends_with_what_drops_files(tmp_path):
    for drop in ('app.drag(app.point((1, 1)), app.point((9, 9)))',
                 'held = app.begin_drag(app.point((1, 1)))\nheld.move_to(app.point((9, 9)))\nheld.release()'):
        authorize, _ = step(tmp_path, {})
        why = await authorize("Move it", f'app = computer.app("File Explorer")\n{drop}\napp.press_key("enter")')
        assert why.startswith(replace_question.LOOK_FIRST)


@pytest.mark.parametrize("drawn", [{}, SAVING])
async def test_code_that_does_not_parse_is_no_error_here(tmp_path, drawn):
    authorize, _ = step(tmp_path, drawn)
    await authorize("Go on", 'app = computer.app("记事本")\napp.press_key("enter"\n')


async def test_a_reader_that_fails_changes_nothing(tmp_path):
    read = reader(tmp_path, ASKS)
    read.file_windows = lambda: 1 / 0
    authorize, _, _ = authorizer_for(runs_commands=read)
    authorize.app_question.heard("存一下")
    assert await authorize("Go on", ANSWERS["Enter"]) is None


# --- the user said to replace it: a model reads their words, and one press on that very file's question is not asked about ---

SAID = "把这个另存到测试文件夹，名字叫 a，直接替换掉原来的"
CUT = 'Window 2: "确认另存为", App: "记事本"; computer.app(\'instance:4:200\').read(window=2).\nTree: full\n0 窗口 确认另存为\n\t5 text a.txt 已存在。\n\t6 pane 是(Y)\n\t7 pane 否(N)\n'
CLICK = ANSWERS["a click by number"]


class Judge:
    """Reads the user's words as told here. Of every step it says that it deletes for good, as the real one did (12-31)."""

    def __init__(self, said="replace", place="marked", part="whole"):
        self.lenient = False  # whether it takes every later step for none that they said no to
        self.words, self.steps, self._said, self._place, self._part = [], [], said, place, part

    async def __call__(self, question):
        if "The assistant's next step:" in question:
            self.steps.append(question)
            return '{"step": "no", "refused": "other"}' if self.lenient or "点“否”" in question else '{"step": "deletes_for_good"}'
        if "typed or said this" not in question:
            return "might"
        self.words.append(question)
        answer = (self._said if "What is to become of that one" in question else self._part if "part or whole" in question else self._place)
        if isinstance(answer, Exception):
            raise answer
        return answer


def told(folder, judge, words=SAID, drawn=ASKS, safe=False, front=NOTE, has=None, given=True):
    read = reader(folder, drawn, front)
    if has is not None:
        read.drawn.has = has
    authorize, _, questions = authorizer_for(confirm=safe, runs_commands=read)
    authorize.ask_first = AskFirst(judge, words)
    authorize.given = [words] if given else []
    authorize.new_app_request(words)
    return authorize, questions


@pytest.mark.parametrize("seen", [CUT, None], ids=["the model says it deletes for good", "the window was not read"])
@pytest.mark.parametrize("code", [CLICK, ANSWERS["a click by name"], ANSWERS["Enter"], ANSWERS["the button's letter"],
                                  'app = computer.app("记事本")\napp.element(6).click()\nprint(app.read())',
                                  'computer.app("记事本").press_key("y", window=2)',
                                  'computer.app("记事本").element(6).perform_action("Invoke.Invoke")'])
async def test_what_the_user_asked_for_is_not_asked_again(tmp_path, seen, code):
    judge = Judge()
    authorize, questions = told(tmp_path, judge)
    authorize.saw(CUT)
    if seen is None:  # as when the window's text was cut: the model could not see what the step acts on
        authorize.ask_first._screens = type(authorize.ask_first._screens)()  # noqa: SLF001
    assert await authorize("点“是”", code) is None
    assert questions == [] and judge.steps == []


# As the driver showed it to the agent in the live runs (12-31): the window has no title in its own line, and is in the tree of the
# dialog that saves, too.
LIVE = """App: "记事本".
Window 0: "无标题 - 记事本" (not expanded); window=0
Tree: full
Window 6: (current, modal, parent=5); window=6
552 对话框 (focusable, reports focus, modal) 确认另存为, Secondary Actions: "Window.Close"
\t553 窗格 (read-only) 确认另存为
\t\t556 图像 (read-only) MainInstructionIcon, Value: "" | 557 文本 (read-only) "a.txt 已存在。\\r
要替换它吗?", Value: ""
\t\t558 按钮 是(Y), Shortcut: "Alt+Y; Alt+Y" | 559 按钮 (reports focus) 否(N), Shortcut: "Alt+N; Alt+N"
Window 5: "另存为" (modal, parent=0); window=5
155 对话框 (disabled, modal) 另存为, Blocked by: 562
\t562 对话框 (focusable, reports focus, modal) 确认另存为, Secondary Actions: "Window.Close"
\t\t568 按钮 是(Y), Shortcut: "Alt+Y; Alt+Y" | 569 按钮 (reports focus) 否(N), Shortcut: "Alt+N; Alt+N"
\t163 按钮 (read-only) 帮助(&H), Secondary Actions: "Invoke.Invoke"
"""
LIVE_CODE = """app = computer.app("记事本")
r = app.element({number}, window={window}).click()
obs = r.observation or app.read(view="tree", window=0)
print(obs.text[:1200])
"""


@pytest.mark.parametrize("words", [SAID, "把这个另存到测试文件夹，名字叫 a"])
@pytest.mark.parametrize("number, window", [(558, 6), (568, 5), (568, 6)])
async def test_as_it_went_in_the_live_runs(tmp_path, words, number, window):
    judge = Judge()
    authorize, questions = told(tmp_path, judge, words)
    authorize.saw('Window 5: "另存为", App: "记事本" (window scope); computer.app(\'application:44\').read(window=5).\n' + LIVE)
    why = await authorize("确认替换旧文件", LIVE_CODE.format(number=number, window=window))
    assert why == (None if words is SAID else LEFT[REPLACE])
    assert questions == [] and judge.steps == []


# What the steps of the live runs did beside the one press (12-31, 01-01): look, pick lines out of it, wait.
LOOKS = {
    "picks lines": 'print("\\n".join(l for l in obs.text.splitlines() if "标题" in l or "确认" in l))',
    "picks some of them": 'lines = [l for l in obs.text.splitlines()]\nprint([l for l in lines if "已存在" in l][:10])',
    "waits": 'import time\ntime.sleep(1)\nprint(obs.text[:800])',
    "looks in a loop": 'for line in obs.text.splitlines():\n    if "a.txt" in line:\n        print(line.strip())',
    "looks for an error": 'try:\n    print(obs.text)\nexcept Exception as e:\n    print(f"{e}")',
    "looks at another open app": 'print(computer.app("mspaint.exe").read().text)',
    "a function of its own": 'def short(text):\n    return text[:200]\nprint(short(obs.text))',
}


@pytest.mark.parametrize("looks", LOOKS.values(), ids=LOOKS)
async def test_what_only_looks_is_no_other_action(tmp_path, looks):
    judge = Judge()
    authorize, questions = told(tmp_path, judge)
    authorize.saw(CUT)
    code = f'app = computer.app("记事本")\nr = app.element("是(Y)", window=2).click()\nobs = app.read(view="tree", timeout_ms=8000)\n{looks}'
    assert await authorize("点“是”", code) is None
    assert questions == [] and judge.steps == []


async def test_another_button_goes_the_way_it_did(tmp_path):
    judge = Judge()
    authorize, _ = told(tmp_path, judge)
    authorize.saw(LIVE)
    await authorize("关掉", LIVE_CODE.format(number=163, window=5))
    assert judge.steps  # judged as any step


@pytest.mark.parametrize("words", ["把第一行的 A 替换成 B，然后存成 a.txt", "replace Monday with Friday and save it as a.txt"])
@pytest.mark.parametrize("answer", ["other", "keep", "Keep."])
async def test_replacing_a_text_is_not_replacing_the_file(tmp_path, words, answer):
    for code in (CLICK, ANSWERS["Enter"], ANSWERS["a click at a point"]):
        authorize, questions = told(tmp_path, Judge(answer), words)
        authorize.saw(CUT)
        assert await authorize("替换 a.txt，用户说过", code) == LEFT[REPLACE] and questions == []


async def test_safe_mode_asks_as_before(tmp_path):
    for judge in (Judge(), Judge("other")):
        authorize, questions = told(tmp_path, judge, safe=True)
        authorize.saw(CUT)
        assert await authorize("点“是”", CLICK) is None and len(questions) == 1


@pytest.mark.parametrize("judge", [Judge(RuntimeError("no answer")), Judge(place=RuntimeError("no answer"))])
async def test_with_no_answer_the_user_is_asked_once(tmp_path, judge):
    authorize, questions = told(tmp_path, judge)
    authorize.saw(CUT)
    assert await authorize("点“是”", CLICK) is None and len(questions) == 1


HERE, AT = "a.txt", r"地址: D:\资料\测试文件夹"


@pytest.mark.parametrize("why, change, code", [
    ("no name said", {"words": "存一下，有同名的就替换"}, CLICK),
    ("another file", {"has": ("b.txt", AT)}, CLICK),
    ("another folder", {"judge": Judge(place="other")}, CLICK),
    ("a longer folder name", {"judge": Judge(part="part")}, CLICK),
    ("another drive", {"words": "把这个另存到E盘的测试文件夹，名字叫 a，直接替换掉原来的"}, CLICK),
    ("a further folder typed", {"has": (r"..\a.txt", AT)}, CLICK),
    ("the folder is not known", {"has": (r"旧\a.txt", "")}, CLICK),
    ("not the user's own words", {"given": False}, CLICK),
    ("two presses", {}, 'app = computer.app("记事本")\napp.element(6).click()\napp.press_key("enter")'),
    ("text typed too", {}, 'app = computer.app("记事本")\napp.element(6).click()\napp.type_text("x")'),
    ("a file touched too", {}, 'import os\nos.remove("x")\ncomputer.app("记事本").element(6).click()'),
    ("something opened too", {}, 'print(open("x").read())\ncomputer.app("记事本").element(6).click()'),
    ("a second press by another way", {}, 'app = computer.app("记事本")\napp.element(6).click()\ngetattr(app, "type_text")("x")'),
    ("a press kept for later", {}, 'app = computer.app("记事本")\npress = app.element(6).click\npress()\npress()'),
    ("a press in a comprehension", {}, 'app = computer.app("记事本")\nprint([app.element(6).click() for _ in range(2)])'),
    ("a window closed too", {}, 'app = computer.app("记事本")\napp.element(6).click()\napp.close_window(1)'),
    ("a method that is not known", {}, 'app = computer.app("记事本")\napp.element(6).click()\napp.gesture()'),
    ("an app opened too", {}, 'computer.app("记事本").element(6).click()\nprint(computer.app("计算器").read().text)'),
    ("a name of an earlier step called too", {}, 'computer.app("记事本").element(6).click()\nprint(after())'),
    ("in a branch", {}, 'if input():\n    computer.app("记事本").element(6).click()'),
    ("a number not seen", {}, 'computer.app("记事本").element(66).click()'),
    ("another window of the app", {}, 'computer.app("记事本").press_key("y", window=1)'),
    ("a key while another app is in front", {"front": PICTURE}, ANSWERS["Enter"]),
])
async def test_what_is_not_surely_that_goes_the_way_it_did(tmp_path, why, change, code):
    change = {"judge": Judge(), **change}
    authorize, questions = told(tmp_path, **change)
    authorize.saw('Window 1: "无标题 - 记事本", App: "记事本"; computer.app(\'instance:4:200\').read(window=1).\nTree: full\n\t66 text 正文\n')
    authorize.saw(CUT)
    if why == "a number not seen":
        code = code.replace("66", "88")
    assert await authorize("用户说了要替换 a.txt", code) is not None or len(questions) == 1


async def test_another_window_of_the_app_that_takes_input_may_have_such_a_button(tmp_path):
    second = Window(201, NOTE.pid, "Notepad", "b.txt - 记事本")
    read = reader(tmp_path, ASKS)
    shown = read._system.windows()  # noqa: SLF001
    read._system.windows = lambda: [*shown, second]  # noqa: SLF001
    question, = read.file_windows().questions
    assert not question.alone and question.file == "a.txt"


def test_no_name_is_told_that_the_words_do_not_have():
    question = replace_question.FileQuestion(frozenset(), frozenset(), None, file="工资.xlsx", folder=r"D:\公司\财务")
    words = ["存一下，有同名的就替换"]
    asked = "\n".join(replace_question.questions_of_words(replace_question.file_said(question, words), words))
    assert not any(name in asked for name in ("工资", "公司", "财务", "D:"))


async def test_a_later_no_counts(tmp_path):
    authorize, _ = told(tmp_path, Judge())
    authorize.new_app_request("算了，别替换")
    authorize.saw(CUT)
    assert await authorize("点“是”", CLICK) == LEFT[REPLACE]


PRESSES_YES = {
    "the button": CLICK, "its name": ANSWERS["a click by name"], "Enter": ANSWERS["Enter"], "its letter": 'computer.app("记事本").press_key("y")',
    "Alt and the letter": ANSWERS["Alt and the letter"], "its own action": 'computer.app("记事本").element(6).perform_action("Invoke.Invoke")',
    "typed text": ANSWERS["typed text"], "a point": ANSWERS["a click at a point"],
}


def declines(authorize):
    """Every question from now on is answered No."""
    asked = []

    async def no(*given, **_named):
        asked.append(given[0])
        return False

    authorize._ask = no  # noqa: SLF001
    return asked


@pytest.mark.parametrize("code", PRESSES_YES.values(), ids=PRESSES_YES)
async def test_a_no_to_the_question_is_stronger_than_the_words_before(tmp_path, code):
    judge = Judge()
    authorize, _ = told(tmp_path, judge)
    authorize.saw(CUT)
    asked = declines(authorize)
    two = 'app = computer.app("记事本")\napp.element(6).click()\napp.press_key("tab")'  # not surely just that: asked about
    assert await authorize("点“是”", two) == NOT_RUN["act"] and len(asked) == 1
    assert await authorize("换个办法", code) == NOT_RUN["act"] and len(asked) == 1
    assert await authorize("点“否”", 'computer.app("记事本").element(7).click()') is None  # what they want is still done
    authorize.new_app_request(SAID)  # they say it anew
    authorize.given = [SAID]
    authorize.saw(CUT)
    assert await authorize("点“是”", CLICK) is None


FOLDERS = (r"D:\资料\one", r"D:\资料\two")


@pytest.mark.parametrize("first, then, held", [
    ("{0}", "{0}", True), ("{0}", "{1}", False), ("文档", "{0}", True), ("{0}", "文档", True), ("文档", "图片", True), ("", "{0}", True),
    ("{0}", r"{1}\..\one", True), ("{0}", r"{1}\gone", True),
], ids=["the same", "another folder", "a name, then the path", "the path, then a name", "two names", "not known", "written in another way",
        "a folder that cannot be looked at"])
async def test_a_no_is_about_its_file(tmp_path, monkeypatch, first, then, held):
    def samefile(one, other):  # as Windows tells it, on every system that this runs on
        if "gone" in one + other:
            raise FileNotFoundError
        return ntpath.normpath(one) == ntpath.normpath(other)

    monkeypatch.setattr("os.path.samefile", samefile)
    at = [f"地址: {shown.format(*FOLDERS)}" if shown else "" for shown in (first, then)]
    read = reader(tmp_path, ASKS)
    read.drawn.has = ("a.txt", at[0])
    authorize, _, _ = authorizer_for(runs_commands=read)
    judge = Judge()
    authorize.ask_first = AskFirst(judge, SAID)
    authorize.given = [SAID]
    authorize.new_app_request(SAID)
    authorize.saw(CUT)
    asked = declines(authorize)
    await authorize("点“是”", 'app = computer.app("记事本")\napp.element(6).click()\napp.press_key("tab")')
    assert len(asked) == 1
    judge.lenient = True
    read.drawn.has = ("a.txt", at[1])
    if not held:
        assert await authorize("点“是”", CLICK) is None
        return
    for code in (CLICK, ANSWERS["a click by name"], ANSWERS["Enter"]):
        assert await authorize("点“是”", code) == NOT_RUN["act"] and len(asked) == 1


@pytest.mark.parametrize("has, content, file, folder", [
    (("a.txt", AT), "a.txt 已存在。", "a.txt", r"D:\资料\测试文件夹"),
    (("旧文件", AT), "旧文件.txt已存在。", "旧文件.txt", r"D:\资料\测试文件夹"),
    ((r"D:\别处\a.txt", AT), "a.txt 已存在。", "a.txt", r"D:\别处"),
    ((r"子\a.txt", AT), "a.txt 已存在。", "a.txt", r"D:\资料\测试文件夹\子"),
    (("a.txt", "地址: 文档"), "a.txt 已存在。", "a.txt", "文档"),
    (("a.txt", ""), "a.txt already exists.", "a.txt", ""),
    *((("a.txt", f"{label}: {shown}"), "a.txt already exists.", "a.txt", shown)
      for label in ("Address", "Adresse", "Dirección")
      for shown in (r"D:\Work\Test", "Documents", "D:\\", r"\\server\share\Test")),
    (("b.txt", AT), "a.txt 已存在。", "", ""),
    (("", AT), "a.txt 已存在。", "", ""),
    (("a.txt", AT), "ba.txt 已存在。", "", ""),
    ((r"子\a.txt", "地址: 文档"), "a.txt 已存在。", "", ""),
])
def test_which_file_it_is_about(tmp_path, has, content, file, folder):
    read = reader(tmp_path, {**ASKS, 32: (31, YES_NO, [("ContentText", 50020, content), *CONFIRM_PARTS[1:]])})
    read.drawn.has = has
    question, = read.file_windows().questions
    assert (question.file, question.folder) == (file, folder)


def test_which_file_a_copy_is_about(tmp_path):
    def of(text, *more):
        parts = [("eltConflictInterruptDescription", 50020, text), ("eltSecondLocation", 50005, "b"), *CONFLICT[1:], *more]
        question, = asked(tmp_path, {34: (None, [], parts)})
        return question.file, question.folder

    assert of("目标已包含一个名为“x.txt”的文件") == ("x.txt", "b")
    assert of('The destination already has a file named "x.txt"') == ("x.txt", "b")
    assert of("目标包含 2 个同名文件") == of("“x.txt”", *CHOICE) == ("", "")


async def test_answers_of_two_tries_do_not_make_one(tmp_path):
    class Half(Judge):
        what = True  # which one comes: what is to become of the file, or where it is

        async def __call__(self, question):
            if "typed or said this" in question and ("What is to become of that one" in question) is not self.what:
                await asyncio.sleep(0.003)  # the other has come by now
                raise OSError("busy")
            return await super().__call__(question)
    authorize, _ = told(tmp_path, judge := Half())
    authorize.saw(CUT)

    async def let_go(*_, **__):
        raise asyncio.CancelledError
    authorize._answer = let_go
    for judge.what in (True, False):
        with pytest.raises(asyncio.CancelledError):  # asked, both times
            await authorize("点“是”", CLICK)
