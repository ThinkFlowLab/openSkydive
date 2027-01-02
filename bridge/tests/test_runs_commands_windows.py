"""Which Windows apps run their input as commands, from made-up processes, windows and files."""

import os
import struct
import threading
from types import SimpleNamespace

import pytest

from openskydive_bridge.runs_commands import Kind, chord
from openskydive_bridge.runs_commands_windows import Field, Process, System, Window, WindowsApps, shortcut, subsystem

PANE = r'"\\?\C:\Windows\system32\conhost.exe" --headless --width 80 --height 30 --signal 0x5a4 --server 0x5a0'
HELPER = r"\??\C:\Windows\system32\conhost.exe 0x4"
GUI, CONSOLE = 2, 3
EXPLORER = Process(10, 1, "explorer.exe")
DESKTOP = Window(100, 10, "Progman", "Program Manager")
NOTEPAD = Process(20, 10, "Notepad.exe")
NOTE = Window(200, 20, "Notepad", "无标题 - 记事本")
CODE = [Process(30, 10, "Code.exe"), Process(31, 30, "Code.exe")]  # the second runs the panes, without a window
EDITOR = Window(300, 30, "Chrome_WidgetWin_1", "main.py - Visual Studio Code")


def header(kind: int) -> bytes:
    """The start of a program's file, up to the kind of program it is."""
    return b"MZ".ljust(60, b"\0") + struct.pack("<I", 64) + b"PE\0\0" + bytes(20 + 68) + struct.pack("<H", kind)


def link(target: str) -> bytes:
    """A shortcut to a program, as Explorer writes one."""
    info = struct.pack("<7I", 28 + len(target) + 1, 28, 1, 0, 28, 0, 0) + target.encode() + b"\0"
    return struct.pack("<I16sI", 76, b"", 2 | 128).ljust(76, b"\0") + info


class Fake:
    def __init__(self, folder, processes, windows, front=None, lines=None, kinds=None, about=None,
                 open_lines=(), answers=()):
        self._folder, self._processes, self._windows, self._front = folder, processes, windows, front
        self._writing = threading.Lock()  # paths are asked from the thread that reads ahead too
        self.naming = []  # those with a file's name open for typing
        self._answers = answers
        self._open_lines = open_lines  # Explorer's windows with a field open for a line
        self._lines, self._kinds = lines or {}, kinds or {}
        self._about = {"Code.exe": ("Visual Studio Code",), **(about or {})}

    def processes(self):
        return self._processes

    def windows(self):
        return self._windows

    def front(self):
        return self._front

    def path(self, pid):
        program = next((p.program for p in self._processes if p.pid == pid), None)
        if program is None:  # as Windows: no such process, or one that may not be opened
            return ""
        path, kind = self._folder / program, self._kinds.get(program, GUI)
        if kind is None:
            return ""
        with self._writing:  # written once: asking for a path changes no program's file, which may be being read
            if not (path.exists() and path.read_bytes().startswith(header(kind))):
                path.write_bytes(header(kind))
        return str(path)

    def field(self, window):
        if window in self._answers:
            return Field.ANSWER
        return Field.LINE if window in self._open_lines else Field.NAME if window in self.naming else None

    def command_line(self, pid):
        return self._lines.get(pid)

    def app_id(self, pid):
        return ""

    def about(self, path):
        return self._about.get(path.replace("\\", "/").rsplit("/", 1)[-1], ())


@pytest.fixture
def read(tmp_path):
    menu = tmp_path / "menu"
    menu.mkdir()

    def reader(processes=(), windows=(), front=None, **more):
        fake = Fake(tmp_path, [EXPLORER, *processes], [DESKTOP, *windows], front, **more)
        return WindowsApps(fake, [str(menu)])()

    reader.menu = menu
    reader.folder = tmp_path
    return reader


def test_nothing_open_that_runs_commands(read):
    apps = read([NOTEPAD], [NOTE], NOTE)
    assert {"notepad", "记事本", "无标题 - 记事本"} <= apps.others
    assert {"cmd", "命令提示符", "windowsterminal", "终端", "powershell 7", "run", "运行"} <= apps.commands
    assert not {"notepad", "记事本", "explorer"} & apps.commands
    assert (apps.open, apps.front, apps.front_known, apps.front_name) == (False, None, True, "Notepad")
    assert chord("Win+R") in apps.run_keys
    assert {"mstsc", "vmware", "virtualboxvm", "todesk"} <= apps.other_screens and {"xshell", "securecrt", "ttermpro"} <= apps.commands


