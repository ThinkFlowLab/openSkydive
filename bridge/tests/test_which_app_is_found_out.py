"""What openSkydive cannot tell at first about where a step's input goes, it finds out by itself (Windows).

The person is not asked, and the step is not given back to the model, because other programs are slow to read, because
the app's number is from the task before, or because the app is closed. A terminal is asked about all the same.
"""

import asyncio
import threading
import time

import pytest

from openskydive_bridge import authorizer
from openskydive_bridge.arbiter import pause_button, stop
from openskydive_bridge.closed_last import CLOSED_LAST
from openskydive_bridge.first_look import look_code
from openskydive_bridge.plan_runner import PlanRun, Reply
from openskydive_bridge.real_agent import RealAgent
from openskydive_bridge.runs_commands import MAY_HAVE_MOVED, Apps
from openskydive_bridge.runs_commands_windows import Process, Window, WindowsApps
from openskydive_bridge.window_close import list_windows

from .test_closed_last import CLOSED, OPENED, WRITE, _raw
from .test_harmless_asks import Run
from .test_ordered_tasks_ask_nothing import (
    CALCULATOR, CLOSE, EVERY, FOLDER, LIST, SHELL, SUM, TASKS, TERMINAL, Desktop, app_answers, go)  # noqa: F401
from .test_runs_commands_windows import CONSOLE, DESKTOP, EXPLORER, GUI, NOTE, NOTEPAD, Fake
from .test_session import Overlay, Scripted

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

    def build(terminal=False, processes=(), windows=(), front=FOLDER, stuck=True, safe=True, **more):
        others = [Window(700 + one.pid, one.pid, "Other", f"Other {one.pid}") for one in OTHERS]
        fake = Stuck(tmp_path, [EXPLORER, NOTEPAD, *CALCULATOR, *OTHERS, *(TERMINAL if terminal else []), *processes],
                     [DESKTOP, FOLDER, NOTE, SUM, *others, *([SHELL] if terminal else []), *windows], front,
                     kinds={"powershell.exe": CONSOLE}, **more)
        if not stuck:
            fake.go_on.set()
        made.append(fake)
        apps = WindowsApps(fake, [])
        apps._scan_start_menu = lambda: fake.go_on.wait(WAIT)  # noqa: SLF001
        run = Run(apps, confirm=safe)
        run.computer = apps
        return run

    yield build
    for fake in made:
        fake.go_on.set()


async def listed(run):
    await run.step("List the apps", LIST)
    run.step.step_ended("tool_result", {"result": EVERY})
    return run


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", TASKS)
async def test_each_task_goes_on_at_once_while_the_other_programs_take_30_seconds_to_read(computer, name, terminal):
    run = await listed(computer(terminal))
    looks_with(run, lambda code: (True, EVERY))
    run.step.app_request = name
    for code in TASKS[name][0]:
        began = time.monotonic()
        assert await go(run, code, name) is None
        assert time.monotonic() - began < QUICK
    assert len(run.questions) == (name == CLOSE)


@pytest.mark.usefixtures("no_front_keys")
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

def read_before(run, *apps):
    """The model was shown these apps, so none is read anew before it types there (test_password_questions has the rest)."""
    for app in apps:
        run.step._secrets.saw(f'Window 0, App: "{app}"\nTree: full\n1 text Hello\n')  # noqa: SLF001


def looks_with(run, shown, told=lambda number: {1: "explorer", 3: "notepad", 11: "计算器"}.get(number)):
    looks = []

    async def look(code):
        looks.append(code)
        answer = shown(code)
        return answer if isinstance(answer, str) else Reply(*answer)
    for number in (1, 3, 11):
        if told(number):
            run.step._apps.tell(number, told(number))  # noqa: SLF001
    run.step.reads_with(look)
    return looks


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
@pytest.mark.parametrize("name", TASKS)
async def test_a_number_of_the_task_before_is_looked_up_and_the_step_runs(computer, name, terminal):
    run = computer(terminal)
    looks = looks_with(run, lambda code: (True, EVERY))
    read_before(run, "explorer", "notepad", "计算器")
    run.step.app_request = name
    for code in TASKS[name][0]:
        assert await go(run, code, name) is None
    assert len(run.questions) == (name == CLOSE)
    # Before a close: which app it is, then which windows it has.
    assert looks == [LIST] * (name != "open Notepad") + [list_windows("计算器")] * (name == CLOSE)


