"""Harmless steps on Windows that are asked about today, and what must go on being asked about.

Each test marked ``MISJUDGED`` says what should happen and fails on 9941636f: it is a strict xfail, so the suite says
so when a fix makes it pass, and the mark then goes. ``pytest --runxfail`` shows the failures. The other tests pass
today and guard the same change: a fix that breaks one of them asks too little.

Windows, 12-25: eight harmless tasks were asked about eight times. Six of the steps named their app by its number.
"""

import time

import pytest

from openskydive_bridge import authorizer
from openskydive_bridge.arbiter import pause_button, resume_button
from openskydive_bridge.plan_steps import risky_chord
from openskydive_bridge.runs_commands import Apps, Kind, names
from openskydive_bridge.runs_commands_windows import Process, Window, WindowsApps

from .test_always_ask import authorizer_for
from .test_runs_commands_windows import CONSOLE, DESKTOP, EXPLORER, NOTE, NOTEPAD, Fake

MISJUDGED = pytest.mark.xfail(strict=True, reason="asked about, or counted as a terminal, though it is harmless")

ORDINARY = Apps(commands=names(["Windows Terminal", "Run", "powershell"]), launchers=names(["explorer", "SearchHost"]),
                others=names(["Notepad", "Calculator"]), front_name="Notepad")
LIST = "print(computer.list_apps())"
LISTED = ("[app=1 'explorer' (running) · 2 windows 'Files', 'Program Manager',\n"
          " app=3 'Notepad' (running) · 1 window 'Untitled - Notepad',\n"
          " app=4 'Windows Terminal' (running) · 1 window 'Build']")
TYPE = 'app = computer.app({})\nprint(app.type_text("123", window=0).status)'


class Run:
    """One task's steps through the Authorizer; the person says yes to every question."""

    def __init__(self, apps=ORDINARY, confirm=True):
        read = apps if callable(apps) else lambda: apps
        self.step, self.arbiter, self.questions = authorizer_for(confirm=confirm, runs_commands=read)

    async def list_apps(self):
        assert await self.step("List the apps", LIST) is None
        self.step.step_ended("tool_result", {"result": LISTED})

    async def asked(self, code, title="Go on") -> int:
        before = len(self.questions)
        if await self.step(title, code) is None:
            self.step.step_ended("tool_result", {"result": ""})
        return len(self.questions) - before


# --- which app a number is -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("code", [
    pytest.param(TYPE.format(3), id="typing into Notepad"),
    pytest.param("app = computer.app(1)\np = app.point((800, 1000), window=1)\nprint(app.click(at=p, window=1).status)",
                 id="a click in a folder"),
])
async def test_an_app_whose_number_this_task_has_not_listed_is_not_taken_for_a_terminal(code):
    """The number came from the task before. The person could not tell which app it is either: the model is told to say."""
    run = Run()
    why = await run.step("Go on", code)
    assert run.questions == [] and why.startswith("Not run: app number") and "computer.list_apps()" in why


async def test_a_step_that_only_looks_or_scrolls_runs_without_a_list():
    run = Run()
    assert await run.step("Look", "print(computer.app(3).read())") is None
    assert await run.step("Scroll", "computer.app(3).scroll(0, 3)") is None


@pytest.mark.parametrize("number", [3, 4], ids=["Notepad", "Windows Terminal"])
async def test_a_number_ends_with_its_driver_session(number):
    """A pause and a reset of the driver's worker number the apps anew: 3 may be the terminal now."""
    run = Run()
    await run.list_apps()
    run.arbiter.signal(pause_button("Paused"))
    run.arbiter.signal(resume_button())
    run.step._apps.renumbered(working=True)  # noqa: SLF001
    assert "app number" in await run.step("Go on", TYPE.format(number))
    await run.list_apps()
    run.step._apps.renumbered(working=True)  # noqa: SLF001 - as IdLedger.renew does with each reset
    assert "app number" in await run.step("Go on", TYPE.format(number))
    await run.list_apps()
    assert await run.asked(TYPE.format(number)) == (number == 4)


async def test_a_list_that_a_reset_overtook_gives_no_numbers():
    run = Run()
    assert await run.step("List the apps", LIST) is None
    run.step._apps.renumbered(working=True)  # noqa: SLF001
    run.step.step_ended("tool_result", {"result": LISTED})
    assert "app number" in await run.step("Go on", TYPE.format(3))


async def test_the_same_step_after_the_apps_were_listed_is_not_asked_about():
    run = Run()
    await run.list_apps()
    assert await run.asked(TYPE.format(3)) == 0


async def test_a_terminal_by_its_number_is_asked_about():
    run = Run(confirm=False)
    await run.list_apps()
    assert await run.asked(TYPE.format(4)) == 1


# --- which programs are open terminals -------------------------------------------------------------------------------

APP = Process(90, 10, "openskydive.exe")
BAR = Window(900, 90, "Tauri Window", "openSkydive")
TOOL = Process(91, 10, "tool.exe")
OVERLAY = Window(910, 91, "ItsOwnOverlay")


def read(tmp_path, processes, windows, front=NOTE):
    kinds = {APP.program: CONSOLE, TOOL.program: CONSOLE}
    fake = Fake(tmp_path, [EXPLORER, NOTEPAD, *processes], [DESKTOP, NOTE, *windows], front, kinds=kinds)
    return WindowsApps(fake, [])()