@pytest.mark.parametrize("program, kind, window_class", [
    ("cmd.exe", CONSOLE, "ConsoleWindowClass"),
    ("WindowsTerminal.exe", GUI, "CASCADIA_HOSTING_WINDOW_CLASS"),
    ("Elevated.exe", None, "ConsoleWindowClass"),  # its file cannot be read
])
def test_a_console_or_terminal_window(read, program, kind, window_class):
    window = Window(500, 50, window_class, "Build")
    apps = read([Process(50, 10, program)], [window], window, kinds={program: kind})
    assert {program.casefold().removesuffix(".exe"), "build"} <= apps.commands
    assert (apps.open, apps.front) == (True, Kind.COMMANDS)


@pytest.mark.parametrize("program", [
    "powershell_ise.exe", "alacritty.exe", "wezterm-gui.exe", "tabby.exe", "Hyper.exe", "MobaXterm.exe"])
def test_an_open_app_known_by_name_counts_by_its_window_too(read, program):
    """PowerShell ISE is an ordinary program that runs its input in its own process: nothing else tells it (Windows,
    12-23: a click and then keys to the app in front were sent to it unasked)."""
    window = Window(550, 55, "ItsOwnClass", "Untitled1.ps1 - Tool")
    apps = read([Process(55, 10, program)], [window], window)
    assert (apps.open, apps.front) == (True, Kind.COMMANDS)
    assert {"untitled1.ps1 - tool", "tool"} <= apps.commands - apps.others
    behind = read([Process(55, 10, program), NOTEPAD], [window, NOTE], NOTE)
    assert behind.open and behind.front is None and "notepad" in behind.others


def test_an_open_app_under_another_file_name_counts_by_the_names_in_its_file(read):
    """A portable copy's file is often named with its version."""
    window = Window(560, 56, "ItsOwnClass", "Session")
    moba = Process(56, 10, "MobaXterm_Personal_25.2.exe")
    apps = read([moba], [window], window, about={moba.program: ("MobaXterm",)})
    assert (apps.open, apps.front) == (True, Kind.COMMANDS)
    assert {"mobaxterm_personal_25.2", "session"} <= apps.commands - apps.others
    (read.folder / moba.program).write_bytes(header(GUI))
    (read.menu / "My sessions.lnk").write_bytes(link(str(read.folder / moba.program)))
    assert "my sessions" in read(about={moba.program: ("MobaXterm",)}).commands  # closed: by its shortcut


@pytest.mark.parametrize("open_before", [True, False])
@pytest.mark.parametrize("calls_before", range(4))
def test_an_app_that_comes_to_the_front_while_the_computer_is_read(tmp_path, calls_before, open_before):
    """Whichever call it opens or gets the focus before, up to the last one."""
    ise = Process(57, 10, "powershell_ise.exe")
    window = Window(570, 57, "ItsOwnClass", "Untitled1.ps1")

    class Switching(Fake):
        calls = 0

        def _changed(self):
            self.calls += 1
            return self.calls > calls_before

        def processes(self):
            return [EXPLORER, NOTEPAD, *([ise] if self._changed() or open_before else [])]

        def windows(self):
            return [DESKTOP, NOTE, *([window] if self._changed() or open_before else [])]

        def front(self):
            return window if self._changed() else NOTE

        def path(self, pid):
            return ""

    apps = WindowsApps(Switching(tmp_path, [], []), [])()
    assert (apps.open, apps.front, apps.front_known) == (True, Kind.COMMANDS, True)


def test_a_front_that_keeps_changing_is_not_known(tmp_path):
    """Keys to the app in front are then not sent while a terminal is open. Which app is which does not depend on it."""
    class Restless(Fake):
        turn = 0

        def front(self):
            self.turn += 1
            return Window(200 + self.turn, 20, "Notepad", "Note")

    apps = WindowsApps(Restless(tmp_path, [EXPLORER, NOTEPAD], [DESKTOP, NOTE]), [])()
    assert not apps.front_known and "notepad" in apps.others