@pytest.mark.parametrize("told, answer", [
    ("Paint", (True, EVERY)),  # the number is another app's now
    (None, (True, "[app=1 'explorer' (running)]")),  # no app has it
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
    assert looks == ['computer.app(\'画图 3\').read(view="image")']


@pytest.mark.parametrize("kind, window_class", [(CONSOLE, "Own"), (GUI, "ConsoleWindowClass")])
async def test_a_closed_terminal_under_any_name_is_asked_about(computer, kind, window_class):
    run = computer(stuck=False)
    run.computer._system._kinds["blink.exe"] = kind  # noqa: SLF001
    looks_with(run, opened(run, Process(95, 10, "blink.exe"), Window(950, 95, window_class, "~"), "Blink Preview"))
    assert await run.asked('computer.app("Blink Preview").type_text("dir")') == 1


async def test_an_app_that_the_check_reads_is_not_looked_at_by_the_brain(computer):
    """The brain closed its window last. It is still told so when only the check of a step, which did not run, read an app."""
    run = computer(stuck=False)
    run.computer._system._kinds["blink.exe"] = CONSOLE  # noqa: SLF001
    looks = looks_with(run, opened(run, Process(95, 10, "blink.exe"), Window(950, 95, "Own", "~"), "Blink Preview"))
    run.step.asked_for = WRITE
    run.step.saw(_raw(OPENED))
    run.step.saw(_raw(CLOSED))
    assert await run.asked('computer.app("Blink Preview").type_text("dir")') == 1 and len(looks) == 1
    assert run.step.closed_last() == CLOSED_LAST


PLACES = {  # by the name it opens with: its window, and the app the driver shows for it
    "place:downloads": (Window(960, 10, "CabinetWClass", "下载"), "文件资源管理器"),
    "place:settings-wifi": (Window(961, 80, "ApplicationFrameWindow", "设置"), "设置")}


@pytest.mark.parametrize("safe", [False, True], ids=["normal mode", "safe mode"])
@pytest.mark.parametrize("held", [False, True], ids=["named again", "kept in a variable"])
@pytest.mark.parametrize("place, act, normal, asks", [
    ("place:downloads", 'press_key("Delete")', 0, 1),
    ("place:downloads", 'press_key("Return")', 0, 1),  # it may start a program
    ("place:downloads", 'press_key("shift+delete")', 1, 1),
    ("place:settings-wifi", 'press_key("Tab")', 0, 0),
    ("place:settings-wifi", 'type_text("Wi-Fi")', 0, 0)])
async def test_a_place_opened_by_its_fixed_name_is_asked_about_as_the_app_that_shows_it(
        computer, place, act, normal, asks, held, safe):
    """No list of apps has the name of a place: its window tells the app. Opening it asks nothing."""
    window, app = PLACES[place]
    run = computer(windows=[window], stuck=False, safe=safe)
    shown = f'Window 0: "{window.title}", App: "{app}"; computer.app(\'instance:0A:1\').read(window=0).\nTree: full\n\t3 list item a.txt\n'
    looks_with(run, lambda code: (True, shown))
    assert await run.step("Open it", look_code(place)) is None
    run.step.step_ended("tool_result", {"result": shown})
    assert run.questions == []
    code = f"app.{act}" if held else f'computer.app("{place}").{act}'
    assert await run.step("Go on", code) is None
    assert len(run.questions) == (asks if safe else normal)


# --- what is left -----------------------------------------------------------------------------------------------------

async def test_only_an_app_whose_own_file_cannot_be_read_is_given_up_and_the_user_is_told(computer, monkeypatch):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.2)
    run = computer()
    note = await run.step("Go on", 'computer.app("Other 300").type_text("dir")')
    assert note == authorizer.APPS_NOT_READ and "tell the user which step was not done" in note and run.questions == []


async def test_a_step_that_names_no_app_waits_for_the_others(computer, monkeypatch):
    """Whether a terminal is open at all matters then."""
    code = "for app in computer.list_apps():\n    app.type_text('1')"
    with monkeypatch.context() as short:
        short.setattr(authorizer, "READ_APPS_S", 0.2)
        assert await computer().step("Go on", code) == authorizer.APPS_NOT_READ
    assert await computer(stuck=False).step("Go on", code) != authorizer.APPS_NOT_READ


async def test_the_agent_hands_a_run_its_look_and_the_names_the_model_was_given():
    agent, given = RealAgent({}), []

    class Authorize:
        def reads_with(self, look, renewed):
            given.extend((look, renewed))
            raise RuntimeError("enough")

    agent.ledger.given(LIST, EVERY)
    agent._built = lambda: asyncio.sleep(0)  # noqa: SLF001
    with pytest.raises(RuntimeError, match="enough"):
        await agent.run("Go on", "c", lambda *_, **__: None, Authorize())
    look, renewed = given
    told = agent.ledger.app_names.told
    assert look == agent._bridge_look and told(3) == "notepad" and told(99) is None and renewed == agent._driver_renewed  # noqa: SLF001
    agent.ledger.renew()
    assert told(3) == "notepad"  # the model still has that number after a reset of the driver
    agent.ledger.new_conversation()
    assert told(3) is None


@pytest.mark.parametrize("exe, name, title", [("pycharm64.exe", "PyCharm", "proj – main.py"),
                                              ("studio64.exe", "Android Studio", "app – Main.kt")])
@pytest.mark.parametrize("looks", [False, True])
async def test_an_editor_whose_name_only_its_file_tells_is_asked_about_while_its_terminal_is_open(computer, exe, name, title, looks):
    editor, pane = Process(90, 10, exe), Process(91, 90, "conhost.exe")
    run = computer(processes=[editor, pane], windows=[Window(900, 90, "SunAwtFrame", title)], stuck=False,
                   lines={91: "conhost.exe --headless --signal 0x5a4"}, about={exe: (name,)})
    if looks:
        looks_with(run, lambda code: (True, f'Window 0: "{title}", App: "{name}"; computer.app(\'instance:0A:1\').read(window=0).\n'))
    run.computer._read_behind = lambda: None  # noqa: SLF001 - it has not come to it yet
    assert await run.asked(f'computer.app("{name}").type_text("dir")') == 1


@pytest.mark.parametrize("text", ["dir", "dir\\n"])
@pytest.mark.parametrize("program", ["WindowsTerminal", "Warp", "Xshell", "putty"])
async def test_a_listed_terminal_that_was_just_opened_is_asked_about_at_once(computer, program, text):
    """Its name tells: nothing has to be seen first."""
    run = computer(stuck=False)
    looks_with(run, opened(run, Process(95, 10, f"{program}.exe"), Window(950, 95, "Own", program), program))
    assert await run.asked(f'computer.app("{program}").type_text("{text}")') == 1


@pytest.mark.parametrize("text", ["dir", "dir\\n"])
@pytest.mark.parametrize("sign", ["its file", "a library beside it"])
async def test_an_app_just_opened_that_can_start_a_command_line_gets_no_input_before_that_is_seen(computer, tmp_path, sign, text):
    """However long the shell takes after the window: its program tells, not the time."""
    run = computer(stuck=False)
    system = run.computer._system  # noqa: SLF001
    looks_with(run, opened(run, Process(95, 10, "blink.exe"), Window(950, 95, "Blink", "Blink"), "Blink"))
    if sign == "its file":
        path = system.path

        def with_the_call(pid):
            found = path(pid)
            if pid == 95:
                with open(found, "ab") as file:
                    file.write(b"\0CreatePseudoConsole\0")
            return found
        system.path = with_the_call
    else:
        (tmp_path / "resources" / "node-pty").mkdir(parents=True)
    code = f'computer.app("Blink").type_text("{text}")'
    note = await run.step("Go on", code)
    assert note == authorizer.JUST_OPENED.format(app="Blink") and run.questions == []
    system._processes.append(Process(96, 95, "conhost.exe"))  # noqa: SLF001
    system._lines[96] = "conhost.exe --headless --signal 0x5a4"  # noqa: SLF001
    assert await run.asked(code) == 1


@pytest.mark.parametrize("ends", ["a pause", "a stop"])
async def test_a_read_of_the_check_ends_at_once_with_a_pause(computer, ends):
    run, cut = computer(), []

    async def look(code):
        try:
            await asyncio.sleep(WAIT)
        except asyncio.CancelledError:
            cut.append(code)
            raise
    run.step.reads_with(look)
    step = asyncio.create_task(run.step("Go on", 'computer.app("Paint").type_text("1")'))
    await asyncio.sleep(0.05)
    began = time.monotonic()
    run.arbiter.signal(pause_button("Paused.") if ends == "a pause" else stop())
    assert await asyncio.wait_for(step, 5) == authorizer.INTERRUPTED
    assert time.monotonic() - began < QUICK and len(cut) == 1 and run.questions == []


async def test_after_three_steps_not_run_the_model_is_told_to_say_so_and_the_person_is(computer):
    run = await listed(computer())
    code = 'computer.app("explorer").click(at=p)\ncomputer.app("explorer").type_text("x\\n", window=1)'
    notes = [await run.step("Rename the file", code) for _ in range(3)]
    assert ["tell the user which step" in note for note in notes] == [False, False, True] and run.questions == []
    assert "Rename the file" in run.step.not_done()
    assert await go(run, 'computer.app(3).type_text("1")') is None  # another app: that step is still not done
    assert run.step.not_done()
    assert await go(run, 'computer.app(1).press_key("f5", window=1)') is None
    assert run.step.not_done() is None


async def test_a_step_not_run_is_done_by_the_same_app_under_another_name_and_ends_with_a_new_instruction(computer):
    run = await listed(computer())
    looks_with(run, lambda code: (False, "Error: no such app"))
    read_before(run, "计算器")
    assert (await run.step("Add", 'computer.app("Rechner").type_text("1")')).startswith("Not run: openSkydive could not read")
    assert run.step.not_done()
    assert await go(run, f'computer.app("计算器").type_text("1")') is None
    assert run.step.not_done() is None
    await run.step("Add", 'computer.app("Rechner").type_text("1")')
    run.step._confirmations.withdraw()  # noqa: SLF001
    assert run.step.not_done() is None


@pytest.mark.usefixtures("no_front_keys")
async def test_a_step_not_run_that_another_app_did_later_is_done(computer):
    code = 'a = computer.app("explorer")\na.element(9).click()\na.type_text("first\\nsecond\\n", window=1)'
    for later, done in (([("Write the note", 'computer.app(3).press_key("ctrl+v")')], True),  # the same title
                        ([("Type", 'computer.app(3).type_text("first")'), ("Type", 'computer.app(3).type_text("second")')], True),
                        ([("Type", 'computer.app(3).type_text("first")')], False),
                        ([("Type", 'computer.app(3).type_text("something else")')], False)):
        run = await listed(computer())
        assert await run.step("Write the note", code) == MAY_HAVE_MOVED
        for title, step in later:
            assert await go(run, step, title) is None
        assert (run.step.not_done() is None) == done, later


FOO = Process(90, 10, "footerm.exe")


def shown(name, title):
    return f'Window 0: "{title}", App: "{name}"; computer.app(\'instance:0B:1\').read(window=0).\n'


@pytest.mark.parametrize("before", ["only seen", "typed into"])
@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
async def test_an_app_seen_and_closed_since_is_looked_at_again(computer, before, terminal):
    """A terminal that no list has: what its window was says nothing once it is closed."""
    window = Window(910, 90, "CASCADIA_HOSTING_WINDOW_CLASS", "me@desk")
    run = computer(terminal, [FOO], [window], stuck=False)
    system = run.computer._system  # noqa: SLF001
    looks = looks_with(run, lambda code: (False, "Error: it is closed"))
    run.step.saw(shown("Foo Term", "me@desk"))
    read_before(run, "Foo Term")
    code = 'computer.app("Foo Term").type_text("dir\\n")'
    if before == "typed into":
        assert await run.asked(code) == 1 and looks == []
    system._processes.remove(FOO)  # noqa: SLF001
    system._windows.remove(window)  # noqa: SLF001
    run.questions.clear()
    note = await run.step("Go on", code)
    assert note == authorizer.NOT_READ.format(app="Foo Term") and len(looks) == 1 and run.questions == []

    def opened(code):
        system._processes.append(FOO)  # noqa: SLF001
        system._windows.append(Window(911, 90, "CASCADIA_HOSTING_WINDOW_CLASS", "me@desk: ~"))  # noqa: SLF001
        return True, shown("Foo Term", "me@desk: ~")
    looks_with(run, opened)
    assert await run.asked(code) == 1


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
async def test_an_app_by_an_alias_is_known_by_its_process_while_its_title_changes(computer, terminal):
    photos, run = Process(90, 10, "PhotosApp.exe"), None
    run = computer(terminal, [photos], [Window(910, 90, "Photo", "1.jpg")], stuck=False)
    system = run.computer._system  # noqa: SLF001
    looks = looks_with(run, lambda code: (True, shown("照片", system._windows[-1].title)))  # noqa: SLF001
    step = 'computer.app("Photos").press_key("right")'
    system._windows.append(system._windows.pop(next(i for i, w in enumerate(system._windows) if w.pid == 90)))  # noqa: SLF001
    for n in range(2, 6):
        assert await go(run, step) is None
        system._windows[-1] = Window(910, 90, "Photo", f"{n}.jpg")  # noqa: SLF001
    assert run.questions == [] and len(looks) == 1
    # The same number, another program: it is looked at anew, and is a terminal now.
    system._processes[system._processes.index(photos)] = FOO  # noqa: SLF001
    system._windows[-1] = Window(910, 90, "CASCADIA_HOSTING_WINDOW_CLASS", "5.jpg")  # noqa: SLF001
    assert await run.asked(step) == 1 and len(looks) == 2


async def test_an_app_whose_title_the_system_shows_otherwise_is_read_once(computer):
    run = computer(processes=[Process(90, 10, "odd.exe")], windows=[Window(910, 90, "Odd", "Odd one")], stuck=False)
    looks = looks_with(run, lambda code: (True, shown("Odd", "Odd one (cut)")))
    notes = [await go(run, 'computer.app("Strange").press_key("right")') for _ in range(3)]
    assert run.questions == [] and len(looks) == 1, notes


async def test_an_app_the_driver_shows_under_another_name_is_read_once(computer):
    run = computer()
    looks = looks_with(run, lambda code: (True, 'Window 0: "计算器", App: "计算器"; '
                                                "computer.app('instance:0A:1').read(window=0).\nTree: full\n\t3 text\n"))
    for _ in range(3):
        assert await run.asked('computer.app("Calculator").type_text("1")') == 0
    assert looks == ['computer.app(\'Calculator\').read(view="image")',
                     'computer.app("calculator").read(view="tree", full=True)']  # whether it has a field for a password


@pytest.mark.parametrize("terminal", [False, True], ids=["", "a terminal open"])
async def test_an_open_app_under_another_name_is_not_waited_for(computer, monkeypatch, terminal):
    """Its window was there before the look, so no command line of its own can be about to start. Its tree is read
    once, for a field for a password: that changes what the driver tells the model as new, so never again."""
    run = computer(terminal)
    looks = looks_with(run, lambda code: (True, 'Window 0: "计算器", App: "计算器"; '
                                                "computer.app('instance:0A:1').read(window=0).\n"))
    for _ in range(3):
        began = time.monotonic()
        assert await run.asked('computer.app("Calculator").type_text("1")') == 0
        assert time.monotonic() - began < QUICK
    assert looks == ['computer.app(\'Calculator\').read(view="image")',
                     'computer.app("calculator").read(view="tree", full=True)']  # whether it has a field for a password


async def test_an_app_that_cannot_be_read_is_told_as_that(computer):
    run = computer()
    looks_with(run, lambda code: (False, "Error: it did not answer"))
    note = await run.step("Go on", 'computer.app("Paint").type_text("1")')
    assert note == authorizer.NOT_READ.format(app="Paint") and run.questions == []


async def test_a_number_ends_when_the_connection_resets_the_worker_by_itself(computer):
    run, resets = await listed(computer()), []
    read_before(run, "notepad")
    assert await go(run, 'computer.app(3).type_text("1")') is None

    async def look(code):
        return Reply(False, "")
    apps = run.step._apps  # noqa: SLF001
    run.step.reads_with(look, lambda: apps.renumbered(working=True) if resets.pop() else None)
    resets += [True, False, False]
    await listed(run)
    assert await go(run, 'computer.app(3).type_text("1")') is None
    assert (await go(run, 'computer.app(3).type_text("1")')).startswith("Not run: app number 3")


FILES = 'a = computer.app("explorer")\n'


@pytest.mark.parametrize("steps, asks", [
    ('a.press_key("f2")\na.type_text("x")\na.press_key("enter")', 0),
    ('a.press_key("ctrl+shift+n", window=1)\na.type_text("ABC\\n", window=1)', 0),
    ('a.press_key("f2")\na.press_key("escape")\na.press_key("enter")', 1),
    ('a.press_key("f2")\na.type_text("x.bat")\na.press_key("enter")\na.press_key("enter")', 1),
    ('a.press_key("f2")\na.type_text("x.bat\\n\\n")', 1),
    ('a.press_key("f2")\na.press_key("escape")\na.type_text("setup")\na.press_key("enter")', 1),
    ('a.press_key("f2")\na.element(5).click()\na.type_text("calc")\na.press_key("enter")', 1),
    ('a.press_key("f2", window=0)\na.press_key("enter", window=1)', 1)])
async def test_only_the_enter_that_ends_a_files_name_is_let_go(computer, steps, asks):
    run = computer()
    run.step.saw('Window 1: "x", App: "explorer"; window=1\nTree: full\n\t5 edit Address\n')
    assert await run.asked(FILES + steps) == asks


async def test_an_enter_where_a_name_is_open_already_ends_it_only_in_that_window_and_once(computer):
    async def asked(steps):
        run = computer()
        run.computer._system.naming.append(FOLDER)  # noqa: SLF001
        run.step.saw(f'Window 0: "Program Manager", App: "explorer"; computer.app(\'instance:0A:1\').read(window=0).\n'
                     f'Window 1: "{FOLDER.title}", App: "explorer"; computer.app(\'instance:0A:1\').read(window=1).\n')
        return await run.asked(FILES + steps)
    assert await asked('a.type_text("ABC\\n", window=1)') == 0
    assert await asked('a.press_key("enter", window=0)') == 1
    assert await asked('a.press_key("escape", window=1)\na.press_key("enter", window=1)') == 1


@pytest.mark.parametrize("then, ends", [((), "failed"), (('computer.app("Code").press_key("f5")',), "done")])
async def test_the_task_does_not_end_as_done_with_a_step_that_was_never_sent(then, ends):
    async def run(on_event, authorize):
        authorize.saw('Window 0: "a.py", App: "Code"; computer.app(\'instance:0A:1\').read(window=0).\n')
        assert await authorize("Write the note", 'a = computer.app("Code")\na.click(at=p)\na.type_text("x\\n")') == MAY_HAVE_MOVED
        for code in then:
            assert await authorize("Write the note", code) is None
        return "All done"
    overlay = Overlay(Scripted(run), confirm=True)
    overlay.session._runs_commands = lambda: Apps(hosts=frozenset({"code"}))  # noqa: SLF001
    await overlay.start()
    await overlay.until(ends)
    if ends == "failed":
        assert "Write the note" in overlay.events[-1].fields["reason"]
