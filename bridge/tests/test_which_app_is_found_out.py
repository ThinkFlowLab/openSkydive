"""What openSkydive cannot tell at first about where a step's input goes, it finds out by itself (Windows).

The person is not asked, and the step is not given back to the model, because other programs are slow to read, because
the app's number is from the task before, or because the app is closed. A terminal is asked about all the same.
"""

import asyncio
import threading
import time

import pytest

from openskydive_bridge import authorizer, keys
from openskydive_bridge.plan_runner import PlanRun, Reply
from openskydive_bridge.real_agent import RealAgent
from openskydive_bridge.runs_commands_windows import Process, Window, WindowsApps

from .test_harmless_asks import Run
from .test_ordered_tasks_ask_nothing import (
    CALCULATOR, EVERY, FOLDER, LIST, SHELL, SUM, TASKS, TERMINAL, Desktop, go)
from .test_runs_commands_windows import CONSOLE, DESKTOP, EXPLORER, GUI, NOTE, NOTEPAD, Fake

QUICK = 0.3  # seconds a step may wait for the check at the most
WAIT = 30.0
OTHERS = [Process(300 + n, 10, f"other{n}.exe") for n in range(3)]


class Stuck(Fake):
    """A computer where reading the file of any program but ``quick`` ones takes until ``go_on``: longer than any step."""

    quick = ("explorer.exe", "Notepad.exe", "ApplicationFrameHost.exe", "WindowsTerminal.exe")

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        self.go_on = threading.Event()

    def about(self, path):
        if not path.endswith(self.quick):
            self.go_on.wait(WAIT)
        return super().about(path)


@pytest.fixture
async def computer(tmp_path):  # async: it lets go before the loop waits for its threads
    made = []

    def build(terminal=False, processes=(), windows=(), front=FOLDER, stuck=True, **more):
        others = [Window(700 + one.pid, one.pid, "Other", f"Other {one.pid}") for one in OTHERS]
        fake = Stuck(tmp_path, [EXPLORER, NOTEPAD, *CALCULATOR, *OTHERS, *(TERMINAL if terminal else []), *processes],
                     [DESKTOP, FOLDER, NOTE, SUM, *others, *([SHELL] if terminal else []), *windows], front,
                     kinds={"powershell.exe": CONSOLE}, **more)
        if not stuck:
            fake.go_on.set()
        made.append(fake)
        apps = WindowsApps(fake, [])
        apps._scan_start_menu = lambda: fake.go_on.wait(WAIT)  # noqa: SLF001
        run = Run(apps, confirm=False)
        run.computer = apps
        return run

    yield build
    for fake in made:
        fake.go_on.set()


@pytest.fixture(autouse=True)
def app_answers(monkeypatch):
    """The app lets go of Esc at once, so what a step waits for is the check."""
    hold = keys.KeyHold.hold

    async def at_once(self):
        self._timeout = 0
        await hold(self)
    monkeypatch.setattr(keys.KeyHold, "hold", at_once)


async def listed(run):
    await run.step("List the apps", LIST)
    run.step.step_ended("tool_result", {"result": EVERY})
    return run


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", TASKS)
async def test_each_task_goes_on_at_once_while_the_other_programs_take_30_seconds_to_read(computer, name, terminal):
    run = await listed(computer(terminal))
    for code in TASKS[name][0]:
        began = time.monotonic()
        assert await go(run, code, name) is None
        assert time.monotonic() - began < QUICK
    assert run.questions == []


@pytest.mark.parametrize("name", ["work out 1+100", "write 123", "make a folder and name it ABC"])
async def test_a_plan_goes_on_too(computer, name):
    run = await listed(computer())
    app, steps = TASKS[name][1]
    desktop = Desktop(run, app)
    outcome = await PlanRun(desktop)({"app": app, "steps": steps, "done": False, "summary": ""})
    assert run.questions == [] and desktop.acted == len(steps), outcome.text


@pytest.mark.parametrize("app", ['"WindowsTerminal"', '"Build"', '"Windows Terminal"', '"cmd"'])
async def test_a_terminal_is_asked_about_then_as_well(computer, app):
    run = await listed(computer(terminal=True))
    began = time.monotonic()
    assert await run.asked(f'computer.app({app}).type_text("dir")') == 1
    assert time.monotonic() - began < QUICK


async def test_an_editor_with_its_terminal_open_is_asked_about_then_as_well(computer):
    editor, pane = Process(90, 10, "Code.exe"), Process(91, 90, "conhost.exe")
    run = computer(processes=[editor, pane], windows=[Window(900, 90, "Chrome", "a.py - Visual Studio Code")],
                   lines={91: "conhost.exe --headless --signal 0x5a4"})
    run.computer._system.quick += ("Code.exe",)  # noqa: SLF001
    assert await run.asked('computer.app("Visual Studio Code").type_text("dir")') == 1


async def test_keys_to_the_app_in_front_need_that_app_only(computer):
    run = await listed(computer(front=NOTE))
    apps = run.computer.of(frozenset(), True)
    assert (apps.front, apps.front_name, apps.whole) == (None, "Notepad", False)