def test_an_editor_counts_while_it_has_a_terminal_pane(read):
    (read.menu / "VS Code.lnk").write_bytes(link(str(read.folder / "Code.exe")))
    pane = [*CODE, Process(32, 31, "conhost.exe"), Process(33, 31, "powershell.exe")]
    console = {"powershell.exe": CONSOLE}
    apps = read(pane, [EDITOR], EDITOR, lines={32: PANE}, kinds=console)
    assert {"code", "visual studio code", "vs code", "main.py - visual studio code"} <= apps.commands
    assert (apps.open, apps.front) == (True, Kind.COMMANDS)
    assert "explorer" not in apps.commands
    closed = read(CODE, [EDITOR], EDITOR)
    # Its pane is closed: asked about for a step that may open it and then types.
    assert {"code", "visual studio code", "main.py - visual studio code"} <= closed.hosts - closed.commands
    assert (closed.open, closed.front) == (False, Kind.HOST)


def test_a_hidden_helper_with_a_console_is_not_a_pane(read):
    helper = [*CODE, Process(34, 30, "git.exe"), Process(35, 34, "conhost.exe")]
    apps = read(helper, [EDITOR], EDITOR, lines={35: HELPER}, kinds={"git.exe": CONSOLE})
    assert "code" in apps.hosts - apps.commands and not apps.open
    assert "git" not in apps.others  # opened by its name it would be a console


def test_a_console_host_that_cannot_be_read_counts_unless_a_console_program_started_it(read):
    assert "code" in read([*CODE, Process(32, 31, "OpenConsole.exe")], [EDITOR]).commands
    helper = [*CODE, Process(34, 30, "git.exe"), Process(35, 34, "conhost.exe")]
    assert "code" not in read(helper, [EDITOR], kinds={"git.exe": CONSOLE}).commands


def test_an_app_without_a_window_still_counts_by_its_pane(read):
    apps = read([*CODE, Process(32, 31, "conhost.exe")], [], lines={32: PANE})
    assert "code" in apps.commands and apps.open


@pytest.mark.parametrize("title", ["Run", "运行", "Ausführen"])
def test_the_run_dialog(read, title):
    dialog = Window(600, 10, "#32770", title)
    apps = read([], [dialog], dialog, open_lines=[dialog])
    assert title.casefold() in apps.commands and "explorer" in apps.launchers - apps.commands
    assert (apps.open, apps.front, apps.front_name) == (True, Kind.COMMANDS, title)


def test_a_dialog_of_explorer_without_a_field_is_not_the_run_dialog(read):
    """"Delete these files permanently?", say: a letter answers it, so typing asks, but no terminal is open."""
    dialog = Window(600, 10, "#32770", "Delete File")
    apps = read([], [dialog], dialog, answers=[dialog])
    assert (apps.open, apps.front) == (False, Kind.LAUNCHER) and "delete file" not in apps.commands
    assert "explorer" in apps.launchers & apps.files


FOLDER = Window(650, 10, "CabinetWClass", "Downloads")


def test_a_folder_takes_a_command_only_while_its_address_bar_is_open(read):
    closed = read([], [FOLDER], FOLDER)
    assert {"explorer", "文件资源管理器", "downloads"} <= closed.hosts - closed.launchers and closed.front is Kind.HOST
    opened = read([], [FOLDER], FOLDER, open_lines=[FOLDER])
    assert {"explorer", "文件资源管理器", "downloads"} <= opened.launchers - opened.hosts
    assert opened.front is Kind.LAUNCHER and not opened.open
    assert {"explorer", "downloads"} <= opened.files & closed.files


class Parts(System):
    """The parts of one window, by number: the class, the part it is in (0: the window), whether it is hidden."""

    def __init__(self, parts, focus=0, menu=False):
        self._parts = dict(enumerate(parts, 1))
        self._Each, self._user = (lambda each: each), self
        self._focus = lambda handle: SimpleNamespace(focus=focus, flags=4 if menu else 0)

    def EnumChildWindows(self, handle, each, _):  # noqa: N802
        for part in self._parts:
            each(part, 0)

    def IsWindowVisible(self, part):  # noqa: N802
        return len(self._parts[part]) < 3

    def GetParent(self, part):  # noqa: N802
        return self._parts[part][1] if part in self._parts else 0

    def _kind(self, part):
        return self._parts[part][0] if part in self._parts else "CabinetWClass"


FILES, BAND = ("SHELLDLL_DefView", 0), ("Address Band Root", 0)
DRAWN = ("Microsoft.UI.Content.DesktopChildSiteBridge", 0)