@pytest.mark.parametrize("process, window", [(APP, BAR), (TOOL, OVERLAY)], ids=["a debug build of ours", "a helper"])
def test_a_console_program_that_shows_only_a_window_of_its_own_is_no_open_terminal(tmp_path, process, window):
    """``cargo`` builds a console program; its console, when it has one on screen, is a window of the console's class."""
    assert not read(tmp_path, [process], [window]).open


@pytest.mark.parametrize("process, window", [(APP, BAR), (TOOL, OVERLAY)], ids=["a debug build of ours", "a helper"])
def test_the_same_program_with_a_console_on_screen_is(tmp_path, process, window):
    console = Window(990, process.pid, "ConsoleWindowClass", "Build")
    assert read(tmp_path, [process], [window, console]).open


def test_a_console_program_counts_as_the_app_in_front_and_by_its_name(tmp_path):
    apps = read(tmp_path, [TOOL], [OVERLAY], OVERLAY)
    assert apps.front is Kind.COMMANDS and "tool" in apps.commands


# --- the time a check takes ------------------------------------------------------------------------------------------

async def test_a_check_that_takes_too_long_does_not_become_a_question(monkeypatch):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.05)

    def slow():
        time.sleep(0.3)
        return ORDINARY
    run = Run(slow)
    why = await run.step("Go on", 'computer.app("Notepad").type_text("Milk")')
    assert run.questions == [] and why == authorizer.APPS_NOT_READ


async def test_a_slow_first_check_goes_on_and_the_next_step_has_its_answer(monkeypatch):
    """What takes long is the first read. Tried again, the step does not begin that one anew, and is judged by a new one."""
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.2)
    reads, together = [], []

    def slow():
        reads.append(len(reads))
        together.append(1)
        assert len(together) == 1  # never two at a time
        time.sleep(0.3 if reads == [0] else 0)
        together.pop()
        return ORDINARY
    run, code = Run(slow, confirm=False), 'computer.app("Windows Terminal").type_text("ls")'
    assert await run.step("Go on", code) == authorizer.APPS_NOT_READ
    assert await run.asked(code) == 1 and reads == [0, 1]


async def test_the_first_check_begins_before_the_models_first_step():
    reads = []
    run = Run(lambda: reads.append(1) or ORDINARY)
    assert await run.step.may_look("print(computer.list_apps())") is None
    assert await run.asked('computer.app("Notepad").type_text("Milk")') == 0 and len(reads) == 2


async def test_a_terminal_is_asked_about_or_left_alone_when_the_check_takes_too_long(monkeypatch):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.05)

    def slow():
        time.sleep(0.3)
        return ORDINARY
    run = Run(slow, confirm=False)
    why = await run.step("Go on", 'computer.app("Windows Terminal").type_text("ls\\n")')
    assert run.questions or why is not None


# --- shortcuts of a plan ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("chord", ["ctrl+n", "ctrl+shift+n", "ctrl+t", "ctrl+c", "ctrl+z", "ctrl+s", "ctrl+w", "alt+f4"])
def test_an_everyday_shortcut_of_a_plan_is_not_asked_about(chord):
    assert risky_chord(chord) is None


@pytest.mark.parametrize("chord", ["ctrl+enter", "shift+delete", "alt+shift+f4", "ctrl+q", "ctrl+alt+t"])
def test_a_shortcut_that_sends_deletes_or_closes_is(chord):
    assert risky_chord(chord) is not None


@pytest.mark.parametrize("chord", ["ctrl+c", "ctrl+w", "alt+f4"])
async def test_an_everyday_shortcut_in_a_terminal_is_asked_about(chord):
    assert await Run(confirm=False).asked(f'computer.app("Windows Terminal").press_key("{chord}")') == 1


# --- a dialog's OK ---------------------------------------------------------------------------------------------------

DIALOG = 'Window 0: "{0}", App: "Notepad"; window=0\nTree: full\n\t3 text {1}\n\t5 button 确定\n\t6 button 取消\n'
OK = 'computer.app("Notepad").element(5).click()'


async def test_the_ok_of_a_harmless_dialog_is_not_asked_about():
    run = Run()
    run.step.saw(DIALOG.format("字体", "选择字体和大小"))
    assert await run.asked(OK) == 0


@pytest.mark.parametrize("words", ["要永久删除这 3 个文件吗？", "Delete these 3 files?", "支付 30 元"])
async def test_the_ok_of_a_dialog_that_deletes_or_pays_is(words):
    run = Run()
    run.step.saw(DIALOG.format("提示", words))
    assert await run.asked(OK) == 1


# --- one yes to the mouse and keyboard -------------------------------------------------------------------------------

def click(app):
    return f'computer.click(target=computer.app("{app}").point((5, 5), window=0))'


@MISJUDGED
async def test_taking_over_the_mouse_is_asked_about_once_for_an_app():
    run = Run()
    assert [await run.asked(click("Notepad")) for _ in range(3)] == [1, 0, 0]


async def test_taking_it_over_is_asked_about_again_after_a_pause_and_for_another_app():
    run = Run()
    assert await run.asked(click("Notepad")) == 1
    assert await run.asked(click("Calculator")) == 1
    run.arbiter.epoch += 1  # paused, and resumed since
    assert await run.asked(click("Notepad")) == 1


async def test_a_click_that_sends_is_asked_about_after_a_yes_to_the_mouse():
    run = Run()
    assert await run.asked(click("Notepad")) == 1
    assert await run.asked(click("Notepad"), title="Send the mail") == 1