# --- the app is found out ---------------------------------------------------------------------------------------------

def looks_with(run, shown, told=lambda number: {1: "explorer", 3: "notepad", 11: "计算器"}.get(number)):
    looks = []

    async def look(code):
        looks.append(code)
        answer = shown(code)
        return answer if isinstance(answer, str) else Reply(*answer)
    run.step.reads_with(look, told)
    return looks


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", TASKS)
async def test_a_number_of_the_task_before_is_looked_up_and_the_step_runs(computer, name, terminal):
    run = computer(terminal)
    looks = looks_with(run, lambda code: (True, EVERY))
    for code in TASKS[name][0]:
        assert await go(run, code, name) is None
    assert run.questions == [] and looks == [LIST] * (name not in ("open Notepad", "close Calculator"))


@pytest.mark.parametrize("told, answer", [
    ("Paint", (True, EVERY)),  # the number is another app's now
    (None, (True, EVERY)),  # the model never saw it
    ("notepad", (True, "[app=1 'explorer' (running)]")), ("notepad", (False, "Error")), ("notepad", "Not allowed here")])
async def test_a_number_that_is_not_surely_the_app_the_model_means_goes_back_to_the_model(computer, told, answer):
    run = computer()
    looks_with(run, lambda code: answer, lambda number: told)
    note = await run.step("Go on", 'computer.app(3).type_text("123")')
    assert note.startswith("Not run: app number 3") and run.questions == []


async def test_the_number_of_a_terminal_is_looked_up_and_asked_about(computer):
    run = computer(terminal=True)
    looks_with(run, lambda code: (True, EVERY[:-1] + ",\n app=4 'WindowsTerminal' (running) · 1 window 'Build']"),
               lambda number: "windowsterminal")
    assert await run.asked('computer.app(4).type_text("dir")') == 1


def opened(run, process, window, app):
    """The app comes up when it is read, as the driver opens one that is closed."""
    def shown(code):
        run.computer._system._processes.append(process)  # noqa: SLF001
        run.computer._system._windows.append(window)  # noqa: SLF001
        return True, (f'Window 0: "{window.title}", App: "{app}"; computer.app(\'instance:0A:1\').read(window=0).\n'
                      "Tree: full\n\t3 document\n")
    return shown


async def test_a_closed_app_is_opened_first_and_then_told(computer):
    run = computer()
    run.computer._system.quick += ("mspaint.exe",)  # noqa: SLF001
    looks = looks_with(run, opened(run, Process(95, 10, "mspaint.exe"), Window(950, 95, "MSPaintApp", "无标题 - 画图"), "画图 3"))
    began = time.monotonic()
    assert await run.asked('computer.app("画图 3").type_text("1")') == 0
    assert time.monotonic() - began < QUICK
    assert looks == ["computer.app('画图 3').read()"]


@pytest.mark.parametrize("kind, window_class", [(CONSOLE, "Own"), (GUI, "ConsoleWindowClass")])
async def test_a_closed_terminal_under_any_name_is_asked_about(computer, kind, window_class):
    run = computer(stuck=False)
    run.computer._system._kinds["warp.exe"] = kind  # noqa: SLF001
    looks_with(run, opened(run, Process(95, 10, "warp.exe"), Window(950, 95, window_class, "~"), "Warp Preview"))
    assert await run.asked('computer.app("Warp Preview").type_text("dir")') == 1


# --- what is left -----------------------------------------------------------------------------------------------------

async def test_only_an_app_whose_own_file_cannot_be_read_is_given_up_and_the_user_is_told(computer, monkeypatch):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.2)
    run = computer()
    note = await run.step("Go on", 'computer.app("Other 300").type_text("dir")')
    assert note == authorizer.APPS_NOT_READ and "tell the user which step was not done" in note and run.questions == []


async def test_a_step_that_names_no_app_waits_for_the_others(computer, monkeypatch):
    """Whether a terminal is open at all matters then."""
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.2)
    code = "for app in computer.list_apps():\n    app.type_text('1')"
    assert await computer().step("Go on", code) == authorizer.APPS_NOT_READ
    assert await computer(stuck=False).step("Go on", code) != authorizer.APPS_NOT_READ


async def test_the_agent_hands_a_run_its_look_and_the_names_the_model_was_given():
    agent, given = RealAgent({}), []

    class Authorize:
        def reads_with(self, look, told_app):
            given.extend((look, told_app))
            raise RuntimeError("enough")

    agent.ledger.given(LIST, EVERY)
    agent._built = lambda: asyncio.sleep(0)  # noqa: SLF001
    with pytest.raises(RuntimeError, match="enough"):
        await agent.run("Go on", "c", lambda *_, **__: None, Authorize())
    look, told = given
    assert look == agent._bridge_look and told(3) == "notepad" and told(99) is None  # noqa: SLF001
    agent.ledger.renew()
    assert told(3) == "notepad"  # the model still has that number after a reset of the driver
    agent.ledger.new_conversation()
    assert told(3) is None