@pytest.mark.parametrize("parts, more, field", [
    ([FILES, BAND, ("Edit", 2, "hidden")], {}, None),
    ([FILES, BAND, ("Edit", 2)], {}, Field.LINE),
    ([FILES, BAND, ("Edit", 1)], {}, Field.NAME),
    ([FILES, BAND, ("Edit", 1), ("Edit", 2)], {}, Field.LINE),
    ([FILES, BAND], {"menu": True}, Field.LINE),
    ([FILES, DRAWN], {}, Field.LINE),  # where the focus is cannot be told
    ([FILES, DRAWN], {"focus": 2}, Field.LINE),
    ([FILES, DRAWN, BAND], {"focus": 2}, Field.LINE),
    ([FILES, DRAWN], {"focus": 1}, None),
    ([FILES, DRAWN, ("Edit", 1)], {}, Field.NAME),
])
def test_what_a_folder_has_open_for_typing(parts, more, field):
    assert Parts(parts, **more).field(FOLDER) is field


def test_the_run_dialog_has_a_field_for_a_line_and_the_desktop_has_none():
    assert Parts([("ComboBox", 0), ("Edit", 1)]).field(Window(600, 10, "#32770", "Run")) is Field.LINE
    assert Parts([("Button", 0)]).field(Window(601, 10, "#32770", "Delete File")) is Field.ANSWER
    assert Parts([("DirectUIHWND", 0)]).field(Window(602, 10, "OperationStatusWindow", "Replace")) is Field.ANSWER
    assert Parts([FILES]).field(DESKTOP) is None and Parts([FILES, ("Edit", 1)]).field(DESKTOP) is Field.NAME


def test_a_dialog_of_another_app_is_not_the_run_dialog(read):
    dialog = Window(601, 20, "#32770", "Save As")
    assert (read([NOTEPAD], [dialog], dialog).open, read([NOTEPAD], [dialog], dialog).front) == (False, None)


def test_launchers(read):
    search = Window(700, 70, "Windows.UI.Core.CoreWindow", "搜索")
    apps = read([Process(70, 1, "SearchHost.exe"), Process(71, 10, "PowerToys.PowerLauncher.exe")], [search], search)
    assert {"searchhost", "搜索"} <= apps.launchers and "explorer" not in apps.launchers
    assert (apps.open, apps.front) == (False, Kind.LAUNCHER)
    assert chord("alt+space") in apps.run_keys and chord("win+alt+space") not in apps.run_keys


def test_a_store_app_goes_by_its_windows_title(read):
    window = Window(800, 80, "ApplicationFrameWindow", "计算器")
    apps = read([Process(80, 1, "ApplicationFrameHost.exe")], [window], window)
    assert {"计算器", "applicationframehost"} <= apps.others and apps.front is None


def test_a_front_that_cannot_be_told(read):
    bar = Window(900, 90, "Tauri Window", "openSkydive")
    assert not read([Process(90, 10, "openskydive.exe")], [bar], bar).front_known
    assert not read([], [], None).front_known
    assert not read([], [], Window(901, 999, "Gone")).front_known  # its process has ended


def test_a_shortcut_counts_by_what_it_starts(read):
    (read.folder / "python.exe").write_bytes(header(CONSOLE))
    (read.folder / "mspaint.exe").write_bytes(header(GUI))
    for name, target in {"Python 3.12": str(read.folder / "python.exe"), "Developer Prompt": r"C:\Windows\cmd.exe",
                         "Paint": str(read.folder / "mspaint.exe"), "Gone": r"C:\gone.exe"}.items():
        (read.menu / f"{name}.lnk").write_bytes(link(target))
    (read.menu / "Broken.lnk").write_bytes(b"L")
    apps = read()
    assert {"python 3.12", "developer prompt"} <= apps.commands and "paint" in apps.others
    assert not {"broken", "gone"} & (apps.others | apps.commands)  # so they are asked about


def test_a_shortcut_with_a_variable_in_its_target(monkeypatch):
    monkeypatch.setenv("windir", "W")
    start = struct.pack("<I16sI", 76, b"", 8 | 128).ljust(76, b"\0")
    relative = struct.pack("<H", 5) + "a.exe".encode("utf-16-le")
    assert shortcut(start + relative + bytes(4)) == "a.exe"
    block = struct.pack("<2I", 788, 0xA0000001) + bytes(260) + "${windir}/cmd.exe".encode("utf-16-le").ljust(520, b"\0")
    assert shortcut(start + relative + block + bytes(4)) == "W/cmd.exe"


@pytest.mark.parametrize("missing", ["processes", "windows", "front"])
def test_a_failed_list_is_an_error_not_an_empty_one(tmp_path, missing):
    def fail():
        raise OSError("refused")

    fake = Fake(tmp_path, [EXPLORER], [DESKTOP])
    setattr(fake, missing, fail)
    with pytest.raises(OSError):
        WindowsApps(fake, [])()
    with pytest.raises(OSError):
        WindowsApps(Fake(tmp_path, [], []), [])()


def test_the_kind_of_program_a_file_is(tmp_path):
    file = tmp_path / "a.exe"
    for data, kind in ((header(GUI), GUI), (header(CONSOLE), CONSOLE), (header(CONSOLE)[:-2], None), (b"#!", None),
                       (b"MZ", None), (header(CONSOLE).replace(b"PE", b"NE"), None)):
        file.write_bytes(data)
        assert subsystem(str(file)) == kind
    assert subsystem(str(tmp_path / "none.exe")) is None


def test_the_shortcuts_that_leave_another_app_in_front_or_open_a_pane(read):
    apps = read(CODE, [EDITOR], EDITOR)
    assert {chord("alt+tab"), chord("win+1")} <= apps.switch_keys
    assert {chord("ctrl+`"), chord("alt+f12")} <= apps.run_keys


def test_a_console_program_with_a_window_of_its_own_counts_where_it_is_the_app_and_nowhere_else(read):
    window, tool = Window(500, 50, "ItsOwnClass", "Build"), Process(50, 10, "tool.exe")
    apps = read([tool], [window], window, kinds={tool.program: CONSOLE})
    assert {"tool", "build"} <= apps.commands and apps.front is Kind.COMMANDS
    behind = read([tool, NOTEPAD], [window, NOTE], NOTE, kinds={tool.program: CONSOLE})
    assert "tool" in behind.commands and (behind.open, behind.front) == (False, None)


BRIDGE, WORKER = Process(60, 10, "openskydive-bridge.exe"), Process(61, 60, "python.exe")
DRIVER = Process(62, 61, "computer-use-driver.exe")
OVERLAY = Window(620, 62, "WindowsForms10.Window.0.app.0.2c040a7_r6_ad1")
CMD = Process(70, 10, "cmd.exe")


@pytest.fixture
def with_driver(tmp_path):
    """The computer as read while openSkydive's own driver, a console program, shows a window of its own."""
    def reader(processes=(BRIDGE, WORKER, DRIVER), windows=(OVERLAY,), front=NOTE, *, kinds=None, **more):
        fake = Fake(tmp_path, [EXPLORER, NOTEPAD, *processes], [DESKTOP, NOTE, *windows], front,
                    kinds={DRIVER.program: CONSOLE, WORKER.program: CONSOLE, CMD.program: CONSOLE, **(kinds or {})},
                    **more)
        return WindowsApps(fake, [])()

    return reader


def test_our_own_driver_is_no_open_terminal(with_driver):
    """Windows, 12-24: after the first read of a browser the driver has a window, and an app this could not name was
    then asked about as if a terminal were open."""
    apps = with_driver()
    assert (apps.open, apps.front) == (False, None)
    assert "computer-use-driver" in apps.commands  # by its name it still counts


def test_a_real_terminal_beside_our_driver_counts(with_driver):
    window = Window(700, 70, "ConsoleWindowClass", "Build")
    assert with_driver([BRIDGE, WORKER, DRIVER, CMD], [OVERLAY, window]).open
    assert with_driver([BRIDGE, WORKER, DRIVER, *CODE, Process(32, 31, "conhost.exe")], [OVERLAY, EDITOR],
                       lines={32: PANE}).open


def test_our_driver_in_front_or_with_a_terminal_window_counts(with_driver):
    assert with_driver(front=OVERLAY).front is Kind.COMMANDS
    assert with_driver(windows=[OVERLAY, Window(621, 62, "ConsoleWindowClass")]).open
    assert with_driver([BRIDGE, WORKER, DRIVER, Process(63, 62, "conhost.exe")], lines={63: PANE}).open
